#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抖藏 v1.3.4 测试：搜索人机验证 + 私信聊天框 + 免打扰未读。

运行：python3 tests_v134.py（失败退出码非 0）
覆盖：
1. verify_check 响应 -> SearchVerifyRequired（need_verify/verify_url），
   用户/视频搜索均不再换频道重试风暴；冷却期 gate 直接抛不打接口，
   clear 后可重试；降频间隔生效；
2. Handler.fail 透传 need_verify/verify_url/error_kind；
3. 桌面验证窗口 URL 白名单与 Cookie 注入脚本（mock 逻辑）；
4. 自检建议区分 verify_check 与参数错误；
5. 表情：[黑脸] 文本渲染 Unicode、表情消息图片 URL 优先、无图兜底；
6. 发送者昵称头像补齐；群头像字段/成员头像宫格数据；
7. 免打扰会话识别、未读总数排除免打扰。
"""
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))
import server as srv
import features_v120 as fv
import dm_v130 as dm
import selfcheck_v132 as sc

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name +
          (f" | {detail}" if detail else ""))


COOKIE = ("sessionid=fake-session; UIFID_TEMP=fake-uifid; "
          "s_v_web_id=fake-fp; msToken=fake-ms")
VERIFY = {"status_code": 0, "has_more": 0, "data": [],
          "search_nil_info": {"search_nil_type": "verify_check",
                              "is_nil": True}}

# ============================================================ 搜索验证
srv.clear_search_verify_cooldown()
srv._search_last_at = 0.0
calls = []
orig_api_get = srv.api_get
srv.api_get = lambda *a, **k: (calls.append(a[0]), dict(VERIFY))[1]
try:
    srv.fetch_search_user("抖音", COOKIE)
    check("用户搜索 verify_check 抛 SearchVerifyRequired", False)
except srv.SearchVerifyRequired as e:
    check("用户搜索 verify_check 抛 SearchVerifyRequired",
          e.need_verify and e.error_kind == "verify_check")
    check("verify_url 指向抖音用户搜索页",
          e.verify_url.startswith("https://www.douyin.com/search/")
          and "type=user" in e.verify_url, e.verify_url)
check("verify_check 不打兜底接口（防重试风暴）", len(calls) == 1,
      str(calls))

# 冷却期：gate 直接抛，不打上游
calls.clear()
try:
    srv.fetch_search_user("别的词", COOKIE)
    check("冷却期搜索直接 need_verify", False)
except srv.SearchVerifyRequired:
    check("冷却期搜索直接 need_verify", True)
check("冷却期不打上游接口", calls == [], str(calls))

# 完成验证清冷却后可重试（上游恢复正常返回用户）
srv.clear_search_verify_cooldown()
srv._search_last_at = 0.0
srv.api_get = lambda *a, **k: {
    "status_code": 0, "has_more": 0,
    "user_list": [{"user_info": {"sec_uid": "SEC1", "nickname": "抖音"}}]}
users = srv.fetch_search_user("抖音官方", COOKIE)
check("清冷却后搜索恢复", [u["sec_uid"] for u in users] == ["SEC1"])

# 降频：连续两次 gate 至少间隔 _SEARCH_MIN_INTERVAL
srv.clear_search_verify_cooldown()
srv._search_last_at = 0.0
t0 = time.monotonic()
srv.search_gate("a", "user")
srv.search_gate("b", "user")
elapsed = time.monotonic() - t0
check("搜索降频间隔生效", elapsed >= srv._SEARCH_MIN_INTERVAL - 0.05,
      f"{elapsed:.2f}s")
srv.api_get = orig_api_get

# 视频搜索 verify_check 结构化 + 不换频道
fv.init(vars(srv)) if hasattr(fv, "init") else None
# features 模块 srv 命名空间与 server 同步关键函数
for name in ("search_gate", "mark_search_verify", "SearchVerifyRequired",
             "api_get", "parse_cookie", "_search_nil_detail"):
    if hasattr(fv, "srv") and fv.srv is not None:
        setattr(fv.srv, name, getattr(srv, name))
srv.clear_search_verify_cooldown()
srv._search_last_at = 0.0
vcalls = []
srv.api_get = lambda *a, **k: (vcalls.append(a[0]), dict(VERIFY))[1]
if hasattr(fv, "srv") and fv.srv is not None:
    fv.srv.api_get = srv.api_get
    fv.srv._cookie = lambda: COOKIE
try:
    fv.search_videos({"keyword": ["抖音"]})
    check("视频搜索 verify_check 抛 need_verify", False)
except srv.SearchVerifyRequired as e:
    check("视频搜索 verify_check 抛 need_verify",
          e.need_verify and "type=video" in e.verify_url, e.verify_url)
check("视频 verify 不换频道重试", len(vcalls) == 1, str(vcalls))
srv.api_get = orig_api_get
srv.clear_search_verify_cooldown()
srv._search_last_at = 0.0

# Handler.fail 透传
handler = srv.Handler.__new__(srv.Handler)
sent = {}
handler.send_json = lambda obj, code=200: sent.update(obj)
handler.fail(srv.SearchVerifyRequired("被拦", "抖音", "user"))
check("Handler.fail 透传 need_verify/verify_url/error_kind",
      sent.get("need_verify") is True
      and sent.get("error_kind") == "verify_check"
      and "douyin.com/search" in sent.get("verify_url", "")
      and sent.get("need_login") is False, str(sent)[:160])

# 自检建议区分
adv = sc.advice_for("search_nil_type=verify_check")
check("自检建议区分 verify_check（打开验证窗口）",
      "打开验证窗口" in adv and "参数没问题" in adv, adv)
adv2 = sc.advice_for("status_code=5 参数不合法")
check("自检建议区分参数错误", "参数" in adv2 and "验证窗口" not in adv2,
      adv2)

# ============================================================ 桌面验证窗口 mock
sys.modules.setdefault("webview", SimpleNamespace(
    create_window=lambda *a, **k: None, windows=[]))
import desktop  # noqa: E402

check("验证 URL 白名单放行抖音搜索页",
      desktop._valid_verify_url(
          "https://www.douyin.com/search/x?type=user")
      == "https://www.douyin.com/search/x?type=user")
check("验证 URL 拒绝站外地址改默认搜索页",
      desktop._valid_verify_url("https://evil.example.com/", "抖音")
      .startswith("https://www.douyin.com/search/"))
js = desktop._cookie_inject_js("sessionid=abc; bad name=x; UIFID=def; foo=bar")
check("Cookie 注入跳过身份票据只含合法名",
      "sessionid" not in js and "UIFID" not in js
      and "foo=bar" in js and "bad name" not in js, js[:120])
check("空 Cookie 不生成注入脚本", desktop._cookie_inject_js("") == "")

# ============================================================ 私信表情
fv_ = dm.pb_field_varint
fb_ = dm.pb_field_bytes


def msg(mid, mtype, content, sender=1001, sec="SEC_PEER"):
    raw = (fb_(1, "0:1:1001:2002") + fv_(3, mid) + fv_(4, 10)
           + fv_(6, mtype) + fv_(7, sender)
           + fb_(8, json.dumps(content, ensure_ascii=False))
           + fv_(10, 1735689600000) + fb_(14, sec))
    return dm.parse_message(dm.pb_parse(raw), "2002", "SEC_ME")


m = msg("1", 7, {"text": "哈哈[黑脸]好[捂脸][未知表情]"})
check("文本 [黑脸] 渲染 Unicode", "🌚" in m["text"] and "[黑脸]" not in m["text"],
      m["text"])
check("未知表情码原样保留", "[未知表情]" in m["text"], m["text"])
check("会话预览表情渲染", "🌚" in dm.message_summary(m))

m = msg("2", 5, {"text": "[黑脸]",
                 "emoji": {"url_list": ["https://example.com/e.gif"]}})
check("表情消息图片 URL 优先",
      m["kind"] == "emoji" and m["media"]["url"].endswith("e.gif"))
m = msg("3", 5, {"name": "黑脸"})
check("表情无图 Unicode 兜底", m["text"] == "🌚" and m["media"] is None,
      m["text"])
m = msg("4", 5, {"sticker": {"animate_url": "https://example.com/a.gif"}})
check("表情 sticker.animate_url 提取",
      m["media"] and m["media"]["url"].endswith("a.gif"))

# ============================================================ 发送者/群/免打扰
def participant(uid, sec):
    return fb_(1, fv_(1, uid) + fb_(5, sec))


def conv(conv_id, conv_type, participants, name="", badge=0, read_badge=0,
         mute=False, group_avatar=""):
    core = fb_(1, conv_id) + fv_(2, 7301234567890123456) \
        + fv_(3, conv_type)
    if name:
        core += fb_(5, name)
    core += fb_(6, b"".join(participant(u, s) for u, s in participants))
    if badge:
        core += fv_(10, badge)
    meta = fb_(5, name) if name else b""
    if group_avatar:
        meta += fb_(20, group_avatar)
    if meta:
        core += fb_(50, meta)
    setting = fv_(14, 0) + fv_(16, read_badge)
    if mute:
        setting += fv_(3, 1)
    core += fb_(51, setting)
    return fb_(1, fb_(1, core))


data = dm.pb_parse(
    conv("0:2:1", 2, [(1001, "SEC_A"), (1002, "SEC_B"), (2002, "SEC_ME")],
         name="测试群", badge=12, read_badge=2, mute=True,
         group_avatar="https://example.com/group-avatar.jpg")
    + conv("0:1:1001:2002", 1, [(1001, "SEC_PEER"), (2002, "SEC_ME")],
           badge=5, read_badge=2))
items = dm.parse_conversations(data, "2002", "SEC_ME")
group = next(i for i in items if i["is_group"])
single = next(i for i in items if not i["is_group"])
check("群聊识别+群名", group["group_name"] == "测试群")
check("群头像字段提取", group["avatar"].endswith("group-avatar.jpg"),
      group["avatar"])
check("免打扰识别", group["is_muted"] is True
      and group["mute_source"] == "setting.is_mute(3)")
check("正常会话非免打扰", single["is_muted"] is False)
check("参与者暴露供宫格/昵称", len(group["participants"]) == 3)

# 成员头像补齐（mock im/user/info）
dm.srv = SimpleNamespace(api_request=lambda *a, **k: {"data": [
    {"sec_uid": "SEC_A", "nickname": "甲",
     "avatar_thumb": {"url_list": ["https://example.com/a.jpg"]}},
    {"sec_uid": "SEC_B", "nickname": "乙",
     "avatar_thumb": {"url_list": ["https://example.com/b.jpg"]}},
    {"sec_uid": "SEC_PEER", "nickname": "对方",
     "avatar_thumb": {"url_list": ["https://example.com/p.jpg"]}},
    {"sec_uid": "SEC_ME", "nickname": "我",
     "avatar_thumb": {"url_list": ["https://example.com/me.jpg"]}},
]})
items = dm._fill_nicknames(items, COOKIE)
group = next(i for i in items if i["is_group"])
check("群成员头像补齐供宫格", len(group["member_avatars"]) >= 2,
      str(group["member_avatars"]))
check("群名不被成员昵称覆盖", group["nickname"] == "测试群")
single = next(i for i in items if not i["is_group"])
check("单聊对方昵称头像补齐", single["nickname"] == "对方"
      and single["avatar"].endswith("p.jpg"))

# 发送者信息补齐（自己/群成员）
msgs = [msg("10", 7, {"text": "群里的话"}, sender=1001, sec="SEC_A"),
        msg("11", 7, {"text": "我的话"}, sender=2002, sec="SEC_ME")]
msgs = dm._fill_sender_info(msgs, COOKIE)
check("群发送者昵称头像", msgs[0]["sender_nickname"] == "甲"
      and msgs[0]["sender_avatar"].endswith("a.jpg"))
check("自己发送者昵称头像", msgs[1]["sender_nickname"] == "我"
      and msgs[1]["sender_avatar"].endswith("me.jpg")
      and msgs[1]["is_self"] is True)

# 未读总数排除免打扰（conversations 求和逻辑同构验证）
unread_total = sum(max(0, i["unread_count"]) for i in items
                   if not i["is_muted"])
check("未读总数排除免打扰群", unread_total == 3, str(unread_total))
check("免打扰群未读仍保留原始数", group["unread_count"] == 10)

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
