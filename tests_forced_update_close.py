"""强制更新 + 关闭选择测试（v1.4.12 一部分）。

运行：python3 tests_forced_update_close.py
覆盖：close_action 迁移/落盘/非法值、强制更新标志（跨版直升
最新、同版失败不放行、无更新包仍拦截）、Api 关闭选择桥、
前端拦截弹窗与不跳浏览器下载的静态断言。真机窗口/托盘行为
不在此列（需 Windows 实机）。
"""
import io
import json
import os
import pathlib
import sys
import tempfile
import time

os.environ["DOUCANG_DESKTOP"] = "1"
ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import desktop
import server
import updater_v133

checks = []


def ck(name, ok, detail=""):
    checks.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""))


# ---------- close_action 迁移 ----------
ck("迁移: 无配置->ask", server.normalize_close_action({}) == "ask")
ck("迁移: 旧 tray_minimize=True->tray",
   server.normalize_close_action({"tray_minimize": True}) == "tray")
ck("迁移: 旧 tray_minimize=False->ask(首次弹窗选)",
   server.normalize_close_action({"tray_minimize": False}) == "ask")
ck("迁移: close_action 优先于旧字段",
   server.normalize_close_action(
       {"close_action": "exit", "tray_minimize": True}) == "exit")
ck("迁移: 非法值->ask 不猜",
   server.normalize_close_action({"close_action": "hide"}) == "ask")
ck("决策: 退出流程中不再弹窗",
   desktop.decide_close_action({"close_action": "ask"}, quitting=True) == "exit")
ck("决策: ask/tray/exit 透传",
   desktop.decide_close_action({"close_action": "tray"}) == "tray"
   and desktop.decide_close_action({}) == "ask")

# ---------- 配置落盘（隔离临时 config，不碰真实 data） ----------
with tempfile.TemporaryDirectory() as td:
    orig = server.CONFIG_FILE
    server.CONFIG_FILE = pathlib.Path(td) / "config.json"
    try:
        server.save_app_config({"close_action": "tray"})
        cfg = server.get_config()
        ck("落盘: tray 同步旧 tray_minimize",
           cfg["close_action"] == "tray" and cfg["tray_minimize"] is True)
        server.save_app_config({"close_action": "exit",
                                "auto_check_update": False})
        cfg = server.get_config()
        ck("落盘: exit 同步 + 强制更新不可关",
           cfg["close_action"] == "exit" and cfg["tray_minimize"] is False
           and cfg["auto_check_update"] is True)
        server.save_app_config({"close_action": "bogus"})
        ck("落盘: 非法 close_action 不覆盖",
           server.get_config()["close_action"] == "exit")
        server.save_app_config({"tray_minimize": True})
        ck("落盘: 旧前端 tray_minimize 映射",
           server.get_config()["close_action"] == "tray")
        exposed = server.app_config()
        ck("暴露: app_config 带 close_action/强制标志",
           exposed["close_action"] == "tray"
           and exposed["tray_minimize"] is True
           and exposed["auto_check_update"] is True)
    finally:
        server.CONFIG_FILE = orig

# ---------- 强制更新检查 ----------
class FakeResp:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._body


def release(tag, assets=None):
    return {"tag_name": tag, "html_url": "h", "body": "notes",
            "assets": assets if assets is not None else [{
                "name": "DouCang.exe",
                "browser_download_url":
                    f"https://github.com/x/y/releases/download/{tag}/DouCang.exe",
                "size": 123, "digest": "sha256:abc"}]}


r = server.check_latest_release(
    opener=lambda req, timeout=15: FakeResp(release("v9.9.9")))
ck("强制: 跨版直升最新 forced+has_update",
   r["success"] and r["has_update"] and r["forced"]
   and r["direct_to_latest"] and r["version"] == "9.9.9"
   and r["download_url"].endswith("v9.9.9/DouCang.exe"))

orig_attempt = updater_v133.read_update_attempt
updater_v133.read_update_attempt = lambda base: {
    "version": "9.9.9", "status": "preflight_failed",
    "detail": "新版自检失败: version 不符"}
try:
    r = server.check_latest_release(
        opener=lambda req, timeout=15: FakeResp(release("v9.9.9")))
finally:
    updater_v133.read_update_attempt = orig_attempt
ck("强制: 同版上次失败不放行+原因透传",
   r["has_update"] and r["forced"] and r["update_failed_same_version"]
   and "自检失败" in r["update_failure_detail"]
   and "自检失败" in r["message"])

r = server.check_latest_release(
    opener=lambda req, timeout=15: FakeResp(release("v9.9.9", assets=[])))
ck("强制: 无更新包仍拦截(manual_only 不放行)",
   r["has_update"] and r["forced"] and r["manual_only"]
   and not r["download_url"])

r = server.check_latest_release(
    opener=lambda req, timeout=15: (_ for _ in ()).throw(OSError("down")))
ck("检查全失败: success=False 透传原因、不误锁",
   not r["success"] and not r["forced"] and "检查更新失败" in r["message"])

# ---------- Api 关闭选择桥 ----------
saved = []
orig_save = server.save_app_config
server.save_app_config = lambda body: saved.append(dict(body))
try:
    api = desktop.Api()
    events = []
    api.bind_close_handlers(
        quit_handler=lambda: events.append("quit"),
        minimize_handler=lambda: (events.append("tray"), (True, "ok"))[1],
        prompt_done=lambda: events.append("prompt_done"))
    res = api.resolve_close_choice("cancel", remember=True)
    ck("桥: cancel 不退出不落盘",
       res["success"] and saved == [] and events == ["prompt_done"])
    res = api.resolve_close_choice("tray", remember=True)
    ck("桥: tray 记住选择先落盘再最小化",
       res["success"] and saved == [{"close_action": "tray"}]
       and events[-1] == "tray")
    res = api.resolve_close_choice("bogus")
    ck("桥: 未知选择报错", not res["success"])
    api2 = desktop.Api()
    api2.bind_close_handlers(
        minimize_handler=lambda: (False, "系统托盘不可用"))
    res = api2.resolve_close_choice("tray", remember=False)
    ck("桥: 托盘不可用报具体原因不藏窗口",
       not res["success"] and "托盘不可用" in res["message"])
    res = api.resolve_close_choice("exit", remember=True)
    time.sleep(0.5)  # quit_app 延迟一拍执行
    ck("桥: exit 记住选择落盘后彻底退出",
       res["success"] and saved[-1] == {"close_action": "exit"}
       and events[-1] == "quit")
finally:
    server.save_app_config = orig_save

# ---------- 前端/桌面静态断言 ----------
def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


gate = read("frontend/src/components/layout/forced-update-gate.tsx")
close_dlg = read("frontend/src/components/layout/close-choice-dialog.tsx")
app = read("frontend/src/App.tsx")
tauri = read("frontend/src/lib/tauri.ts")
extra = read("frontend/src/components/settings/settings-extra.tsx")
about = read("frontend/src/components/settings/settings-about.tsx")
desk = read("desktop.py")

ck("前端: App 挂强制门+关闭弹窗、无旧可忽略提示",
   "<ForcedUpdateGate />" in app and "<CloseChoiceDialog />" in app
   and "getAutoCheckUpdate" not in app
   and "updatePrompt.dismissedVersion" not in app)
ck("前端: 强制门只有更新/退出、失败留弹窗重试",
   "立即更新" in gate and "退出软件" in gate and "重新更新" in gate
   and "稍后更新" not in gate and "取消" not in gate
   and "openExternalUrl" not in gate)
ck("前端: 关闭弹窗记住选择+退出/托盘/取消",
   "记住我的选择" in close_dlg and "最小化到托盘" in close_dlg
   and "退出软件" in close_dlg and "resolve_close_choice" in close_dlg)
ck("前端: 更新不跳浏览器下载",
   "已打开下载" not in tauri and "绝不静默跳浏览器" in tauri
   and "打开 Release 页面" not in about)
ck("前端: 设置关闭三选一+强制更新不可关",
   all(x in extra for x in ("每次询问", "直接退出", "最小化到托盘",
                            "启动强制检查更新", "close_action")))
ck("桌面: 退出销毁全部窗口+停托盘+强退兜底",
   "for w in list(webview.windows)" in desk and "_stop_tray()" in desk
   and "threading.Timer(3.0" in desk and "os._exit(0)" in desk)
ck("桌面: 关闭弹窗前端无响应兜底退出",
   "__doucangCloseReady" in desk and "doucang-close-request" in desk)

print(f"{sum(checks)}/{len(checks)}")
sys.exit(0 if all(checks) else 1)
