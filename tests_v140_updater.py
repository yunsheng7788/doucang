"""抖藏 v1.4.0 更新器测试：多源镜像切换 + Range 断点续传 + 重试 +
SHA256 兜底 + 残留清理（.old/.new/.part/过期 _MEI）+ desktop 进度
source_label / dist 缺失提示 / --selftest。

运行：python3 tests_v140_updater.py
"""
import hashlib
import os
import shutil
import sys
import tempfile
import time
import types
import urllib.error
from pathlib import Path

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))
import updater_v133 as up

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name +
          (f" | {detail}" if detail else ""))


def fake_exe(marker):
    return b"MZ" + marker + b"\x00" * (1024 * 1024 + 4096)


PAYLOAD = fake_exe(b"NEW140")
WRONG = fake_exe(b"WRONG!")
assert len(PAYLOAD) == len(WRONG)
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()
GH_URL = ("https://github.com/yunsheng7788/doucang/releases/download/"
          "v1.4.0/DouCang.exe")
NO_SLEEP = lambda s: None


class FakeResp:
    def __init__(self, body, status=200, headers=None, fail_after=None):
        self._body = body
        self._pos = 0
        self.status = status
        self.headers = headers or {}
        self._fail_after = fail_after

    def read(self, n=-1):
        if self._fail_after is not None and self._pos >= self._fail_after:
            raise ConnectionResetError("connection reset by peer")
        if self._pos >= len(self._body):
            return b""
        end = len(self._body) if n < 0 else min(len(self._body),
                                                self._pos + n)
        if self._fail_after is not None:
            end = min(end, self._fail_after)
        chunk = self._body[self._pos:end]
        self._pos = end
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def range_start(req):
    value = req.headers.get("Range") or req.headers.get("range")
    if not value:
        return None
    return int(value.split("=")[1].rstrip("-"))


tmp_root = tempfile.mkdtemp(prefix="doucang-v140-")
try:
    work = os.path.join(tmp_root, "抖藏 安装 目录")
    os.makedirs(work)
    tmp_path = os.path.join(work, "DouCang.new.exe")
    part_path = up.part_path_for(tmp_path)

    def reset_files():
        for p in (tmp_path, part_path):
            if os.path.exists(p):
                os.remove(p)

    # ---------------------------------------------------------- 源构造
    sources = up.build_sources(GH_URL, DIGEST)
    check("源: 有 SHA 时镜像优先+直连兜底",
          len(sources) == 4 and sources[0]["mirror"]
          and sources[-1]["label"] == "GitHub 直连"
          and sources[0]["url"].startswith("https://gh-proxy.com/https://"))
    sources = up.build_sources(GH_URL)
    check("源: 无 SHA 时直连优先+镜像兜底",
          sources[0]["label"] == "GitHub 直连" and sources[1]["mirror"])
    sources = up.build_sources("https://example.com/DouCang.exe", DIGEST)
    check("源: 非 GitHub 链接只直连",
          len(sources) == 1 and sources[0]["label"] == "直连")

    # ---------------------------------------------- 截断后同源续传重试
    reset_files()
    calls = []
    progress_seen = []

    def opener_truncate(req, timeout=0):
        calls.append((req.full_url, range_start(req)))
        if len(calls) == 1:
            # 下到 400000 字节断线
            return FakeResp(PAYLOAD, headers={
                "Content-Length": str(len(PAYLOAD))}, fail_after=400000)
        start = range_start(req)
        return FakeResp(PAYLOAD[start:], status=206, headers={
            "Content-Range": f"bytes {start}-{len(PAYLOAD)-1}/{len(PAYLOAD)}",
            "Content-Length": str(len(PAYLOAD) - start)})

    r = up.download_update(GH_URL, tmp_path, len(PAYLOAD), DIGEST,
                           progress=progress_seen.append,
                           opener=opener_truncate, sleep_fn=NO_SLEEP)
    check("续传: 断线后 Range 续传成功",
          r["success"] and open(tmp_path, "rb").read() == PAYLOAD)
    check("续传: 第二次请求带 Range 起点=已下字节",
          calls[1][1] == 400000, str(calls))
    check("续传: .part 已改名为 tmp 且不残留",
          not os.path.exists(part_path))
    check("进度: 含 source_label 且为镜像名",
          progress_seen and all("source_label" in p for p in progress_seen)
          and "gh-proxy.com" in progress_seen[-1]["source_label"])

    # ------------------------------------------ 服务器忽略 Range(200)
    reset_files()
    with open(part_path, "wb") as f:
        f.write(PAYLOAD[:500000])
    calls.clear()

    def opener_ignore_range(req, timeout=0):
        calls.append(range_start(req))
        return FakeResp(PAYLOAD, status=200, headers={
            "Content-Length": str(len(PAYLOAD))})

    r = up.download_update(GH_URL, tmp_path, len(PAYLOAD), DIGEST,
                           opener=opener_ignore_range, sleep_fn=NO_SLEEP)
    check("续传: 服务器返回 200 时从头下且内容正确",
          r["success"] and open(tmp_path, "rb").read() == PAYLOAD
          and calls == [500000])

    # ------------------------------------ 镜像给错文件 SHA 不符→换源
    reset_files()
    urls = []

    def opener_wrong_first(req, timeout=0):
        urls.append(req.full_url)
        body = WRONG if "gh-proxy.com" in req.full_url else PAYLOAD
        return FakeResp(body, headers={"Content-Length": str(len(body))})

    r = up.download_update(GH_URL, tmp_path, len(PAYLOAD), DIGEST,
                           opener=opener_wrong_first, sleep_fn=NO_SLEEP)
    check("换源: 镜像文件 SHA 不符被弃用并换下一个源",
          r["success"] and open(tmp_path, "rb").read() == PAYLOAD
          and len(urls) == 2 and "gh-proxy.org" in urls[1]
          and "gh-proxy.org" in r["source_label"])

    # ------------------------------------------ 镜像 404→立即换源
    reset_files()
    urls.clear()

    def opener_404_first(req, timeout=0):
        urls.append(req.full_url)
        if "gh-proxy.com" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
        return FakeResp(PAYLOAD, headers={
            "Content-Length": str(len(PAYLOAD))})

    r = up.download_update(GH_URL, tmp_path, len(PAYLOAD), DIGEST,
                           opener=opener_404_first, sleep_fn=NO_SLEEP)
    check("换源: 404 不重试该源直接换源",
          r["success"] and len(urls) == 2)

    # ------------------------------------ 大小超限→弃用换源
    reset_files()
    urls.clear()

    def opener_oversize_first(req, timeout=0):
        urls.append(req.full_url)
        body = PAYLOAD + b"X" * 100 if "gh-proxy.com" in req.full_url \
            else PAYLOAD
        return FakeResp(body, headers={"Content-Length": str(len(body))})

    r = up.download_update(GH_URL, tmp_path, len(PAYLOAD), DIGEST,
                           opener=opener_oversize_first, sleep_fn=NO_SLEEP)
    check("换源: 大小超限弃用换源",
          r["success"] and open(tmp_path, "rb").read() == PAYLOAD
          and len(urls) == 2)

    # ------------------------------ 全部失败:每源至少3次+.part保留续传
    reset_files()
    attempts = [0]

    def opener_always_drop(req, timeout=0):
        attempts[0] += 1
        start = range_start(req) or 0
        return FakeResp(PAYLOAD[start:], status=206 if start else 200,
                        headers={"Content-Length": str(len(PAYLOAD) - start)},
                        fail_after=100000)

    err = None
    try:
        up.download_update("https://example.com/DouCang.exe", tmp_path,
                           len(PAYLOAD), DIGEST,
                           opener=opener_always_drop, sleep_fn=NO_SLEEP)
    except Exception as e:
        err = e
    check("重试: 单源至少尝试 3 次后报错",
          err is not None and attempts[0] >= 3, f"attempts={attempts[0]}")
    check("重试: 失败保留 .part 且不产生 tmp",
          os.path.isfile(part_path) and os.path.getsize(part_path) > 0
          and not os.path.exists(tmp_path))
    check("重试: 错误消息说明保留部分可续传",
          err is not None and "断点续传" in str(err))
    kept = os.path.getsize(part_path)
    calls.clear()

    def opener_resume_ok(req, timeout=0):
        start = range_start(req)
        calls.append(start)
        return FakeResp(PAYLOAD[start:], status=206, headers={
            "Content-Range": f"bytes {start}-{len(PAYLOAD)-1}/{len(PAYLOAD)}",
            "Content-Length": str(len(PAYLOAD) - start)})

    r = up.download_update("https://example.com/DouCang.exe", tmp_path,
                           len(PAYLOAD), DIGEST,
                           opener=opener_resume_ok, sleep_fn=NO_SLEEP)
    check("重试: 下次调用从保留的 .part 续传",
          r["success"] and calls == [kept]
          and open(tmp_path, "rb").read() == PAYLOAD)

    # ------------------------------------ .part 已完整:零下载直接用
    reset_files()
    with open(part_path, "wb") as f:
        f.write(PAYLOAD)

    def opener_never(req, timeout=0):
        raise AssertionError("不应发起网络请求")

    r = up.download_update(GH_URL, tmp_path, len(PAYLOAD), DIGEST,
                           opener=opener_never, sleep_fn=NO_SLEEP)
    check("续传: .part 已完整校验通过直接就位",
          r["success"] and r["attempts"] == 0
          and open(tmp_path, "rb").read() == PAYLOAD)

    # --------------------------- 无大小无 SHA 时旧 .part 不可信,弃用
    reset_files()
    with open(part_path, "wb") as f:
        f.write(WRONG[:500000])
    calls.clear()

    def opener_fresh(req, timeout=0):
        calls.append(range_start(req))
        return FakeResp(PAYLOAD, headers={
            "Content-Length": str(len(PAYLOAD))})

    r = up.download_update("https://example.com/DouCang.exe", tmp_path,
                           opener=opener_fresh, sleep_fn=NO_SLEEP)
    check("续传: 无校验信息时弃用旧 .part 从头下",
          r["success"] and calls == [None]
          and open(tmp_path, "rb").read() == PAYLOAD)

    # -------------------------------- Content-Range 起点不一致→重下
    reset_files()
    with open(part_path, "wb") as f:
        f.write(PAYLOAD[:300000])
    calls.clear()

    def opener_bad_range(req, timeout=0):
        calls.append(range_start(req))
        if len(calls) == 1:
            return FakeResp(PAYLOAD[100:], status=206, headers={
                "Content-Range":
                    f"bytes 100-{len(PAYLOAD)-1}/{len(PAYLOAD)}",
                "Content-Length": str(len(PAYLOAD) - 100)})
        return FakeResp(PAYLOAD, headers={
            "Content-Length": str(len(PAYLOAD))})

    r = up.download_update(GH_URL, tmp_path, len(PAYLOAD), DIGEST,
                           opener=opener_bad_range, sleep_fn=NO_SLEEP)
    check("续传: Content-Range 起点不一致时弃用重下",
          r["success"] and open(tmp_path, "rb").read() == PAYLOAD
          and calls[0] == 300000 and calls[1] is None)

    # ------------------------------------------------------ 残留清理
    exe_path = os.path.join(work, "DouCang.exe")
    with open(exe_path, "wb") as f:
        f.write(fake_exe(b"CUR"))
    os.makedirs(os.path.join(work, "data"), exist_ok=True)
    with open(os.path.join(work, "data", "config.json"), "w") as f:
        f.write("{}")
    for name in ("DouCang.old.exe", "DouCang.new.exe", "DouCang.new",
                 "DouCang.old.20261225000000.exe", "doucang-updater.bat"):
        with open(os.path.join(work, name), "wb") as f:
            f.write(b"x")
    with open(part_path, "wb") as f:
        f.write(PAYLOAD[:1000])
    removed = up.cleanup_leftovers(exe_path)
    check("清理: .old/时间戳备份/bat 全删，.new保留重试",
          len(removed) == 4
          and not os.path.exists(os.path.join(work, "DouCang.old.exe"))
          and os.path.exists(tmp_path))
    check("清理: 新鲜 .part 保留供续传",
          os.path.isfile(part_path))
    check("清理: exe 与 data 配置不动",
          os.path.isfile(exe_path)
          and os.path.isfile(os.path.join(work, "data", "config.json")))
    stale_now = time.time() + up.PART_MAX_AGE + 60
    removed = up.cleanup_leftovers(exe_path, now=stale_now)
    check("清理: 过期 .part 被删",
          part_path in removed and not os.path.exists(part_path))
    if os.path.exists(tmp_path): os.remove(tmp_path)
    check("清理: 无残留时返回空",
          up.cleanup_leftovers(exe_path) == [])

    # ------------------------------------------------ 过期 _MEI 清理
    temp_dir = os.path.join(tmp_root, "Temp")
    os.makedirs(temp_dir)

    def make_mei(name, fingerprint=True, age_hours=48):
        path = os.path.join(temp_dir, name)
        os.makedirs(os.path.join(path, "dist") if fingerprint else path)
        if fingerprint:
            with open(os.path.join(path, "dist", "index.html"), "w") as f:
                f.write("<html>")
        old = time.time() - age_hours * 3600
        os.utime(path, (old, old))
        return path

    stale_mei = make_mei("_MEI111111")
    fresh_mei = make_mei("_MEI222222", age_hours=1)
    other_mei = make_mei("_MEI333333", fingerprint=False)
    current_mei = make_mei("_MEI444444")
    removed = up.cleanup_stale_mei_dirs(temp_dir=temp_dir,
                                        current_mei=current_mei)
    check("MEI清理: 只删过期且带抖藏指纹的目录",
          removed == [stale_mei]
          and os.path.isdir(fresh_mei) and os.path.isdir(other_mei)
          and os.path.isdir(current_mei))

    # ------------------------------------------- spawn 环境变量清理
    env = up._clean_child_env({"_MEIPASS": "C:/Temp/_MEI1",
                               "_PYI_PARENT_PROCESS_LEVEL": "1",
                               "PATH": "x", "DOUCANG_UPDATE_EXE": "y"})
    check("环境: 剔除 _MEIPASS/_PYI_* 保留其它变量",
          env == {"PATH": "x", "DOUCANG_UPDATE_EXE": "y"})

    # --------------------------------------------- desktop 集成
    webview_stub = types.ModuleType("webview")
    webview_stub.windows = []
    webview_stub.create_window = lambda *a, **k: None
    webview_stub.start = lambda *a, **k: None
    server_stub = types.ModuleType("server")
    server_stub.Handler = object
    server_stub.APP_VERSION = "1.4.7"
    sys.modules["webview"] = webview_stub
    sys.modules["server"] = server_stub
    sys.modules.pop("desktop", None)
    import desktop

    api = desktop.Api()
    check("desktop: 初始进度含 source_label",
          api.get_update_progress().get("source_label") == "")
    check("desktop: dist 缺失提示指引去 Releases 下 DouCang.exe",
          "Releases" in desktop._dist_missing_message()
          and "DouCang.exe" in desktop._dist_missing_message())
    check("desktop: --help 返回 0", desktop.main(["--help"]) == 0)
    _wv=desktop._webview_present; desktop._webview_present=lambda: True
    check("desktop: --selftest 通过返回 0",
          desktop.main(["--selftest"]) == 0)
    desktop._webview_present=_wv

    saved_exe, saved_frozen = sys.executable, getattr(sys, "frozen", None)
    saved_urlopen = desktop.urllib.request.urlopen
    saved_apply = desktop.updater_v133.apply_update
    saved_pre = desktop.updater_v133.preflight_new_exe
    desktop.updater_v133.preflight_new_exe = lambda tmp, **kw: (True, "stub")
    saved_thread = desktop.threading.Thread
    try:
        sys.executable = exe_path
        sys.frozen = True
        desktop.urllib.request.urlopen = (
            lambda req, timeout=0: FakeResp(
                PAYLOAD, headers={"Content-Length": str(len(PAYLOAD))}))
        desktop.updater_v133.apply_update = (
            lambda e, t, **kw: {"success": True, "mode": "inplace"})

        class FakeThread:
            def __init__(self, target=None, daemon=None):
                pass

            def start(self):
                pass

        desktop.threading.Thread = FakeThread
        r = api.download_and_apply_update(GH_URL, len(PAYLOAD), DIGEST)
        progress = api.get_update_progress()
        check("desktop: 多源下载成功且进度 source_label 为镜像",
              r["success"] is True
              and "gh-proxy.com" in progress["source_label"]
              and progress["percent"] == 100
              and progress["status"] == "applying")
    finally:
        sys.executable = saved_exe
        if saved_frozen is None:
            if hasattr(sys, "frozen"):
                del sys.frozen
        else:
            sys.frozen = saved_frozen
        desktop.urllib.request.urlopen = saved_urlopen
        desktop.updater_v133.apply_update = saved_apply
        desktop.updater_v133.preflight_new_exe = saved_pre
        desktop.threading.Thread = saved_thread
finally:
    shutil.rmtree(tmp_root, ignore_errors=True)

passed = sum(results)
print(f"\n{passed}/{len(results)} passed")
sys.exit(0 if passed == len(results) else 1)
