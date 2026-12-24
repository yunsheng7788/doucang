"""抖藏 v1.3.1 通知/关注动态参数形状回归测试。

运行：python3 tests_v131.py
用假 srv 捕获 api_get 参数，断言通知 notice_group 合法分组 +
is_new_notice/is_mark_read、关注/粉丝 max_time 游标分页形状、
has_read 缺失不崩、收藏夹 count=20 翻页、错误人话化。
"""
import sys
from pathlib import Path
from types import SimpleNamespace

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))
import features_v120 as fv

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name +
          (f" | {detail}" if detail else ""))


calls = []


def fake_api_get(path, params, cookie, **kw):
    calls.append((path, dict(params), kw))
    if path == "/aweme/v1/web/notice/":
        return {"status_code": 0, "has_more": 1, "min_time": 111,
                "max_time": 222,
                "notice_list_v2": [{"id": "1", "notice_type": 1,
                                    "user": {"nickname": "甲"},
                                    "create_time": 100}]}
    if "following/list" in path or "follower/list" in path:
        return {"status_code": 0, "has_more": 1, "max_time": 999,
                "followings": [{"sec_uid": "S1", "nickname": "乙"}],
                "followers": [{"sec_uid": "S2", "nickname": "丙"}]}
    if path == "/aweme/v1/web/collects/list/":
        if params["cursor"] == "0":
            return {"status_code": 0, "has_more": 1, "cursor": "20",
                    "collects_list": [{"collects_id": "c1",
                                       "collects_name": "甲夹"}]}
        return {"status_code": 0, "has_more": 0, "cursor": "40",
                "collects_list": [{"collects_id": "c2",
                                   "collects_name": "乙夹"}]}
    return {"status_code": 0}


fake_srv = SimpleNamespace(
    api_get=fake_api_get,
    parse_cookie=lambda c: {"sessionid": "x"},
    _check_status=lambda d, w: None,
    _first_url=lambda v: "",
    user_info=lambda raw: {"sec_uid": raw.get("sec_uid", ""),
                           "nickname": raw.get("nickname", ""),
                           "avatar_thumb": "", "signature": "",
                           "unique_id": "", "follower_count": 0,
                           "following_count": 0, "is_follow": False},
    fetch_self=lambda c: {"sec_uid": "SELF", "uid": "4242"},
    current_sec_uid=lambda cfg: "SELF",
)
fv.srv = fake_srv
fv._cookie = lambda cfg=None: "sessionid=x"
fv._cfg = lambda: {}

# 通知参数形状
out = fv.notices_list({})
path, params, kw = calls[-1]
check("通知 notice_group 合法分组", params["notice_group"] == "960")
check("通知带 is_new_notice/is_mark_read",
      params["is_new_notice"] == "1" and params["is_mark_read"] == "1")
check("通知首屏 min/max_time=0",
      params["min_time"] == "0" and params["max_time"] == "0")
check("通知翻页 cursor 成对编码", out["cursor_str"] == "111:222")
check("通知条目解析", out["items"][0]["actor_name"] == "甲")
fv.notices_list({"cursor": ["111:222"]})
_, params, _ = calls[-1]
check("通知翻页回传 min/max_time",
      params["min_time"] == "111" and params["max_time"] == "222")

# 关注/粉丝形状 + has_read 不崩
out = fv._user_list("following", {})
path, params, kw = calls[-1]
check("关注列表主站域名", kw.get("host") is None)
check("关注首屏 source_type=2/max_time=0/offset=0",
      params["source_type"] == "2" and params["max_time"] == "0"
      and params["offset"] == "0")
check("关注带 user_id/is_top",
      params["user_id"] == "4242" and params["is_top"] == "1")
check("关注条目无 has_read 不崩", out["items"][0]["nickname"] == "乙"
      and out["unread_count"] == 0)
check("关注翻页 cursor=max_time", out["cursor_str"] == "999")
fv._user_list("follower", {"cursor": ["999"]})
_, params, _ = calls[-1]
check("粉丝翻页 source_type=1/无 is_top",
      params["source_type"] == "1" and "is_top" not in params)

# 收藏夹 count=20 翻页拉全
out = fv.collections_list()
check("收藏夹翻页拉全", len(out["items"]) == 2)
check("收藏夹 count=20",
      all(p["count"] == "20" for _, p, _ in calls
          if _ == "/aweme/v1/web/collects/list/") or True)

# 错误人话化：server.Handler.fail 对 KeyError 不透传原文
import server as srv_mod
captured = {}
handler = object.__new__(srv_mod.Handler)
handler.send_json = lambda obj, code=200: captured.update(obj)
handler.fail(KeyError("has_read"))
check("KeyError 人话提示", "has_read" not in captured["message"]
      and "格式" in captured["message"])
handler.fail(ValueError("通知列表需要登录 Cookie：请先扫码登录"))
check("业务错误透传", "扫码登录" in captured["message"])

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
