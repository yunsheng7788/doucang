import copy, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import server

root = pathlib.Path(__file__).parent
checks = []
def ck(name, ok):
    checks.append(bool(ok)); print(("PASS " if ok else "FAIL ") + name)

BASE = {
    "cookie": "sessionid=x; UIFID=y", "sec_uid": "SEC1", "nickname": "大王",
    "current_sec_uid": "SEC1",
    "accounts": [{"sec_uid": "SEC1", "nickname": "大王", "avatar_thumb": "",
                  "unique_id": "ys1412", "cookie": "sessionid=x; UIFID=y",
                  "is_valid": True}],
}
state = {"cfg": copy.deepcopy(BASE), "calls": 0, "mode": "expired", "saved": 0}

def fake_get_config():
    return state["cfg"]

def fake_save(path, cfg):
    state["saved"] += 1
    state["cfg"] = cfg

def fake_fetch_self(cookie):
    state["calls"] += 1
    if state["mode"] == "expired":
        raise ValueError("没拿到账号信息，Cookie 可能已失效，请重新登录抖音网页版后复制")
    if state["mode"] == "network":
        raise OSError("timed out")
    return {"nickname": "大王", "sec_uid": "SEC1", "uid": "1",
            "unique_id": "ys1412", "avatar_thumb": ""}

server.get_config = fake_get_config
server.save_json = fake_save
server.fetch_self = fake_fetch_self

def reset(mode, cfg=None):
    state.update(cfg=copy.deepcopy(cfg or BASE), calls=0, mode=mode, saved=0)
    server._account_status_cache.clear()

# 过期：三态 expired + 写回 is_valid=False + 账号列表同步标记
reset("expired")
r = server.account_status()
ck("expired state", r["state"] == "expired" and r["expired"] and not r["valid"])
ck("expired message relogin", "登录已过期，点击重新扫码" in r["message"])
ck("expired persisted is_valid False", state["cfg"]["accounts"][0]["is_valid"] is False
   and r["accounts"][0]["is_valid"] is False and r["accounts"][0]["ck_state"] == "expired")
ck("expired keeps nickname", r["nickname"] == "大王" and r["current_sec_uid"] == "SEC1")
# 缓存：第二次不打上游
r2 = server.account_status()
ck("cache no upstream", state["calls"] == 1 and r2["cached"] and r2["state"] == "expired")
# force 手动刷新重查
server.account_status(force=True)
ck("force rechecks", state["calls"] == 2)

# 有效
reset("valid")
r = server.account_status()
ck("valid state", r["state"] == "valid" and r["valid"] and not r["need_login"])
ck("valid accounts synced", r["accounts"][0]["is_valid"] is True
   and r["accounts"][0]["ck_state"] == "valid")

# 未登录：无账号不打上游
reset("valid", {"cookie": "", "sec_uid": "", "accounts": [], "current_sec_uid": ""})
r = server.account_status()
ck("logged_out no upstream", r["state"] == "logged_out" and state["calls"] == 0
   and r["accounts"] == [] and r["current_sec_uid"] == "")

# 退出后：账号已删，当前账号清空（设置页不再显示原账号当前激活）
reset("valid", {"cookie": "", "sec_uid": "", "accounts": [], "current_sec_uid": ""})
ck("after logout current cleared", server.account_status()["current_sec_uid"] == "")

# 网络异常不误报过期
reset("network")
r = server.account_status()
ck("network unknown not expired", r["state"] == "unknown" and not r["expired"]
   and state["cfg"]["accounts"][0]["is_valid"] is True)

# 前端三处统一数据源静态检查
sidebar = (root / "frontend/src/components/layout/sidebar.tsx").read_text()
settings = (root / "frontend/src/components/settings/settings-view.tsx").read_text()
account = (root / "frontend/src/components/settings/settings-account.tsx").read_text()
selfcheck_ui = (root / "frontend/src/components/settings/settings-selfcheck.tsx").read_text()
selfcheck_py = (root / "selfcheck_v132.py").read_text()
ck("sidebar expired red relogin", "登录已过期，点击重新扫码" in sidebar and "bg-danger" in sidebar)
ck("sidebar logout emits sync", 'emitAccountsChanged({ action: "logout"' in sidebar)
ck("settings listens sync", "onAccountsChanged" in settings and "refreshAccountState" in settings)
ck("settings manual check", "检测登录状态" in account and "onCheckStatus" in settings)
ck("account expired/loggedout badges", "登录已过期" in account and "已退出" in account)
ck("selfcheck same source", "status_fn(force=True)" in selfcheck_py
   and "refreshAccountState" in selfcheck_ui)
ck("status route", "/api/app/accounts/status" in (root / "server.py").read_text())

import dm_v130
ck("emoji gaxiao/wuxiao backend", dm_v130.render_emoji_text("[尬笑][捂笑]") == "😅🤭")
emoji_ts = (root / "frontend/src/lib/emoji-text.tsx").read_text()
ck("emoji gaxiao/wuxiao frontend", "尬笑" in emoji_ts and "捂笑" in emoji_ts)
ck("emoji unified render", "renderEmojiText(c.last_message)" in (root / "frontend/src/components/v12/inbox-view.tsx").read_text())
print(f"{sum(checks)}/{len(checks)}")
sys.exit(0 if all(checks) else 1)
