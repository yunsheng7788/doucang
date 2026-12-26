"""抖藏 v1.3.3 内置更新重做测试（无 bat、无黑窗口、可回滚）。

运行：python3 tests_v133.py
覆盖：中文+空格路径 plan/apply 全流程、校验失败用例、回滚用例
（tmp 缺失 / replace 失败 / spawn 失败）、PowerShell helper 的
argv/env 断言（隐藏窗口、脚本纯 ASCII、路径走环境变量）、
cleanup_leftovers、desktop 更新进度字段形状与下载集成（桩网络）。
"""
import hashlib
import os
import shutil
import sys
import tempfile
import types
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
    """构造 >1MB、MZ 头的假 exe，marker 区分新旧版本。"""
    return b"MZ" + marker + b"\x00" * (1024 * 1024 + 4096)


def read(path):
    with open(path, "rb") as f:
        return f.read()


def expect_raises(fn):
    try:
        fn()
    except Exception as e:
        return e
    return None


# ---------------------------------------------------------------- plan
tmp_root = tempfile.mkdtemp(prefix="doucang-v133-")
try:
    install_dir = os.path.join(tmp_root, "抖藏 安装 目录")
    os.makedirs(install_dir)
    exe_path = os.path.join(install_dir, "DouCang.exe")
    plan = up.plan_paths(exe_path)
    check("plan: exe_dir 为中文+空格目录", plan["exe_dir"] == install_dir)
    check("plan: tmp=DouCang.new.exe 同目录",
          plan["tmp_path"] == os.path.join(install_dir, "DouCang.new.exe"))
    check("plan: old=DouCang.old.exe 同目录",
          plan["old_path"] == os.path.join(install_dir, "DouCang.old.exe"))
    check("plan: exe_path 原样保留", plan["exe_path"] == exe_path)

    # ------------------------------------------------------------ verify
    good = os.path.join(install_dir, "good.exe")
    payload = fake_exe(b"NEW")
    with open(good, "wb") as f:
        f.write(payload)
    digest = hashlib.sha256(payload).hexdigest()
    check("verify: 合法文件通过", up.verify_file(good) is True)
    check("verify: size 一致通过",
          up.verify_file(good, expected_size=len(payload)) is True)
    check("verify: sha256 一致通过",
          up.verify_file(good, expected_sha256=digest) is True)
    check("verify: sha256: 前缀+大写通过",
          up.verify_file(good,
                         expected_sha256="sha256:" + digest.upper()) is True)
    check("verify: size+sha 同时给通过",
          up.verify_file(good, len(payload), digest) is True)

    small = os.path.join(install_dir, "small.exe")
    with open(small, "wb") as f:
        f.write(b"MZ" + b"\x00" * 100)
    check("verify: 太小被拒",
          expect_raises(lambda: up.verify_file(small)) is not None)

    not_mz = os.path.join(install_dir, "notmz.exe")
    with open(not_mz, "wb") as f:
        f.write(b"<html>" + b"\x00" * (1024 * 1024 + 10))
    check("verify: 非 MZ 被拒",
          expect_raises(lambda: up.verify_file(not_mz)) is not None)
    check("verify: size 不符被拒",
          expect_raises(lambda: up.verify_file(
              good, expected_size=len(payload) + 1)) is not None)
    check("verify: sha256 不符被拒",
          expect_raises(lambda: up.verify_file(
              good, expected_sha256="0" * 64)) is not None)
    check("verify: 文件不存在被拒",
          expect_raises(lambda: up.verify_file(
              os.path.join(install_dir, "nope.exe"))) is not None)

    # ---------------------------------------------- apply 全流程（中文路径）
    old_payload = fake_exe(b"OLD")
    new_payload = fake_exe(b"NEW")
    with open(exe_path, "wb") as f:
        f.write(old_payload)
    with open(plan["tmp_path"], "wb") as f:
        f.write(new_payload)
    spawn_calls = []

    def fake_spawn(argv, cwd=None, env=None):
        spawn_calls.append({"argv": list(argv), "cwd": cwd, "env": env})

    result = up.apply_update(exe_path, plan["tmp_path"], spawn=fake_spawn)
    check("apply: 返回 inplace 成功",
          result["success"] and result["mode"] == "inplace")
    check("apply: 新文件就位", read(exe_path) == new_payload)
    check("apply: .old 保留旧版", read(plan["old_path"]) == old_payload)
    check("apply: tmp 已移走", not os.path.exists(plan["tmp_path"]))
    check("apply: spawn 路径为 exe 实际路径（中文）",
          spawn_calls and spawn_calls[0]["argv"] == [exe_path])
    check("apply: spawn cwd 为 exe 目录",
          spawn_calls and spawn_calls[0]["cwd"] == install_dir)

    # 预存上一轮 .old 时再更新：旧备份被清掉、本轮旧版成为 .old
    newer_payload = fake_exe(b"NEWER")
    with open(plan["tmp_path"], "wb") as f:
        f.write(newer_payload)
    result = up.apply_update(exe_path, plan["tmp_path"], spawn=fake_spawn)
    check("apply: 预存 .old 时仍成功", result["mode"] == "inplace")
    check("apply: .old 更新为本轮旧版", read(plan["old_path"]) == new_payload)
    check("apply: exe 为最新版", read(exe_path) == newer_payload)

    # .old 删不掉（模拟占用）时改名带时间戳保留，不挡更新
    real_remove = os.remove

    def locked_remove(path):
        if os.path.basename(str(path)) == "DouCang.old.exe":
            raise PermissionError("locked")
        return real_remove(path)

    with open(plan["tmp_path"], "wb") as f:
        f.write(fake_exe(b"V4"))
    up.os.remove = locked_remove
    try:
        result = up.apply_update(exe_path, plan["tmp_path"], spawn=fake_spawn)
    finally:
        up.os.remove = real_remove
    stamped = [n for n in os.listdir(install_dir)
               if n.startswith("DouCang.old.") and n.endswith(".exe")
               and n != "DouCang.old.exe"]
    check("apply: .old 删不掉时改名时间戳保留且更新成功",
          result["mode"] == "inplace" and len(stamped) == 1
          and read(exe_path).startswith(b"MZV4"))

    # ---------------------------------------------------------- 回滚用例
    current = read(exe_path)
    spawn_before = len(spawn_calls)
    err = expect_raises(lambda: up.apply_update(
        exe_path, plan["tmp_path"], spawn=fake_spawn))  # tmp 已不存在
    check("回滚: tmp 不存在抛错", err is not None)
    check("回滚: tmp 不存在时原 exe 原样", read(exe_path) == current)
    check("回滚: tmp 不存在时不 spawn", len(spawn_calls) == spawn_before)

    with open(plan["tmp_path"], "wb") as f:
        f.write(fake_exe(b"V5"))

    def bad_replace(src, dst):
        raise OSError("replace blocked")

    err = expect_raises(lambda: up.apply_update(
        exe_path, plan["tmp_path"], spawn=fake_spawn, _replace=bad_replace))
    check("回滚: replace 失败抛错", err is not None)
    check("回滚: replace 失败后原 exe 恢复", read(exe_path) == current)
    check("回滚: replace 失败后 tmp 保留",
          os.path.exists(plan["tmp_path"]))

    def bad_spawn(argv, cwd=None, env=None):
        raise OSError("spawn blocked")

    err = expect_raises(lambda: up.apply_update(
        exe_path, plan["tmp_path"], spawn=bad_spawn))
    check("回滚: spawn 失败抛错", err is not None)
    check("回滚: spawn 失败后原 exe 恢复", read(exe_path) == current)
    check("回滚: spawn 失败后新文件回到 tmp",
          read(plan["tmp_path"]).startswith(b"MZV5"))
    check("回滚: 全程 exe 路径始终有文件", os.path.isfile(exe_path))

    # ------------------------------------------- PowerShell helper 兜底
    argv, env = up.build_powershell_helper(
        exe_path, plan["tmp_path"], plan["old_path"], pid=4242)
    script = argv[-1]
    check("helper: -WindowStyle Hidden",
          "-WindowStyle" in argv
          and argv[argv.index("-WindowStyle") + 1] == "Hidden")
    check("helper: -NoProfile -NonInteractive",
          "-NoProfile" in argv and "-NonInteractive" in argv)
    check("helper: 脚本纯 ASCII",
          all(ord(c) < 128 for c in script))
    check("helper: 中文路径不进脚本",
          "抖藏" not in script and install_dir not in script)
    check("helper: 路径经环境变量传递",
          env.get("DOUCANG_UPDATE_EXE") == exe_path
          and env.get("DOUCANG_UPDATE_TMP") == plan["tmp_path"]
          and env.get("DOUCANG_UPDATE_OLD") == plan["old_path"]
          and env.get("DOUCANG_UPDATE_PID") == "4242")
    check("helper: 脚本含等待进程/备份/回滚/启动",
          "Get-Process" in script and "Move-Item" in script
          and "Start-Process" in script)
    flags = up._no_window_flags()
    check("helper/spawn: 标志含 CREATE_NO_WINDOW|DETACHED|NEW_GROUP",
          flags & up.CREATE_NO_WINDOW
          and flags & up.DETACHED_PROCESS
          and flags & up.CREATE_NEW_PROCESS_GROUP)

    # rename 运行中 exe 失败 -> fallback helper，exe/tmp 原样
    helper_calls = []

    def fake_helper(argv, cwd=None, env=None):
        helper_calls.append({"argv": list(argv), "cwd": cwd, "env": env})

    def locked_rename(src, dst):
        if os.path.abspath(str(src)) == exe_path:
            raise PermissionError("exe locked")
        return os.rename(src, dst)

    result = up.apply_update(exe_path, plan["tmp_path"], spawn=fake_spawn,
                             helper_launcher=fake_helper,
                             _rename=locked_rename)
    check("fallback: rename 失败走 powershell 模式",
          result["success"] and result["mode"] == "powershell")
    check("fallback: helper 已启动且隐藏窗口",
          helper_calls and "-WindowStyle" in helper_calls[0]["argv"]
          and helper_calls[0]["env"]["DOUCANG_UPDATE_EXE"] == exe_path)
    check("fallback: exe/tmp 原样未动",
          read(exe_path) == current
          and read(plan["tmp_path"]).startswith(b"MZV5"))

    def bad_helper(argv, cwd=None, env=None):
        raise OSError("powershell missing")

    err = expect_raises(lambda: up.apply_update(
        exe_path, plan["tmp_path"], spawn=fake_spawn,
        helper_launcher=bad_helper, _rename=locked_rename))
    check("fallback: helper 启动失败抛错且 exe 原样",
          err is not None and read(exe_path) == current)

    # ------------------------------------------------- cleanup_leftovers
    with open(plan["old_path"], "wb") as f:  # 补一份 .old 残留凑齐三类
        f.write(fake_exe(b"STALE"))
    removed = up.cleanup_leftovers(exe_path)
    check("cleanup: .old/时间戳残留全清，.new保留重试",
          not os.path.exists(plan["old_path"])
          and os.path.exists(plan["tmp_path"])
          and not [n for n in os.listdir(install_dir)
                   if n.startswith("DouCang.old.")]
          and len(removed) >= 2)
    check("cleanup: exe 本身不动", read(exe_path) == current)
    os.remove(plan["tmp_path"])
    check("cleanup: 无残留时静默返回空",
          up.cleanup_leftovers(exe_path) == [])

    # ------------------------------------------- desktop 进度形状与集成
    webview_stub = types.ModuleType("webview")
    webview_stub.windows = []
    webview_stub.create_window = lambda *a, **k: None
    webview_stub.start = lambda *a, **k: None
    server_stub = types.ModuleType("server")
    server_stub.Handler = object
    sys.modules["webview"] = webview_stub
    sys.modules["server"] = server_stub
    sys.modules.pop("desktop", None)
    import desktop

    api = desktop.Api()
    progress = api.get_update_progress()
    check("进度: 初始字段齐全",
          {"percent", "downloaded", "total", "speed_bps",
           "status", "message"} <= set(progress)
          and progress["status"] == "idle")

    r = api.download_and_apply_update("https://example.com/DouCang.exe")
    check("desktop: 非打包版拒绝内置更新", r["success"] is False)

    saved_exe, saved_frozen = sys.executable, getattr(sys, "frozen", None)
    saved_urlopen = desktop.urllib.request.urlopen
    saved_apply = desktop.updater_v133.apply_update
    saved_pre = desktop.updater_v133.preflight_new_exe
    desktop.updater_v133.preflight_new_exe = lambda tmp, **kw: (True, "stub")
    saved_thread = desktop.threading.Thread
    try:
        sys.executable = exe_path
        sys.frozen = True
        r = api.download_and_apply_update("http://insecure.example/x.exe")
        check("desktop: 非 https 地址拒绝", r["success"] is False)

        # 桩下载：>1MB MZ 分两块返回，apply 桩记录参数不真替换
        dl_payload = fake_exe(b"DL")
        dl_digest = hashlib.sha256(dl_payload).hexdigest()

        class FakeResp:
            headers = {"Content-Length": str(len(dl_payload))}

            def __init__(self):
                self._chunks = [dl_payload[:600000], dl_payload[600000:]]

            def read(self, n=-1):
                return self._chunks.pop(0) if self._chunks else b""

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        desktop.urllib.request.urlopen = lambda req, timeout=0: FakeResp()
        apply_calls = []
        desktop.updater_v133.apply_update = (
            lambda e, t, **kw: apply_calls.append((e, t))
            or {"success": True, "mode": "inplace"})

        class FakeThread:
            def __init__(self, target=None, daemon=None):
                self.target = target

            def start(self):
                pass  # 不真退出测试进程

        desktop.threading.Thread = FakeThread
        r = api.download_and_apply_update(
            "https://example.com/DouCang.exe",
            expected_size=len(dl_payload),
            expected_sha256="sha256:" + dl_digest)
        progress = api.get_update_progress()
        check("desktop: 下载+校验+apply 成功",
              r["success"] is True and r.get("mode") == "inplace")
        check("desktop: apply 收到中文 exe/tmp 路径",
              apply_calls == [(exe_path, plan["tmp_path"])])
        check("进度: 完成时字段齐全且数值正确",
              progress["percent"] == 100
              and progress["downloaded"] == len(dl_payload)
              and progress["total"] == len(dl_payload)
              and isinstance(progress["speed_bps"], int)
              and progress["status"] == "applying"
              and bool(progress["message"]))

        # 校验失败（sha 不符）：不 apply、不退出、tmp 清理、错误透传
        apply_calls.clear()
        desktop.urllib.request.urlopen = lambda req, timeout=0: FakeResp()
        r = api.download_and_apply_update(
            "https://example.com/DouCang.exe",
            expected_sha256="0" * 64)
        progress = api.get_update_progress()
        check("desktop: sha 不符拒绝且不 apply",
              r["success"] is False and not apply_calls
              and "SHA256" in r["message"])
        check("desktop: 校验失败清理 tmp 且进度 error",
              not os.path.exists(plan["tmp_path"])
              and progress["status"] == "error"
              and progress["speed_bps"] == 0)

        # 下载失败：错误透传、tmp 清理
        def boom(req, timeout=0):
            raise OSError("network down")

        desktop.urllib.request.urlopen = boom
        r = api.download_and_apply_update("https://example.com/DouCang.exe")
        check("desktop: 下载失败透传错误",
              r["success"] is False and "network down" in r["message"]
              and not os.path.exists(plan["tmp_path"]))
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
