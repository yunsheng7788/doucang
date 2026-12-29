#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抖藏 v1.4.12 私信回复框（发送文字/表情）离线测试。

运行：python3 tests_v1412_dm_send.py（失败退出码非 0）
覆盖：
1. cmd 100 发送请求体字段号（1/2/3/4/6/7/8）与大整数 short_id 精确；
2. 文本 content JSON 形状（type/aweType/richTextInfos）与表情码透传；
3. 会话 ticket 只进后端缓存、has_ticket 下发、ticket 本身不下发；
4. send_message 全链（mock _im_post_full）：成功回执解析、服务端
   error_code 非 0 严格报错、无 ticket/空文本/超长提前拒绝、限频；
5. 图片/视频 send-media 明确未开通报错（不做假按钮）；
6. 路由分发 send/send-media 已注册，未知路径仍返回 None。
真机未验：写操作需 Gao 小号先测（见交付报告）。
"""
import json
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))
import dm_v130 as dm

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name +
          (f" | {detail}" if detail else ""))


fv = dm.pb_field_varint
fb = dm.pb_field_bytes
BIG_SHORT = 7301234567890123456

# ---------- 1. 发送请求体字段形状 ----------
body = dm.build_send_body("0:1:1001:2002", 1, str(BIG_SHORT),
                          dm.text_content("你好[微笑]"), 7,
                          "ticket-x", "cid-1")
f = dm.pb_parse(body)
check("send body conv_id/type", dm.pb_str(f, 1) == "0:1:1001:2002"
      and dm.pb_int(f, 2) == 1)
check("send body short_id 大整数精确", dm.pb_int(f, 3) == BIG_SHORT,
      repr(dm.pb_int(f, 3)))
check("send body message_type=7 ticket/client_id",
      dm.pb_int(f, 6) == 7 and dm.pb_str(f, 7) == "ticket-x"
      and dm.pb_str(f, 8) == "cid-1")
content = json.loads(dm.pb_str(f, 4))
check("text content 形状", content == {"type": 0, "text": "你好[微笑]",
                                       "aweType": 700,
                                       "richTextInfos": []},
      repr(content))
# 群聊 type=2 透传；无 ticket 时不写字段 7
f2 = dm.pb_parse(dm.build_send_body("0:2:9", 2, 0, "{}", 7, "", "c"))
check("群聊 conv_type=2 且无 ticket 不写字段7",
      dm.pb_int(f2, 2) == 2 and dm.pb_one(f2, 7) is None)

# ---------- 2. ticket 缓存与不下发 ----------
core = fb(1, "0:1:1001:2002") + fv(2, BIG_SHORT) + fv(3, 1) \
    + fb(4, "ticket-secret")
core += fb(6, fb(1, fv(1, 1001) + fb(5, "SEC_PEER"))
           + fb(1, fv(1, 2002) + fb(5, "SEC_ME")))
data = dm.pb_parse(fb(1, fb(1, core)))
items = dm.parse_conversations(data, "2002", "SEC_ME")
check("has_ticket 下发为 True", items and items[0]["has_ticket"] is True)
check("ticket 本身不下发前端",
      "ticket-secret" not in json.dumps(items, ensure_ascii=False))
check("ticket 已进后端缓存",
      dm._ticket_for("0:1:1001:2002") == "ticket-secret")

# ---------- 3. send_message 全链（mock 网络） ----------
orig = (dm._require_login, dm._im_post_full, dm._self_info)
dm._require_login = lambda what="私信": "sessionid=x"
dm._self_info = lambda cookie: ("2002", "SEC_ME")
sent = {}


def fake_post(path, command, payload, inbox_type, cookie):
    sent.update(path=path, command=command, payload=payload,
                inbox_type=inbox_type)
    # 回执：一条像消息的子结构（字段1=消息体）
    msg = fb(1, "0:1:1001:2002") + fb(3, "srv-9") + fv(4, 42) \
        + fv(6, 7) + fb(7, "2002") + fb(8, dm.text_content("你好[微笑]"))
    return 0, "", dm.pb_parse(fb(1, msg))


dm._im_post_full = fake_post
dm._send_last_at[0] = 0.0
try:
    res = dm.send_message({
        "conversation_id": "0:1:1001:2002", "conversation_type": 1,
        "conversation_short_id": str(BIG_SHORT), "text": "你好[微笑]",
        "client_message_id": "cid-1"})
    check("send 成功且回执解析", res["success"]
          and res["server_message_id"] == "srv-9" and res["index"] == 42,
          repr(res))
    check("send 走 cmd100 /v1/message/send",
          sent["command"] == 100 and sent["path"] == "/v1/message/send")
    pf = dm.pb_parse(sent["payload"])
    check("send 载荷带缓存 ticket 与 client_id",
          dm.pb_str(pf, 7) == "ticket-secret"
          and dm.pb_str(pf, 8) == "cid-1")

    # 限频：紧接着再发被拒
    try:
        dm.send_message({"conversation_id": "0:1:1001:2002",
                         "text": "第二条"})
        check("限频拒绝连发", False, "未抛错")
    except ValueError as e:
        check("限频拒绝连发", "频繁" in str(e), str(e))

    # 服务端 error_code 非 0：严格报错，不假装成功
    dm._send_last_at[0] = 0.0
    dm._im_post_full = lambda *a, **k: (403, "risk control", {})
    try:
        dm.send_message({"conversation_id": "0:1:1001:2002",
                         "text": "你好"})
        check("error_code 非0 严格报错", False, "未抛错")
    except ValueError as e:
        check("error_code 非0 严格报错",
              "403" in str(e) and "不要连点" in str(e), str(e))

    # 提前拒绝：无 ticket / 空文本 / 超长 / 缺会话
    for name, payload, needle in (
            ("无 ticket 拒绝", {"conversation_id": "0:1:9:9",
                                "text": "hi"}, "ticket"),
            ("空文本拒绝", {"conversation_id": "0:1:1001:2002",
                            "text": "  "}, "不能为空"),
            ("超长拒绝", {"conversation_id": "0:1:1001:2002",
                          "text": "x" * 1001}, "1000"),
            ("缺会话拒绝", {"text": "hi"}, "conversation_id")):
        dm._send_last_at[0] = 0.0
        try:
            dm.send_message(payload)
            check(name, False, "未抛错")
        except ValueError as e:
            check(name, needle in str(e), str(e))
finally:
    dm._require_login, dm._im_post_full, dm._self_info = orig

# ---------- 4. 图片/视频明确未开通 ----------
for kind, label in (("image", "图片"), ("video", "视频")):
    try:
        dm.send_media({"kind": kind})
        check(f"{label}发送明确未开通", False, "未抛错")
    except ValueError as e:
        check(f"{label}发送明确未开通",
              "暂未开通" in str(e) and label in str(e), str(e))

# ---------- 5. 路由注册 ----------
check("send 路由已注册",
      dm._POST_ROUTES.get("/api/app/messages/send") is dm.send_message)
check("send-media 路由已注册",
      dm._POST_ROUTES.get("/api/app/messages/send-media")
      is dm.send_media)
check("未知路径返回 None",
      dm.handle_post("/api/app/messages/nope", {}) is None)

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
