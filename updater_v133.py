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
"""
import hashlib
import os
import shutil
import subprocess
from datetime import datetime

MIN_EXE_SIZE = 1024 * 1024  # 新 exe 必须 > 1MB，防下载到错误页/截断文件
TMP_NAME = "DouCang.new.exe"
OLD_NAME = "DouCang.old.exe"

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


def _default_spawn(argv, cwd=None, env=None):
    """默认拉起方式：无窗口、脱离父进程、标准流丢弃。"""
    kwargs = {
        "cwd": cwd,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if env is not None:
        kwargs["env"] = env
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
    env = dict(os.environ)
    env["DOUCANG_UPDATE_EXE"] = exe_path
    env["DOUCANG_UPDATE_TMP"] = tmp_path
    env["DOUCANG_UPDATE_OLD"] = old_path
    env["DOUCANG_UPDATE_PID"] = str(int(pid) if pid else os.getpid())
    script = (
        "$ErrorActionPreference='Stop';"
        "$exe=$env:DOUCANG_UPDATE_EXE;"
        "$tmp=$env:DOUCANG_UPDATE_TMP;"
        "$old=$env:DOUCANG_UPDATE_OLD;"
        "$waitPid=[int]$env:DOUCANG_UPDATE_PID;"
        "try{Wait-Process -Id $waitPid -Timeout 120 "
        "-ErrorAction SilentlyContinue}catch{};"
        "Start-Sleep -Milliseconds 300;"
        "$deadline=(Get-Date).AddSeconds(60);$done=$false;"
        "while(-not $done -and (Get-Date) -lt $deadline){"
        "try{"
        "if(Test-Path -LiteralPath $old){"
        "Remove-Item -LiteralPath $old -Force -ErrorAction SilentlyContinue};"
        "if(Test-Path -LiteralPath $exe){"
        "Move-Item -LiteralPath $exe -Destination $old -Force};"
        "Move-Item -LiteralPath $tmp -Destination $exe -Force;"
        "$done=$true"
        "}catch{"
        "if(-not (Test-Path -LiteralPath $exe) -and "
        "(Test-Path -LiteralPath $old)){"
        "try{Move-Item -LiteralPath $old -Destination $exe -Force}catch{}};"
        "Start-Sleep -Milliseconds 500"
        "}};"
        "if(Test-Path -LiteralPath $exe){"
        "Start-Process -FilePath $exe "
        "-WorkingDirectory (Split-Path -Parent $exe)}"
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


def apply_update(exe_path, tmp_path, spawn=None, helper_launcher=None,
                 _rename=None, _replace=None):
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


def cleanup_leftovers(exe_path):
    """启动时清理更新残留：.old / .new / 带时间戳的旧备份。

    删不掉静默跳过（例如旧版进程还没完全退出），下次启动再清。
    返回实际删除的路径列表。绝不碰 exe 本身与 data 配置。
    """
    plan = plan_paths(exe_path)
    exe_dir = plan["exe_dir"]
    candidates = [plan["old_path"], plan["tmp_path"],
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
    return removed
