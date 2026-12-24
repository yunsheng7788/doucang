#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抖藏 v1.3.3 私信历史/未读修复测试。

运行：python3 tests_v133_dm.py（失败退出码非 0）
覆盖：
1. 大整数 conversation_short_id（>2^53）后端输出为字符串、JSON 往返
   不丢精度、前端回传字符串后端 protobuf 编码精确；
2. get_by_conversation(301) envelope/body 字段形状；
3. 历史 cursor 大整数字符串输出；
4. 未读数提取：badge_count(10)-read_badge_count(51.16) 主来源、
   conv_unread_union 退路、last/read index 退路、无字段为 0；
5. 会话列表接口 unread_total 求和；
6. 单聊/群聊区分：conversation_type/成员数/会话 ID 段判定、群名与
   成员数提取、无群名兜底、补昵称不覆盖群名。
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

BIG_SHORT = 7301234567890123456          # 19 位，远超 2^53
BIG_CURSOR = 7319876543210987654
assert BIG_SHORT > 2 ** 53 and int(float(BIG_SHORT)) != BIG_SHORT


def participant(uid, sec):
    return fb(1, fv(1, uid) + fb(5, sec))


def conv_entry(short_id=BIG_SHORT, badge=None, read_badge=None,
               union=None, last_index=None, read_index=None,
               conv_id="0:1:1001:2002"):
    core = fb(1, conv_id) + fv(2, short_id) + fv(3, 1) + fb(4, "ticket-x")
    core += fb(6, participant(1001, "SEC_PEER")
               + participant(2002, "SEC_ME"))
    if badge is not None:
        core += fv(10, badge)
    core += fb(50, fb(5, "群聊名") + fv(12, 2002) + fb(13, "SEC_ME"))
    setting = b""
    if read_index is not None:
        setting += fv(14, read_index)
    if read_badge is not None:
        setting += fv(16, read_badge)
    if setting:
        core += fb(51, setting)
    if last_index is not None:
        core += fv(52, last_index)
    if union is not None:
        core += fb(70, union)
    return fb(1, fb(1, core))


def parse_one(**kw):
    data = dm.pb_parse(conv_entry(**kw))
    items = dm.parse_conversations(data, "2002", "SEC_ME")
    return items[0] if items else {}


# ---------- 1. 大整数 short_id 字符串全链路 ----------
it = parse_one(badge=5, read_badge=2)
check("short_id 输出为字符串且精确",
      it.get("conversation_short_id") == str(BIG_SHORT)
      and isinstance(it.get("conversation_short_id"), str),
      repr(it.get("conversation_short_id")))
wire = json.dumps(it, ensure_ascii=False)
back = json.loads(wire)
check("JSON 往返 short_id 不丢精度（字符串）",
      back["conversation_short_id"] == str(BIG_SHORT)
      and f'"{BIG_SHORT}"' in wire)
check("conversation_id/peer_uid 为字符串",
      isinstance(it.get("conversation_id"), str)
      and isinstance(it.get("peer_uid"), str))

# 前端回传字符串 -> 后端编码精确（模拟 history query / export body）
body = dm.build_history_body(it["conversation_id"], 1,
                             back["conversation_short_id"],
                             cursor=str(BIG_CURSOR), count=50)
fields = dm.pb_parse(body)
check("历史 body short_id 字符串回传编码精确",
      dm.pb_int(fields, 3) == BIG_SHORT)
check("历史 body cursor 字符串回传编码精确",
      dm.pb_int(fields, 5) == BIG_CURSOR)

# ---------- 2. get_by_conversation envelope 字段形状 ----------
env = dm.pb_parse(dm.build_envelope(dm._CMD_HISTORY, body, inbox_type=0))
inner = dm.pb_msg(dm.pb_msg(env, 8), 301)
check("envelope command=301/inbox=0",
      dm.pb_int(env, 1) == 301 and dm.pb_int(env, 6) == 0)
check("body 字段形状 1=str会话ID 2=类型 3=short_id 4=1 5=cursor 6=count",
      dm.pb_str(inner, 1) == "0:1:1001:2002"
      and dm.pb_int(inner, 2) == 1
      and dm.pb_int(inner, 3) == BIG_SHORT
      and dm.pb_int(inner, 4) == 1
      and dm.pb_int(inner, 5) == BIG_CURSOR
      and dm.pb_int(inner, 6) == 50)
body0 = dm.pb_parse(dm.build_history_body("0:1:1:2", "1", str(BIG_SHORT)))
check("首屏 cursor=0/count=50 默认形状",
      dm.pb_int(body0, 5) == 0 and dm.pb_int(body0, 6) == 50
      and dm.pb_int(body0, 3) == BIG_SHORT)

# ---------- 3. 历史 cursor 字符串输出 ----------
orig = (dm._require_login, dm._self_info, dm._history_page)
try:
    dm._require_login = lambda what="私信": "sessionid=x"
    dm._self_info = lambda cookie: ("2002", "SEC_ME")
    captured = {}

    def fake_page(cookie, conv_id, conv_type, short_id, cursor, count,
                  self_uid="", self_sec_uid=""):
        captured.update(conv_id=conv_id, short_id=short_id, cursor=cursor)
        return [], BIG_CURSOR, True

    dm._history_page = fake_page
    resp = dm.history({"conversation_id": ["0:1:1001:2002"],
                       "conversation_short_id": [str(BIG_SHORT)],
                       "conversation_type": ["1"],
                       "cursor": [str(BIG_CURSOR)]})
    check("history 接口 short_id/cursor 字符串解析精确",
          captured.get("short_id") == BIG_SHORT
          and captured.get("cursor") == BIG_CURSOR)
    check("history 响应 cursor 为字符串且精确",
          resp.get("cursor") == str(BIG_CURSOR)
          and isinstance(resp.get("cursor"), str))
finally:
    dm._require_login, dm._self_info, dm._history_page = orig

# export 入口同样接受字符串 short_id（只验解析不真跑导出线程）
orig_thread = dm.threading.Thread
try:
    dm._require_login = lambda what="私信": "sessionid=x"
    seen = {}

    class FakeThread:
        def __init__(self, target=None, args=(), **kw):
            seen["args"] = args

        def start(self):
            pass

    dm.threading.Thread = FakeThread
    dm.export_start({"conversation_id": "0:1:1001:2002",
                     "conversation_short_id": str(BIG_SHORT),
                     "conversation_type": 1,
                     "conversation_name": "对方"})
    # args: (job, cookie, conv_id, conv_type, short_id, conv_name, save_dir)
    check("export 字符串 short_id 解析精确",
          seen.get("args", (None,) * 5)[4] == BIG_SHORT)
finally:
    dm.threading.Thread = orig_thread
    dm._require_login = orig[0]

# ---------- 4. 未读数提取 ----------
check("未读=badge(5)-read_badge(2)=3",
      parse_one(badge=5, read_badge=2).get("unread_count") == 3)
check("未读 badge 原始字段透出供核对",
      parse_one(badge=5, read_badge=2).get("badge_count") == 5
      and parse_one(badge=5, read_badge=2).get("read_badge_count") == 2)
check("未读 badge=read_badge 时为 0",
      parse_one(badge=4, read_badge=4).get("unread_count") == 0)
check("未读 read_badge>badge 时钳制 0",
      parse_one(badge=1, read_badge=9).get("unread_count") == 0)
check("未读无 read_badge 时=badge",
      parse_one(badge=7).get("unread_count") == 7)
union = (fb(1, fv(1, 0) + fb(2, fv(1, 6) + fv(2, 1)))
         + fb(1, fv(1, 1) + fb(2, fv(1, 3) + fv(2, 3))))
check("未读 badge 缺失退 conv_unread_union 求和=5",
      parse_one(union=union).get("unread_count") == 5)
check("未读 badge 存在时不叠加 union",
      parse_one(badge=2, read_badge=0, union=union).get("unread_count") == 2)
check("未读退 last_index-read_index=8",
      parse_one(last_index=108, read_index=100).get("unread_count") == 8)
check("未读无任何字段为 0（不写死假数）",
      parse_one().get("unread_count") == 0)

# ---------- 5. 会话列表 unread_total ----------
orig2 = (dm._require_login, dm._self_info, dm._im_post, dm._fill_nicknames)
try:
    dm._require_login = lambda what="私信": "sessionid=x"
    dm._self_info = lambda cookie: ("2002", "SEC_ME")
    data = dm.pb_parse(
        conv_entry(badge=5, read_badge=2)
        + conv_entry(short_id=BIG_SHORT + 1, badge=10, read_badge=6,
                     conv_id="0:1:1003:2002"))
    dm._im_post = lambda *a, **k: data
    dm._fill_nicknames = lambda items, cookie: items
    resp = dm.conversations()
    check("conversations unread_total=3+4=7",
          resp.get("unread_total") == 7 and resp.get("unread_count") == 7,
          repr(resp.get("unread_total")))
    check("conversations 全部 short_id 为字符串",
          all(isinstance(x["conversation_short_id"], str)
              for x in resp["items"])
          and {x["conversation_short_id"] for x in resp["items"]}
          == {str(BIG_SHORT), str(BIG_SHORT + 1)})
finally:
    (dm._require_login, dm._self_info,
     dm._im_post, dm._fill_nicknames) = orig2

# ---------- 6. 单聊/群聊区分 ----------
def conv_entry2(conv_type=1, members=((1001, "SEC_PEER"), (2002, "SEC_ME")),
                core_name="", metadata_name="", conv_id=None,
                badge=None, read_badge=None):
    if conv_id is None:
        conv_id = ("0:2:777000" if conv_type == 2
                   else "0:1:1001:2002")
    core = fb(1, conv_id) + fv(2, BIG_SHORT)
    if conv_type is not None:
        core += fv(3, conv_type)
    core += fb(4, "ticket-x")
    if core_name:
        core += fb(5, core_name)
    if members:
        core += fb(6, b"".join(participant(u, s) for u, s in members))
    if badge is not None:
        core += fv(10, badge)
    if metadata_name:
        core += fb(50, fb(5, metadata_name) + fv(12, 2002)
                   + fb(13, "SEC_ME"))
    if read_badge is not None:
        core += fb(51, fv(16, read_badge))
    return fb(1, fb(1, core))


def parse_one2(**kw):
    items = dm.parse_conversations(dm.pb_parse(conv_entry2(**kw)),
                                   "2002", "SEC_ME")
    return items[0] if items else {}


GROUP5 = ((1001, "SEC_A"), (1002, "SEC_B"), (1003, "SEC_C"),
          (1004, "SEC_D"), (2002, "SEC_ME"))
g = parse_one2(conv_type=2, members=GROUP5, core_name="摸金小分队",
               badge=9, read_badge=4)
check("群聊 type=2 判定 group/is_group",
      g.get("chat_type") == "group" and g.get("is_group") is True
      and g.get("chat_type_source") == "conversation_type=2")
check("群聊群名/成员数/显示名提取",
      g.get("group_name") == "摸金小分队"
      and g.get("member_count") == 5
      and g.get("participant_count") == 5
      and g.get("display_name") == "摸金小分队"
      and g.get("nickname") == "摸金小分队")
check("群聊大整数 short_id/未读不回退",
      g.get("conversation_short_id") == str(BIG_SHORT)
      and g.get("unread_count") == 5)
s = parse_one2(conv_type=1)
check("单聊 type=1 判定 single",
      s.get("chat_type") == "single" and s.get("is_group") is False
      and s.get("group_name") == "" and s.get("member_count") == 2)
check("群名 metadata(50) 兜底提取",
      parse_one2(conv_type=2, members=GROUP5,
                 metadata_name="元数据群名").get("group_name")
      == "元数据群名")
check("type 缺失成员>2 判定群聊",
      parse_one2(conv_type=None, members=GROUP5[:4],
                 conv_id="0:9:1").get("chat_type") == "group")
check("type 缺失会话ID段=2 判定群聊",
      parse_one2(conv_type=None, conv_id="0:2:777000").get("chat_type")
      == "group")
check("type 缺失会话ID段=1 判定单聊",
      parse_one2(conv_type=None, members=(),
                 conv_id="0:1:1001:2002").get("chat_type") == "single")
check("type=1 但成员>2 以成员证据判群聊",
      parse_one2(conv_type=1, members=GROUP5[:3]).get("chat_type")
      == "group")
check("单聊 metadata 名字不误判群聊",
      parse_one2(conv_type=1, metadata_name="备注名").get("chat_type")
      == "single")
g2 = parse_one2(conv_type=2, members=GROUP5[:3])
check("群聊无群名显示 群聊（N人）不编造群名",
      g2.get("group_name") == ""
      and g2.get("display_name") == "群聊（3人）"
      and g2.get("nickname") == "群聊（3人）")
check("成员去重计数",
      parse_one2(conv_type=2, members=GROUP5[:3] + GROUP5[:1])
      .get("member_count") == 3)

# _fill_nicknames：群聊不被群成员昵称/头像覆盖，单聊照常补齐
orig_srv = dm.srv
try:
    import types as _types
    calls = []

    def fake_user_info(path, params, cookie, method="GET", data=None,
                       **kw):
        calls.append(json.loads(data["sec_user_ids"]))
        return {"data": [{"sec_uid": sec, "nickname": "成员昵称",
                          "avatar_thumb": {"url_list": ["https://x/a.jpg"]}}
                         for sec in json.loads(data["sec_user_ids"])]}

    dm.srv = _types.SimpleNamespace(api_request=fake_user_info)
    filled = dm._fill_nicknames(
        [dict(g), parse_one2(conv_type=1)], "sessionid=x")
    # v1.3.4：群成员头像补齐供宫格，但群名/群头像不被成员覆盖
    check("补昵称不覆盖群名/群头像",
          filled[0]["nickname"] == "摸金小分队"
          and filled[0]["avatar"] == ""
          and len(filled[0].get("member_avatars") or []) > 0)
    check("补昵称单聊仍补对方昵称头像",
          filled[1]["nickname"] == "成员昵称"
          and filled[1]["display_name"] == "成员昵称"
          and filled[1]["avatar"] == "https://x/a.jpg")
finally:
    dm.srv = orig_srv

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
