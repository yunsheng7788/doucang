#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抖藏 v1.3.3 内置更新核心逻辑（无 bat、无可见窗口、可回滚）。

旧方案把中文路径写进 UTF-8 无 BOM 的 doucang-updater.bat，cmd 按 GBK
解析后路径乱码，move/start 失败弹「找不到文件」，timeout 还弹黑窗口。
本模块彻底不用 bat：

- 正常路径在进程内静默替换：Windows 允许改名正在运行的 exe，
  先把当前 exe 改名为 DouCang.old.exe，再把下载好的 DouCang.new.exe
  移到 exe 路径，最后以无窗口方式拉起新 exe；任一步失败自动回滚，
  绝不留下「没有 exe」的状态。.old 保留到下次启动时清理。
- 极少数情况下改名运行中的 exe 被锁定而失败，则 fallback 到隐藏的
  PowerShell helper：脚本纯 ASCII，路径只经环境变量传递（Unicode
  安全，不进脚本），-WindowStyle Hidden + CREATE_NO_WINDOW 无窗口，
  等当前进程退出后完成替换（先备份 .old，失败回滚）并启动新 exe。

所有路径都以当前进程 exe 的实际路径（sys.executable）为准，用纯
Python 路径 API 拼接，中文/空格目录安全。本模块不依赖前端/服务层，
可独立测试（spawn / helper_launcher / _rename / _replace 可注入）。

v1.4.0 新增 download_update：多源（国内镜像 + GitHub 直连）自动
切换、Range 断点续传、每源至少重试 3 次、SHA256 校验兜底弃用
错源；进度含 source_label（当前下载源名称）供前端显示。
"""
import hashlib
import json
import http.client
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime

MIN_EXE_SIZE = 1024 * 1024  # 新 exe 必须 > 1MB，防下载到错误页/截断文件
TMP_NAME = "DouCang.new.exe"
OLD_NAME = "DouCang.old.exe"
PART_SUFFIX = ".part"  # 断点续传临时文件：DouCang.new.exe.part

# 国内镜像加速源（v1.4.0 云端实测，2026-12-25，用真实 Release 资产
# DouCang.exe 做 Range 请求验证：返回 206 + 正确 Content-Range + MZ 头）：
#   gh-proxy.com   206，1MB 续传段约 0.82MB/s ✓
#   gh-proxy.org   206，1MB 续传段约 0.93MB/s ✓
#   ghproxy.vip    206，1MB 续传段约 0.44MB/s ✓
#   ghproxy.net    206 但很慢（约 0.08MB/s），未纳入
#   ghfast.top / mirror.ghproxy.com / ghp.ci / ghproxy.cc 等连接失败，
#   ghps.cc / ghproxy.homeboyc.cn 返回 403，gh.llkk.cc 返回 HTML 页，
#   均未纳入。镜像只是加速通道，下载结果一律过大小+SHA256 校验，
#   镜像给错文件会被弃用并自动换源，不会装到机器上。
MIRROR_PREFIXES = [
    ("国内镜像 gh-proxy.com", "https://gh-proxy.com/"),
    ("国内镜像 gh-proxy.org", "https://gh-proxy.org/"),
    ("国内镜像 ghproxy.vip", "https://ghproxy.vip/"),
]
_GITHUB_RELEASE_RE = re.compile(
    r"^https://github\.com/[^/]+/[^/]+/releases/download/.+")
# 每个源的尝试次数下限（断线/截断在同一源先续传重试，再换源）
MIN_ATTEMPTS_PER_SOURCE = 3

# Windows 进程创建标志。用 getattr 取 subprocess 常量，非 Windows 上
# 回退到数值本身，便于在任何平台断言「无窗口」标志齐全；真正传给
# Popen 时仅在 Windows 上传 creationflags（POSIX 传了会报错）。
DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
CREATE_NEW_PROCESS_GROUP = getattr(
    subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def _no_window_flags():
    """拉起新 exe / helper 用的标志：脱离父进程 + 新进程组 + 无窗口。"""
    return DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW


def plan_paths(exe_path):
    """以当前 exe 实际路径为准规划更新相关路径（中文/空格安全）。

    返回 dict：exe_path / exe_dir / tmp_path（DouCang.new.exe，
    下载落点）/ old_path（DouCang.old.exe，旧版备份）。
    """
    exe_path = os.path.abspath(str(exe_path))
    exe_dir = os.path.dirname(exe_path)
    tmp_path = os.path.join(exe_dir, TMP_NAME)
    old_path = os.path.join(exe_dir, OLD_NAME)
    return {
        "exe_path": exe_path,
        "exe_dir": exe_dir,
        "tmp_path": tmp_path,
        "old_path": old_path,
        # 别名，方便调用方按短名取
        "tmp": tmp_path,
        "old": old_path,
    }


def _coerce_size(expected_size):
    try:
        return int(expected_size or 0)
    except (TypeError, ValueError):
        return 0


def _normalize_sha256(expected_sha256):
    digest = str(expected_sha256 or "").strip().lower()
    if digest.startswith("sha256:"):
        digest = digest[len("sha256:"):].strip()
    return digest


def verify_file(path, expected_size=0, expected_sha256=""):
    """校验下载好的新 exe：>1MB、MZ 头、大小/SHA256 与期望一致。

    expected_size / expected_sha256 为空（0 / ""）时跳过对应校验；
    SHA256 支持 "sha256:xxx" 前缀、大小写不敏感。全部通过返回 True，
    任一不通过抛 ValueError（中文原因，可直接透传给用户）。
    """
    if not os.path.isfile(path):
        raise ValueError("更新文件不存在，已放弃更新")
    size = os.path.getsize(path)
    if size <= MIN_EXE_SIZE:
        raise ValueError(f"下载文件校验失败（仅 {size} 字节），已放弃更新")
    with open(path, "rb") as f:
        magic = f.read(2)
    if magic != b"MZ":
        raise ValueError("下载文件校验失败（不是有效的 Windows 程序），已放弃更新")
    want_size = _coerce_size(expected_size)
    if want_size and size != want_size:
        raise ValueError(
            f"下载文件大小不一致（期望 {want_size} 字节，实际 {size} 字节），"
            "已放弃更新")
    want_sha = _normalize_sha256(expected_sha256)
    if want_sha:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                h.update(chunk)
        if h.hexdigest().lower() != want_sha:
            raise ValueError("下载文件 SHA256 校验不一致，已放弃更新")
    return True


class UpdateDownloadError(OSError):
    """所有下载源都失败（已保留 .part 供下次断点续传时会在消息里说明）。"""


class _SourceBad(Exception):
    """该源给的东西不对（404/403、大小超限、校验不符）：不再重试此源，
    直接换下一个源。"""


class _Retryable(Exception):
    """断线/截断/5xx 等可重试错误：保留已下载部分，Range 续传重试。"""


def build_sources(download_url, expected_sha256=""):
    """构造下载源列表：[{label, url, mirror}]，label 供前端显示。

    仅 GitHub Release 资产链接能走镜像（前缀拼接）；其它链接只直连。
    有 SHA256 兜底时镜像优先（国内直连 GitHub 常慢/断，镜像给错文件
    会被校验拦下换源）；没有 SHA256 时直连优先、镜像兜底，避免在
    无法验真时先信任第三方镜像。
    """
    url = str(download_url or "")
    if not _GITHUB_RELEASE_RE.match(url):
        return [{"label": "直连", "url": url, "mirror": False}]
    direct = {"label": "GitHub 直连", "url": url, "mirror": False}
    mirrors = [{"label": label, "url": prefix + url, "mirror": True}
               for label, prefix in MIRROR_PREFIXES]
    if _normalize_sha256(expected_sha256):
        return mirrors + [direct]
    return [direct] + mirrors


def part_path_for(tmp_path):
    """断点续传临时文件路径（与 tmp 同目录，完成后改名为 tmp）。"""
    return str(tmp_path) + PART_SUFFIX


def _header(headers, name):
    try:
        value = headers.get(name)
    except Exception:
        value = None
    if value is None and isinstance(headers, dict):
        for key, val in headers.items():
            if str(key).lower() == name.lower():
                return val
    return value


def _parse_content_range(value):
    """'bytes 100-199/1234' -> (100, 199, 1234)；总长 * 时为 0。"""
    m = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", str(value or ""))
    if not m:
        return None
    total = 0 if m.group(3) == "*" else int(m.group(3))
    return int(m.group(1)), int(m.group(2)), total


def download_update(download_url, tmp_path, expected_size=0,
                    expected_sha256="", progress=None, opener=None,
                    max_retries=MIN_ATTEMPTS_PER_SOURCE, timeout=30,
                    sleep_fn=None):
    """多源断点续传下载新 exe 到 tmp_path，成功返回结果 dict。

    - 下载先落 tmp_path + ".part"，完整且校验（>1MB/MZ/大小/SHA256）
      通过后才改名为 tmp_path；失败不产生 tmp_path。
    - 断线/截断保留 .part，同一源至少重试 max_retries 次（Range
      续传，服务器不支持 Range 返回 200 时自动从头下），仍失败换
      下一个源续传；404/403/大小超限/校验不符判定该源给错文件，
      弃用（删 .part）直接换源。全部失败抛 UpdateDownloadError，
      .part 若为可信的部分下载会保留，下次调用继续续传。
    - progress(dict) 回调字段：downloaded/total/percent/speed_bps/
      status/source_label/message/attempt，source_label 为当前源
      名称（如「国内镜像 gh-proxy.com」），供前端显示。
    - opener(req, timeout=...) 可注入（默认 urllib.request.urlopen，
      调用时动态取，便于测试桩替换）；sleep_fn 可注入免真等待。
    """
    url = str(download_url or "")
    if not url.startswith("https://"):
        raise UpdateDownloadError("更新下载地址无效")
    tmp_path = os.path.abspath(str(tmp_path))
    part_path = part_path_for(tmp_path)
    want_size = _coerce_size(expected_size)
    want_sha = _normalize_sha256(expected_sha256)
    attempts_per_source = max(MIN_ATTEMPTS_PER_SOURCE, int(max_retries or 0))
    sleep = sleep_fn if sleep_fn is not None else time.sleep
    sources = build_sources(url, want_sha)
    started = time.monotonic()
    session_bytes = [0]  # 本次调用实际新下载字节（不含续传已有部分）

    def emit(source_label, downloaded, total, message, attempt=0):
        if progress is None:
            return
        elapsed = time.monotonic() - started
        try:
            progress({
                "downloaded": int(downloaded),
                "total": int(total or 0),
                "percent": (min(100.0, round(downloaded * 100 / total, 1))
                            if total else 0),
                "speed_bps": (int(session_bytes[0] / elapsed)
                              if elapsed > 0 else 0),
                "status": "downloading",
                "source_label": source_label,
                "message": message,
                "attempt": attempt,
            })
        except Exception:
            pass  # 进度回调失败不影响下载

    def discard_part():
        try:
            if os.path.exists(part_path):
                os.remove(part_path)
        except OSError:
            pass

    # 上次遗留的 .part：大小正好完整就先校验，过了直接用（零下载）；
    # 超限或既无大小又无 SHA256 可验真时弃用，防止续传拼错版本。
    if os.path.isfile(part_path):
        have = os.path.getsize(part_path)
        if want_size and have == want_size:
            try:
                verify_file(part_path, want_size, want_sha)
            except ValueError:
                discard_part()
            else:
                os.replace(part_path, tmp_path)
                emit("本地已下载部分", have, have, "已下载完整，正在校验…")
                return {"success": True, "tmp_path": tmp_path,
                        "source_label": "本地已下载部分",
                        "downloaded": have, "total": have,
                        "attempts": 0, "resumed_bytes": have}
        elif (want_size and have > want_size) or (not want_size
                                                  and not want_sha):
            discard_part()

    errors = []
    total_attempts = 0
    for source in sources:
        label = source["label"]
        for attempt in range(1, attempts_per_source + 1):
            total_attempts += 1
            offset = (os.path.getsize(part_path)
                      if os.path.isfile(part_path) else 0)
            if want_size and offset > want_size:
                discard_part()
                offset = 0
            emit(label, offset, want_size,
                 f"正在从{label}下载更新…"
                 + (f"（断点续传，已有 {offset // 1024} KB）"
                    if offset else ""),
                 attempt)
            try:
                downloaded, total = _download_once(
                    source["url"], part_path, offset, want_size,
                    opener, timeout,
                    lambda done, tot: emit(
                        label, done, tot,
                        f"正在从{label}下载更新…", attempt),
                    session_bytes)
            except _SourceBad as e:
                errors.append(f"{label}：{e}")
                discard_part()
                break  # 该源给错文件，换源从头下
            except Exception as e:  # _Retryable / 网络异常：保留 .part 续传
                errors.append(f"{label}：{e}")
                if attempt < attempts_per_source:
                    emit(label,
                         os.path.getsize(part_path)
                         if os.path.isfile(part_path) else 0,
                         want_size,
                         f"{label}下载中断，正在断点续传重试"
                         f"（第 {attempt + 1} 次）…", attempt)
                    sleep(min(8.0, 0.5 * (2 ** (attempt - 1))))
                continue
            # 流已下完：校验兜底，镜像给错文件在此被拦下换源
            try:
                verify_file(part_path, want_size, want_sha)
            except ValueError as e:
                errors.append(f"{label}：{e}")
                discard_part()
                break
            os.replace(part_path, tmp_path)
            emit(label, downloaded, total or downloaded,
                 "下载完成，正在校验…", attempt)
            return {"success": True, "tmp_path": tmp_path,
                    "source_label": label,
                    "downloaded": downloaded,
                    "total": total or downloaded,
                    "attempts": total_attempts,
                    "resumed_bytes": offset}
    kept = (os.path.isfile(part_path) and os.path.getsize(part_path) > 0)
    detail = errors[-1] if errors else "未知错误"
    raise UpdateDownloadError(
        f"更新下载失败（已尝试 {total_attempts} 次，"
        f"共 {len(sources)} 个下载源）：{detail}"
        + ("。已下载部分已保留，再次更新将断点续传" if kept else ""))


def _download_once(url, part_path, offset, want_size, opener, timeout,
                   on_progress, session_bytes):
    """单次下载尝试：Range 续传写入 part_path，返回 (已下载, 总大小)。

    截断/断线抛 _Retryable（.part 保留）；404/403/大小超限抛
    _SourceBad。服务器忽略 Range 返回 200 时截断 .part 从头写。
    """
    headers = {"User-Agent": "DouCang-Updater",
               "Accept-Encoding": "identity"}
    if offset > 0:
        headers["Range"] = f"bytes={offset}-"
    req = urllib.request.Request(url, headers=headers)
    open_fn = opener if opener is not None else urllib.request.urlopen
    try:
        resp = open_fn(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code == 416 and want_size and offset == want_size:
            return offset, want_size  # 已下完整，交给校验
        if e.code in (403, 404, 410):
            raise _SourceBad(f"HTTP {e.code}") from e
        raise _Retryable(f"HTTP {e.code}") from e
    with resp:
        status = getattr(resp, "status", None)
        if not status and hasattr(resp, "getcode"):
            try:
                status = resp.getcode()
            except Exception:
                status = None
        status = int(status or 200)
        if status in (403, 404, 410):
            raise _SourceBad(f"HTTP {status}")
        if status == 416:
            if want_size and offset == want_size:
                return offset, want_size
            raise _Retryable("续传位置无效（HTTP 416）")
        if status not in (200, 206):
            raise _Retryable(f"HTTP {status}")
        total = want_size
        write_offset = offset
        if status == 206:
            parsed = _parse_content_range(
                _header(resp.headers, "Content-Range"))
            if parsed is not None:
                start, _end, range_total = parsed
                if start != offset:
                    # 续传起点对不上，拼下去必坏：弃用重下
                    try:
                        os.remove(part_path)
                    except OSError:
                        pass
                    raise _Retryable(
                        f"续传位置不一致（期望 {offset}，源返回 {start}）")
                if range_total:
                    total = total or range_total
        else:  # 200：服务器不支持/忽略 Range，从头写
            write_offset = 0
        content_length = _coerce_size(
            _header(resp.headers, "Content-Length"))
        if content_length and not total:
            total = write_offset + content_length
        downloaded = write_offset
        mode = "ab" if write_offset > 0 else "wb"
        with open(part_path, mode) as f:
            while True:
                try:
                    chunk = resp.read(256 * 1024)
                except http.client.IncompleteRead as e:
                    if e.partial:
                        f.write(e.partial)
                        downloaded += len(e.partial)
                        session_bytes[0] += len(e.partial)
                    raise _Retryable("连接中断（数据不完整）") from e
                except Exception as e:
                    raise _Retryable(str(e) or e.__class__.__name__) from e
                if not chunk:
                    break
                f.write(chunk)
                downloaded += len(chunk)
                session_bytes[0] += len(chunk)
                if want_size and downloaded > want_size:
                    raise _SourceBad(
                        f"下载大小超过期望（期望 {want_size} 字节）")
                on_progress(downloaded, total)
    if total and downloaded < total:
        raise _Retryable(
            f"下载被截断（已下 {downloaded}/{total} 字节）")
    return downloaded, total


def _clean_child_env(env=None):
    """给新 exe / helper 的环境：剔除 PyInstaller onefile 的内部变量。

    旧进程是 onefile 打包时，环境里带 _MEIPASS / _PYI_* 指向旧进程的
    临时解压目录；新 exe 若继承这些变量，可能复用/锁住旧的 _MEI 目录，
    旧进程退出时删不掉临时目录就弹「Failed to remove temporary
    directory」Warning。剔除后新 exe 独立解压，旧目录可正常清理。
    """
    cleaned = dict(os.environ if env is None else env)
    for key in list(cleaned):
        if key == "_MEIPASS" or key.startswith("_PYI_"):
            del cleaned[key]
    return cleaned


def _default_spawn(argv, cwd=None, env=None):
    """默认拉起方式：无窗口、脱离父进程、标准流丢弃。"""
    kwargs = {
        "cwd": cwd,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "env": _clean_child_env(env),
    }
    if os.name == "nt":
        kwargs["creationflags"] = _no_window_flags()
    return subprocess.Popen(argv, **kwargs)


def build_powershell_helper(exe_path, tmp_path, old_path=None, pid=None):
    """构造隐藏 PowerShell helper 的 (argv, env)，便于测试断言。

    脚本纯 ASCII 且不含任何路径：exe/tmp/old 路径与当前 PID 全部经
    环境变量传递，中文/空格路径不会被脚本编码破坏。helper 等当前
    进程退出后：旧 exe 改名备份为 .old → 新 exe 就位 → 启动新 exe；
    替换失败则把 .old 改回 exe 路径回滚，最后总会尝试启动 exe 路径
    上的程序（新版或回滚的旧版），不会留下无 exe 状态。
    """
    plan = plan_paths(exe_path)
    exe_path = plan["exe_path"]
    tmp_path = os.path.abspath(str(tmp_path))
    old_path = os.path.abspath(str(old_path)) if old_path else plan["old_path"]
    env = _clean_child_env()  # v1.4.6: helper/新版不得继承旧 _MEI 变量
    env["DOUCANG_UPDATE_EXE"] = exe_path
    env["DOUCANG_UPDATE_TMP"] = tmp_path
    env["DOUCANG_UPDATE_OLD"] = old_path
    env["DOUCANG_UPDATE_PID"] = str(int(pid) if pid else os.getpid())
    script = (
        "$ErrorActionPreference='Continue';"
        "$exe=$env:DOUCANG_UPDATE_EXE;"
        "$tmp=$env:DOUCANG_UPDATE_TMP;"
        "$old=$env:DOUCANG_UPDATE_OLD;"
        "$waitPid=[int]$env:DOUCANG_UPDATE_PID;"
        "$err='';"
        # v1.4.8: PyInstaller onefile 有引导进程+子进程两个 DouCang.exe，
        # 只等子进程 PID 时引导进程还锁着 exe，替换失败且无提示。
        # 等所有路径为 exe/tmp 的进程退净（最多 90 秒）。
        "$deadline=(Get-Date).AddSeconds(90);"
        "while((Get-Date) -lt $deadline){"
        "$alive=@(Get-Process -ErrorAction SilentlyContinue | "
        "Where-Object { $_.Id -ne $PID -and "
        "($_.Path -eq $exe -or $_.Path -eq $tmp) });"
        "if($alive.Count -eq 0){break};"
        "Start-Sleep -Milliseconds 500};"
        "Start-Sleep -Milliseconds 500;"
        "$deadline=(Get-Date).AddSeconds(60);$done=$false;"
        "while(-not $done -and (Get-Date) -lt $deadline){"
        "try{"
        "if(-not (Test-Path -LiteralPath $tmp)){"
        "throw 'new exe missing'};"
        "if(Test-Path -LiteralPath $old){"
        "Remove-Item -LiteralPath $old -Force -ErrorAction SilentlyContinue};"
        "if(Test-Path -LiteralPath $exe){"
        "Move-Item -LiteralPath $exe -Destination $old -Force};"
        "Move-Item -LiteralPath $tmp -Destination $exe -Force;"
        "if(-not (Test-Path -LiteralPath $exe)){throw 'replace failed'};"
        "$done=$true"
        "}catch{"
        "$err=$_.Exception.Message;"
        "if(-not (Test-Path -LiteralPath $exe) -and "
        "(Test-Path -LiteralPath $old)){"
        "try{Move-Item -LiteralPath $old -Destination $exe -Force}catch{}};"
        "Start-Sleep -Milliseconds 500"
        "}};"
        "try{$dir=Split-Path -Parent $exe;"
        "New-Item -ItemType Directory -Force -Path (Join-Path $dir 'data')|Out-Null;"
        "@{done=$done;exe=$exe;error=$err;time=(Get-Date).ToString('s')}|"
        "ConvertTo-Json|Out-File -Encoding utf8 -FilePath "
        "(Join-Path $dir 'data\\update-result.json')}catch{};"
        # 无论成败都拉起 exe 路径上的程序（新版或回滚旧版），绝不闪退无反应
        "try{if(Test-Path -LiteralPath $exe){"
        "Start-Process -FilePath $exe "
        "-WorkingDirectory (Split-Path -Parent $exe)}}catch{}"
    )
    argv = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-WindowStyle", "Hidden",
        "-Command", script,
    ]
    return argv, env


def _clear_old_backup(old_path, rename_fn):
    """替换前清掉上一轮的 .old：删不掉（多半还被占用）就改名带
    时间戳保留，绝不让它挡住本次 exe→.old 改名。两者都失败则抛错，
    此时尚未动当前 exe，状态无损。"""
    if not os.path.exists(old_path):
        return
    try:
        os.remove(old_path)
        return
    except OSError:
        pass
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    base_dir = os.path.dirname(old_path)
    for i in range(100):
        suffix = f".{i}" if i else ""
        candidate = os.path.join(
            base_dir, f"DouCang.old.{stamp}{suffix}.exe")
        if os.path.exists(candidate):
            continue
        rename_fn(old_path, candidate)
        return
    raise OSError(f"无法清理旧版备份 {old_path}")


def _rollback_to_old(exe_path, old_path, tmp_path, rename_fn, replace_fn):
    """把已就位的新 exe 挪回 tmp（保留下载文件），.old 改回 exe 路径。
    改名失败时最后尝试复制。成功返回 True。"""
    if os.path.exists(exe_path):
        try:
            replace_fn(exe_path, tmp_path)
        except OSError:
            try:
                os.remove(exe_path)
            except OSError:
                pass
    if not os.path.exists(old_path):
        return os.path.exists(exe_path)
    try:
        rename_fn(old_path, exe_path)
        return True
    except OSError:
        pass
    try:
        shutil.copy2(old_path, exe_path)
        return True
    except OSError:
        return os.path.exists(exe_path)


def preflight_new_exe(tmp_path, runner=None, timeout=30, target_version=""):
    """v1.4.6 替换前先无头自检新 exe：起不来的新版绝不替换旧版，
    避免闪退后回滚/反复弹更新。返回 (ok, detail)。"""
    def _run(argv):
        if runner is not None:
            return runner(argv)
        proc = subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors="ignore", env=_clean_child_env(),
            creationflags=_no_window_flags() if os.name == "nt" else 0)
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            # v1.4.8: 超时杀整个进程树，防预检进程锁住 .new 导致替换失败
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(proc.pid),
                                    "/T", "/F"], capture_output=True,
                                   timeout=10)
                else:
                    proc.kill()
            except Exception:
                pass
            try:
                proc.communicate(timeout=5)
            except Exception:
                pass
            raise TimeoutError(f"超过 {timeout} 秒未退出")
        return subprocess.CompletedProcess(argv, proc.returncode, out)
    try:
        r = _run([os.path.abspath(str(tmp_path)), "--selftest"])
        code = getattr(r, "returncode", 1)
    except Exception as e:
        return False, f"新版启动自检未能运行：{e}"
    if code != 0:
        return False, f"新版启动自检未通过（退出码 {code}），已保留当前版本"
    out = getattr(r, "stdout", "") or ""
    m = re.search(r"version=([0-9]+\.[0-9]+\.[0-9]+)", out)
    if target_version and m and m.group(1) != str(target_version).lstrip("v"):
        return False, (f"下载到的版本是 {m.group(1)}，与目标 "
                       f"{target_version} 不一致，已保留当前版本")
    return True, ("新版启动自检通过，版本 " + m.group(1)) if m else "新版启动自检通过"


def record_update_attempt(exe_dir, version, status, detail=""):
    """记录更新尝试到 data/update-attempt.json，防失败后反复弹同一版。"""
    try:
        d = os.path.join(exe_dir, "data"); os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "update-attempt.json"), "w", encoding="utf-8") as f:
            json.dump({"version": str(version), "status": status,
                       "detail": str(detail)[:500], "time": int(time.time())}, f)
    except OSError:
        pass


def read_update_attempt(exe_dir):
    try:
        with open(os.path.join(exe_dir, "data", "update-attempt.json"),
                  encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def apply_update(exe_path, tmp_path, spawn=None, helper_launcher=None,
                 _rename=None, _replace=None, defer_launch=False):
    """进程内静默替换 exe 并拉起新版；失败自动回滚并抛错。

    流程：清理旧 .old → 当前 exe 改名 .old（Windows 允许改名运行中
    exe）→ tmp 移到 exe 路径 → 无窗口 spawn 新 exe。任一步失败回滚
    到旧 exe 原样就位，绝不留无 exe 状态；成功保留 .old（下次启动
    cleanup_leftovers 清理），供新版起不来时手动恢复。

    改名运行中 exe 失败（极少数锁定情况）时 fallback 隐藏 PowerShell
    helper 等本进程退出后替换+启动，此时返回 mode="powershell"，
    调用方应尽快退出进程；helper 启动也失败则抛错且 exe 未动。

    spawn(argv, cwd=..., env=...) 可注入（默认无窗口 Popen）；
    helper_launcher(argv, cwd=..., env=...)、_rename、_replace 为
    测试注入点。返回 {"success": True, "mode": "inplace"|"powershell",
    "exe_path": ..., "old_path": ...}。
    """
    plan = plan_paths(exe_path)
    exe_path = plan["exe_path"]
    exe_dir = plan["exe_dir"]
    old_path = plan["old_path"]
    tmp_path = os.path.abspath(str(tmp_path))
    spawn = spawn or _default_spawn
    rename_fn = _rename or os.rename
    replace_fn = _replace or os.replace

    if not os.path.isfile(tmp_path):
        # 还没动当前 exe 就失败：原样无损
        raise FileNotFoundError(f"更新文件不存在：{tmp_path}")

    if defer_launch:
        # v1.4.6：不在旧进程存活时拉起新版（抢 WebView profile/端口
        # 闪退根因）。helper 等本进程完全退出后替换并启动新版。
        argv, env = build_powershell_helper(exe_path, tmp_path, old_path)
        launch = helper_launcher or _default_spawn
        try:
            launch(argv, cwd=exe_dir, env=env)
        except Exception as helper_err:
            raise OSError(f"备用更新程序未能启动（{helper_err}），已保持当前版本") from helper_err
        return {"success": True, "mode": "powershell",
                "exe_path": exe_path, "old_path": old_path}

    _clear_old_backup(old_path, rename_fn)

    exe_existed = os.path.exists(exe_path)
    if exe_existed:
        try:
            rename_fn(exe_path, old_path)
        except OSError as rename_err:
            # 改名被锁定：交给隐藏 PowerShell helper 等本进程退出后换。
            # 此刻 exe/tmp 都原样未动，helper 启动失败也无损。
            argv, env = build_powershell_helper(exe_path, tmp_path, old_path)
            launch = helper_launcher or _default_spawn
            try:
                launch(argv, cwd=exe_dir, env=env)
            except Exception as helper_err:
                raise OSError(
                    f"替换当前程序失败（{rename_err}），"
                    f"备用更新程序也未能启动（{helper_err}）") from helper_err
            return {"success": True, "mode": "powershell",
                    "exe_path": exe_path, "old_path": old_path}

    try:
        replace_fn(tmp_path, exe_path)
    except OSError as replace_err:
        if exe_existed and not _rollback_to_old(
                exe_path, old_path, tmp_path, rename_fn, replace_fn):
            raise OSError(
                f"安装新版失败（{replace_err}），且旧版恢复失败，"
                f"旧版备份在 {old_path}，可手动改回 DouCang.exe"
            ) from replace_err
        raise OSError(f"安装新版失败，已恢复旧版：{replace_err}") from replace_err

    try:
        spawn([exe_path], cwd=exe_dir)
    except Exception as spawn_err:
        if exe_existed:
            restored = _rollback_to_old(
                exe_path, old_path, tmp_path, rename_fn, replace_fn)
            detail = "已恢复旧版" if restored else \
                f"旧版恢复失败，旧版备份在 {old_path}，可手动改回 DouCang.exe"
        else:
            # 原本就没有 exe：把新文件挪回 tmp，回到调用前状态
            try:
                replace_fn(exe_path, tmp_path)
            except OSError:
                pass
            detail = "已放弃更新"
        raise OSError(f"启动新版失败，{detail}：{spawn_err}") from spawn_err

    return {"success": True, "mode": "inplace",
            "exe_path": exe_path, "old_path": old_path}


PART_MAX_AGE = 7 * 24 * 3600  # .part 续传文件保留 7 天，过期清理


def cleanup_leftovers(exe_path, now=None):
    """启动时清理更新残留：.old / .new / 带时间戳的旧备份 / 旧 bat。

    断点续传的 .part 是有意保留的（下次更新继续下），只清超过
    PART_MAX_AGE 的过期件。删不掉静默跳过（例如旧版进程还没完全
    退出），下次启动再清。返回实际删除的路径列表。绝不碰 exe
    本身与 data 配置。
    """
    plan = plan_paths(exe_path)
    exe_dir = plan["exe_dir"]
    # v1.4.8: .new 不再启动即删——更新失败后保留供重试免重下，
    # 超过 7 天才清（见下方 part 同规则处理）
    candidates = [plan["old_path"],
                  os.path.join(exe_dir, "DouCang.new"),
                  os.path.join(exe_dir, "doucang-updater.bat")]
    try:
        for name in os.listdir(exe_dir):
            if (name.startswith("DouCang.old.") and name.endswith(".exe")
                    and name != OLD_NAME):
                candidates.append(os.path.join(exe_dir, name))
    except OSError:
        pass
    removed = []
    for path in candidates:
        if os.path.abspath(path) == plan["exe_path"]:
            continue
        try:
            if os.path.isfile(path):
                os.remove(path)
                removed.append(path)
        except OSError:
            pass
    for stale in (plan["tmp_path"], part_path_for(plan["tmp_path"])):
        try:
            if os.path.isfile(stale) and \
                    (time.time() if now is None else now) \
                    - os.path.getmtime(stale) > PART_MAX_AGE:
                os.remove(stale)
                removed.append(stale)
        except OSError:
            pass
    part_path = part_path_for(plan["tmp_path"])
    try:
        if os.path.isfile(part_path):
            age = (time.time() if now is None else now) \
                - os.path.getmtime(part_path)
            if age > PART_MAX_AGE:
                os.remove(part_path)
                removed.append(part_path)
    except OSError:
        pass
    return removed


def cleanup_stale_mei_dirs(temp_dir=None, max_age=24 * 3600, now=None,
                           current_mei=None):
    """清理 PyInstaller onefile 退出时没删掉的 _MEIxxxx 临时目录。

    onefile 每次启动解压到 %TEMP%\\_MEI<随机>，正常退出由引导程序
    删除；被 WebView2 子进程/更新拉起的新 exe 锁住时删除失败弹
    Warning 并留下目录。这里只删同时满足以下条件的目录，绝不误删
    正在运行的程序：名字匹配 _MEI<数字>、超过 max_age 未修改、
    内含 dist/index.html（抖藏的指纹，其它 onefile 程序没有）、
    且不是当前进程自己的 _MEIPASS。返回删除的目录列表。
    """
    import tempfile
    temp_dir = temp_dir or tempfile.gettempdir()
    current = os.path.abspath(current_mei) if current_mei else None
    cutoff = (time.time() if now is None else now) - max_age
    removed = []
    try:
        names = os.listdir(temp_dir)
    except OSError:
        return removed
    for name in names:
        if not re.fullmatch(r"_MEI\d+", name):
            continue
        path = os.path.join(temp_dir, name)
        if current and os.path.abspath(path) == current:
            continue
        try:
            if not os.path.isdir(path):
                continue
            if os.path.getmtime(path) > cutoff:
                continue
            if not os.path.isfile(
                    os.path.join(path, "dist", "index.html")):
                continue
            shutil.rmtree(path)
            removed.append(path)
        except OSError:
            pass
    return removed


def cleanup_leftovers_retry(exe_path, attempts=12, delay=5, sleep=time.sleep):
    """v1.4.7 后台重试清理 old 残留：旧进程退出后文件解锁再删。"""
    removed=[]
    for i in range(attempts):
        removed += cleanup_leftovers(exe_path)
        plan=plan_paths(exe_path)
        left=[n for n in os.listdir(plan["exe_dir"]) if n.startswith("DouCang.old") and n.endswith(".exe")] if os.path.isdir(plan["exe_dir"]) else []
        if not left: break
        if i+1<attempts: sleep(delay)
    return removed
