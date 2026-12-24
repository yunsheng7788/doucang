"""抖藏 v1.3.3 通知显示补全回归测试。

运行：python3 tests_v133_notice.py（失败退出码非 0）
按 notice_list_v2 真实嵌套构造点赞/评论/关注/@/赞评论五类响应，
断言昵称/头像/评论原文/作品标题封面/未读提取不占位，并覆盖
未读总数（顶层字段 / 本页计数 / 无条目已读字段时前 N 条推断）。
真实字段形状仍待 Gao 本机登录态验证。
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
          (f" | {detail}" if detail and not cond else ""))


def user(nick, uid):
    return {"nickname": nick, "uid": uid, "sec_uid": f"SEC{uid}",
            "unique_id": f"dy{uid}",
            "avatar_thumb": {"url_list": [f"https://img/{uid}.jpg"]},
            "avatar_medium": {"url_list": [f"https://img/{uid}m.jpg"]}}


def aweme(aid, desc):
    return {"aweme_id": aid, "desc": desc,
            "author": user("我自己", "SELF"),  # 作者是自己，不能误认触发者
            "video": {"cover": {"url_list": [f"https://img/c{aid}.jpg"]},
                      "origin_cover": {"url_list": [f"https://img/o{aid}.jpg"]}}}


# 真实嵌套：业务块多套一层（comment.comment），旧解析在此全部落空
RAW = [
    {"nid_str": "n1", "type": 1, "create_time": 1766000000, "has_read": False,
     "digg": {"user": user("点赞的阿强", "101"), "aweme": aweme("7001", "我的第一条作品")}},
    {"nid_str": "n2", "type": 31, "create_time": 1766000100, "has_read": False,
     "comment": {"comment": {"cid": "c900", "text": "拍得真好，求教程！",
                             "aweme_id": "7002", "create_time": 1766000100,
                             "user": user("评论的小美", "102")},
                 "aweme": aweme("7002", "海边日落")}},
    {"nid_str": "n3", "type": 33, "create_time": 1766000200, "has_read": True,
     "follow": {"user": user("新粉丝老王", "103")}},
    {"nid_str": "n4", "type": 45, "create_time": 1766000300000, "is_read": 0,
     "comment": {"comment": {"cid": "c901", "text": "@我 快来看这个",
                             "aweme_id": "7003", "user": user("@我的阿丽", "104")},
                 "aweme": aweme("7003", "被@的作品")}},
    {"nid_str": "n5", "type": 41, "create_time": 1766000400, "has_read": True,
     "digg": {"users": [user("赞评论的阿杰", "105"), user("赞评论的阿珍", "106")],
              "merge_count": 2,
              "comment": {"cid": "c902", "text": "我原来的评论",
                          "aweme_id": "7004", "user": user("我自己", "SELF")},
              "aweme": aweme("7004", "赞评论的作品")}},
]

items = [fv.parse_notice_item(r) for r in RAW]
like, comment, follow, mention, clike = items

check("点赞昵称不占位", like["actor_name"] == "点赞的阿强", like["actor_name"])
check("点赞头像提取", like["actor_avatar"] == "https://img/101.jpg")
check("点赞动作/类型", like["action_text"] == "赞了你的作品" and like["type_code"] == 1)
check("点赞作品标题/封面/id", like["aweme_title"] == "我的第一条作品"
      and like["aweme_cover"] == "https://img/c7001.jpg" and like["aweme_id"] == "7001")
check("点赞未读", like["unread"] is True and like["has_read"] is False)

check("评论昵称不占位", comment["actor_name"] == "评论的小美", comment["actor_name"])
check("评论头像提取", comment["actor_avatar"] == "https://img/102.jpg")
check("评论原文提取", comment["content_text"] == "拍得真好，求教程！"
      and comment["comment"]["cid"] == "c900")
check("评论作品封面", comment["aweme_cover"] == "https://img/c7002.jpg")
check("评论未读", comment["unread"] is True)

check("关注昵称/头像", follow["actor_name"] == "新粉丝老王"
      and follow["actor_avatar"] == "https://img/103.jpg")
check("关注动作/sec_uid", follow["action_text"] == "关注了你"
      and follow["actor_sec_uid"] == "SEC103")
check("关注已读", follow["unread"] is False and follow["has_read"] is True)

check("@昵称/原文", mention["actor_name"] == "@我的阿丽"
      and mention["content_text"] == "@我 快来看这个")
check("@毫秒时间归一秒", mention["created_at"] == 1766000300, str(mention["created_at"]))
check("@is_read=0 未读", mention["unread"] is True)

check("赞评论触发者非作者本人", clike["actor_name"] == "赞评论的阿杰", clike["actor_name"])
check("赞评论合并用户数", len(clike["users"]) == 2 and clike["merge_count"] == 2)
check("赞评论动作", clike["action_text"] == "赞了你的评论")

# 未读总数：顶层字段优先 / 无顶层数本页 / 无条目字段时前 N 条推断
check("未读总数=顶层字段", fv._notice_total_unread(
    {"unread_count": 7}, [fv.parse_notice_item(r) for r in RAW]) == 7)
check("未读总数=本页计数", fv._notice_total_unread(
    {}, [fv.parse_notice_item(r) for r in RAW]) == 3)
no_flag = [{"nid_str": f"x{i}", "type": 33,
            "follow": {"user": user(f"粉丝{i}", str(200 + i))}} for i in range(4)]
inferred = [fv.parse_notice_item(r) for r in no_flag]
check("无已读字段按总数推断", fv._notice_total_unread({"unread_count": 2}, inferred) == 2
      and [it["unread"] for it in inferred] == [True, True, False, False])

# notices_list 全链路（假 srv）：返回 notices 别名 + unread_count
fv.srv = SimpleNamespace(
    parse_cookie=lambda c: {"sessionid": "x"},
    api_get=lambda path, params, cookie, **kw: {
        "status_code": 0, "has_more": 0, "min_time": 1, "max_time": 2,
        "unread_count": 3, "notice_list_v2": RAW},
    _first_url=lambda v: (v.get("url_list") or [""])[0] if isinstance(v, dict) else "")
fv._cookie = lambda cfg=None: "sessionid=x"
fv._cfg = lambda: {}
out = fv.notices_list({})
check("接口返回 unread_count", out["unread_count"] == 3, str(out.get("unread_count")))
check("接口返回 notices 别名", out["notices"] is out["items"] and len(out["items"]) == 5)
check("接口条目无占位昵称", all(it["actor_name"] not in ("", "抖音用户")
                                for it in out["items"]))

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
