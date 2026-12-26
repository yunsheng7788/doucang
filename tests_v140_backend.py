#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抖藏 v1.4.0 后端测试（子任务B：私信/主页/格式）。

运行：python3 tests_v140_backend.py（失败退出码非 0）
覆盖：
1. 私信免打扰误判修复：metadata ext 里 "is_mute":0/false 等默认
   字段不再误判；setting 布尔位只认恰好 1；真免打扰仍识别；
   未读角标总数含正常会话、排除真免打扰；
2. 好友备注 remark 优先：display_name=备注（无备注=昵称），
   nickname 保持纯昵称，群成员/发送者同样带备注字段；
3. 作品格式分类 media_kind：video/images/live_photo/note，
   图集图片列表+BGM（video.play_addr 配乐陷阱）、实况动效地址
   对齐；推荐/关注动态/点赞/收藏/搜索/主页全列表统一输出；
4. 主页作品 444：降频间隔、退避重试、备用参数组合、非风控错误
   不重试、全部失败透传子接口名；概览作品失败不拖垮统计；
5. dist 缺失人话 HTML（指引 Releases 下 DouCang.exe，非 JSON）；
6. 语音条抓包下线：capture 路由 410、无 capture_manager。
"""
import io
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


COOKIE = "sessionid=fake-session; UIFID=fake-uifid; msToken=fake-ms"

# ============================================================ 1. 免打扰
fv_ = dm.pb_field_varint
fb_ = dm.pb_field_bytes


def participant(uid, sec):
    return fb_(1, fv_(1, uid) + fb_(5, sec))


def conv(conv_id, conv_type, participants, name="", badge=0, read_badge=0,
         setting_extra=b"", metadata_extra=b""):
    core = fb_(1, conv_id) + fv_(2, 7301234567890123456) \
        + fv_(3, conv_type)
    if name:
        core += fb_(5, name)
    core += fb_(6, b"".join(participant(u, s) for u, s in participants))
    if badge:
        core += fv_(10, badge)
    meta = (fb_(5, name) if name else b"") + metadata_extra
    if meta:
        core += fb_(50, meta)
    setting = fv_(14, 0) + fv_(16, read_badge) + setting_extra
    core += fb_(51, setting)
    return fb_(1, fb_(1, core))


PEER = [(1001, "SEC_PEER"), (2002, "SEC_ME")]
# 正常会话：metadata ext 带默认 is_mute:0/no_disturb:false（v1.3.4
# 子串匹配误判的真实形态），未读 3
normal = conv("0:1:1001:2002", 1, PEER, badge=5, read_badge=2,
              metadata_extra=fb_(10, json.dumps(
                  {"is_mute": 0, "no_disturb": False, "mute": 0,
                   "shield": 0})))
# 群名里带「免打扰」字样也不能误判
named = conv("0:2:9", 2, PEER + [(1003, "SEC_C")],
             name="免打扰测试群", badge=4, read_badge=0,
             metadata_extra=fb_(10, '{"is_mute":false}'))
# 真免打扰：setting.is_mute(3)=1
muted = conv("0:2:1", 2, PEER + [(1003, "SEC_C")], name="真免打扰群",
             badge=12, read_badge=2, setting_extra=fv_(3, 1))
# metadata 显式真值兜底
muted_meta = conv("0:1:1004:2002", 1, [(1004, "SEC_D"), (2002, "SEC_ME")],
                  badge=2, read_badge=0,
                  metadata_extra=fb_(10, '{"is_mute":1}'))
# setting(3) 大于 1（枚举/计数而非布尔）不误判
enum_setting = conv("0:1:1005:2002", 1,
                    [(1005, "SEC_E"), (2002, "SEC_ME")],
                    badge=1, read_badge=0, setting_extra=fv_(3, 7))
items = dm.parse_conversations(
    dm.pb_parse(normal + named + muted + muted_meta + enum_setting),
    "2002", "SEC_ME")
by_id = {i["conversation_id"]: i for i in items}
check("正常会话 ext is_mute:0 不误判免打扰",
      by_id["0:1:1001:2002"]["is_muted"] is False
      and by_id["0:1:1001:2002"]["unread_count"] == 3)
check("群名含「免打扰」字样不误判",
      by_id["0:2:9"]["is_muted"] is False)
check("setting.is_mute(3)=1 真免打扰仍识别",
      by_id["0:2:1"]["is_muted"] is True
      and by_id["0:2:1"]["mute_source"] == "setting.is_mute(3)")
check("metadata is_mute:1 显式真值识别",
      by_id["0:1:1004:2002"]["is_muted"] is True
      and by_id["0:1:1004:2002"]["mute_source"] == "metadata.mute")
check("setting(3)=7 非布尔值不误判",
      by_id["0:1:1005:2002"]["is_muted"] is False)
check("mute_debug 透传 setting 原始位供本机核对",
      by_id["0:2:1"]["mute_debug"]["setting_3"] == 1
      and by_id["0:1:1001:2002"]["mute_debug"]["setting_3"] == 0)
# 角标总数：正常 3 + 群名群 4 + enum 1 = 8；免打扰 10+2 排除
unread_total = sum(max(0, i["unread_count"]) for i in items
                   if not i["is_muted"])
check("角标总数含正常会话未读、排除真免打扰", unread_total == 8,
      str(unread_total))

# ============================================================ 2. 备注
dm.srv = SimpleNamespace(api_request=lambda *a, **k: {"data": [
    {"sec_uid": "SEC_PEER", "nickname": "对方昵称",
     "remark_name": "老王备注",
     "avatar_thumb": {"url_list": ["https://example.com/p.jpg"]}},
    {"sec_uid": "SEC_C", "nickname": "群成员丙", "remark_name": "丙备注",
     "avatar_thumb": {"url_list": ["https://example.com/c.jpg"]}},
    {"sec_uid": "SEC_ME", "nickname": "我",
     "avatar_thumb": {"url_list": ["https://example.com/me.jpg"]}},
]})
items = dm._fill_nicknames(items, COOKIE)
single = by_id["0:1:1001:2002"]
check("备注优先：display_name=备注、nickname=纯昵称",
      single["display_name"] == "老王备注"
      and single["nickname"] == "对方昵称"
      and single["remark"] == "老王备注"
      and single["remark_name"] == "老王备注")
group = by_id["0:2:1"]
member_c = next(p for p in group["participants"]
                if p["sec_uid"] == "SEC_C")
check("群成员备注字段", member_c.get("remark") == "丙备注"
      and member_c.get("display_name") == "丙备注")
check("群聊 display_name 仍是群名不被备注覆盖",
      group["display_name"] == "真免打扰群")

# 无备注回落昵称
dm.srv = SimpleNamespace(api_request=lambda *a, **k: {"data": [
    {"sec_uid": "SEC_PEER", "nickname": "只有昵称",
     "avatar_thumb": {"url_list": ["https://example.com/p.jpg"]}}]})
items2 = dm.parse_conversations(dm.pb_parse(normal), "2002", "SEC_ME")
items2 = dm._fill_nicknames(items2, COOKIE)
check("无备注 display_name=昵称",
      items2[0]["display_name"] == "只有昵称"
      and items2[0]["remark"] == "")

# 发送者备注
dm.srv = SimpleNamespace(api_request=lambda *a, **k: {"data": [
    {"sec_uid": "SEC_PEER", "nickname": "对方昵称",
     "remark_name": "老王备注",
     "avatar_thumb": {"url_list": ["https://example.com/p.jpg"]}}]})
msgs = dm._fill_sender_info(
    [{"sender_sec_uid": "SEC_PEER"}], COOKIE)
check("发送者备注/显示名",
      msgs[0]["sender_remark"] == "老王备注"
      and msgs[0]["sender_display_name"] == "老王备注"
      and msgs[0]["sender_nickname"] == "对方昵称")

# ============================================================ 3. 格式分类
AUTHOR = {"nickname": "作者甲", "sec_uid": "SEC_A", "uid": "42"}


def aweme_video(aid="111"):
    return {"aweme_id": aid, "aweme_type": 0, "desc": "普通视频",
            "create_time": 1700000000, "author": dict(AUTHOR),
            "video": {"duration": 15000,
                      "origin_cover": {"url_list":
                                       ["https://example.com/c.jpg"]},
                      "play_addr": {
                          "url_list": ["https://www.douyin.com/aweme/v1/"
                                       f"play/?video_id={aid}"],
                          "width": 720, "height": 1280}},
            "music": {"title": "歌", "author": "歌手",
                      "play_url": {"url_list":
                                   ["https://example.com/m.mp3"]}},
            "statistics": {"digg_count": 3}}


def aweme_images(aid="222"):
    # 图集陷阱：video.play_addr 是配乐 mp3，不是视频流
    return {"aweme_id": aid, "aweme_type": 68, "desc": "图集作品",
            "create_time": 1700000000, "author": dict(AUTHOR),
            "video": {"duration": 30000,
                      "play_addr": {"url_list":
                                    ["https://example.com/bgm.mp3"]}},
            "music": {"title": "图集配乐", "author": "歌手",
                      "play_url": {"url_list":
                                   ["https://example.com/bgm.mp3"]}},
            "images": [{"url_list": ["https://example.com/1.jpg"]},
                       {"url_list": ["https://example.com/2.jpg"]}],
            "statistics": {"digg_count": 5}}


def aweme_live(aid="333"):
    return {"aweme_id": aid, "aweme_type": 68, "desc": "实况照片",
            "create_time": 1700000000, "author": dict(AUTHOR),
            "video": {},
            "images": [
                {"url_list": ["https://example.com/l1.jpg"],
                 "video": {"play_addr": {"url_list":
                                         ["https://example.com/l1.mp4"]}}},
                {"url_list": ["https://example.com/l2.jpg"]},
                {"url_list": ["https://example.com/l3.jpg"],
                 "video": {"play_addr": {"url_list":
                                         ["https://example.com/l3.mp4"]}}}],
            "statistics": {"digg_count": 7}}


def aweme_note(aid="444"):
    return {"aweme_id": aid, "aweme_type": 68, "media_type": 2,
            "desc": "图文笔记正文" * 40, "create_time": 1700000000,
            "author": dict(AUTHOR), "video": {},
            "images": [{"url_list": ["https://example.com/n1.jpg"]}],
            "statistics": {"digg_count": 9}}


v = srv.summarize(aweme_video())
check("普通视频 media_kind=video", v["media_kind"] == "video"
      and v["best"] and v["duration"] == 15)
im = srv.summarize(aweme_images())
check("图集 media_kind=images+图片列表+BGM",
      im["media_kind"] == "images" and len(im["images"]) == 2
      and im["image_count"] == 2
      and im["bgm_url"] == "https://example.com/bgm.mp3")
check("图集 video.play_addr 配乐不作视频候选",
      im["candidates"] == [] and im["best"] is None
      and im["is_image_post"] is True and im["duration"] == 0)
lv = srv.summarize(aweme_live())
check("实况 media_kind=live_photo+动效地址对齐",
      lv["media_kind"] == "live_photo" and lv["has_live_photo"]
      and lv["live_photos"] == ["https://example.com/l1.mp4", "",
                                "https://example.com/l3.mp4"]
      and lv["live_photo_urls"] == ["https://example.com/l1.mp4",
                                    "https://example.com/l3.mp4"])
nt = srv.summarize(aweme_note())
check("图文笔记 media_kind=note", nt["media_kind"] == "note"
      and nt["is_image_post"] is True)

info = srv.video_info(lv)
check("video_info 实况字段统一输出",
      info["media_kind"] == "live_photo"
      and info["live_photo_urls"] == lv["live_photo_urls"]
      and info["has_live_photo"] is True
      and any(m.get("type") == "live_photo"
              and m.get("url") == "https://example.com/l1.mp4"
              for m in info["media_urls"])
      and len(info["media_urls"]) == 3)  # 槽位对齐全量
info_im = srv.video_info(im)
check("video_info 图集字段（media_type 兼容 image）",
      info_im["media_kind"] == "images"
      and info_im["media_type"] == "image"
      and info_im["image_urls"] == im["images"]
      and info_im["bgm_url"] == "https://example.com/bgm.mp3")
back = srv.item_from_video_info(info)
check("VideoInfo 回传下载保留实况字段",
      back["media_kind"] == "live_photo"
      and back["live_photo_urls"] == lv["live_photo_urls"]
      and back["is_image_post"] is True)

# 全列表接口统一：推荐/点赞/收藏/主页走 fetch_list/fetch_user_videos
orig_api_get, orig_api_request = srv.api_get, srv.api_request
orig_get_config, orig_current = srv.get_config, srv.current_sec_uid
srv.get_config = lambda: {}
srv.current_sec_uid = lambda cfg=None: "SEC_ME"
srv._PROFILE_MIN_INTERVAL = 0
srv._PROFILE_RETRY_DELAYS = (0, 0)
ALL = [aweme_video(), aweme_images(), aweme_live(), aweme_note()]
srv.api_get = lambda path, params, cookie, **kw: {
    "status_code": 0, "aweme_list": ALL, "max_cursor": 0, "has_more": 0}
srv.api_request = lambda path, params, cookie, **kw: {
    "status_code": 0, "aweme_list": ALL, "cursor": 0, "has_more": 0}
srv._resp_cache.clear(); getattr(srv,'_user_videos_stale',{}).clear()
for kind in ("liked", "collected"):
    r = srv.fetch_list(kind, COOKIE, "SEC_ME", "0", 20)
    kinds = [i["media_kind"] for i in r["items"]]
    check(f"{kind} 列表 media_kind 统一",
          kinds == ["video", "images", "live_photo", "note"], str(kinds))
srv._resp_cache.clear(); getattr(srv,'_user_videos_stale',{}).clear()
r = srv.fetch_user_videos("SEC_A", COOKIE, "0", 20)
check("主页作品 media_kind 统一",
      [i["media_kind"] for i in r["items"]] ==
      ["video", "images", "live_photo", "note"])
# 推荐流（_feed_once 走 api_get tab/feed）
srv.api_get = lambda path, params, cookie, **kw: {
    "status_code": 0, "aweme_list": ALL}
r = srv.fetch_list("feed", COOKIE, "SEC_ME", "0", 4)
check("推荐流 media_kind 统一",
      [i["media_kind"] for i in r["items"]] ==
      ["video", "images", "live_photo", "note"])

# 搜索 + 关注动态（features，走 video_info）
fv.init(vars(srv))
for name in ("api_get", "api_request", "summarize", "video_info",
             "filter_valid_awemes", "fetch_user_videos",
             "search_gate", "mark_search_verify",
             "SearchVerifyRequired", "_search_nil_detail",
             "parse_cookie", "_ck", "_cache_get", "_cache_put",
             "_check_status", "filter_valid_items", "_first_url",
             "user_info", "downloaded_aweme_ids", "enqueue_download",
             "summarize_list"):
    if hasattr(srv, name):
        setattr(fv.srv, name, getattr(srv, name))
fv.srv.current_cookie = lambda cfg=None: COOKIE
fv.srv.get_config = lambda: {}
fv.srv.current_sec_uid = lambda cfg=None: "SEC_ME"
fv.srv.parse_cookie = srv.parse_cookie
# search_videos 内部走 _search_single -> srv.api_get 形状较复杂，
# 这里直接验其组装路径同构：summarize+video_info（上面已覆盖），
# 关注动态走真实 following_feed（mock 关注列表+作者作品）
fv.srv.search_gate = lambda *a, **k: None
fv.srv.api_get = lambda path, params, cookie, **kw: {
    "status_code": 0, "has_more": 0,
    "data": [{"aweme_info": a} for a in ALL]}
try:
    r = fv.search_videos({"keyword": ["测试"]})
    kinds = [i["media_kind"] for i in r["items"]]
    check("搜索列表 media_kind 统一",
          kinds == ["video", "images", "live_photo", "note"],
          str(kinds))
except Exception as e:
    check("搜索列表 media_kind 统一", False, repr(e))
fv._user_list_orig = getattr(fv, "_user_list", None)
orig_user_list = fv._user_list
fv._user_list = lambda kind, query: {
    "items": [{"sec_uid": "SEC_A"}], "has_more": False,
    "cursor": "0", "cursor_str": "0"}
fv.srv.fetch_user_videos = srv.fetch_user_videos
srv.api_get = lambda path, params, cookie, **kw: {
    "status_code": 0, "aweme_list": ALL, "max_cursor": 0, "has_more": 0}
srv._resp_cache.clear(); getattr(srv,'_user_videos_stale',{}).clear()
try:
    r = fv.following_feed({})
    kinds = [i["media_kind"] for i in r["items"]]
    check("关注动态 media_kind 统一",
          sorted(kinds) == ["images", "live_photo", "note", "video"],
          str(kinds))
except Exception as e:
    check("关注动态 media_kind 统一", False, repr(e))
fv._user_list = orig_user_list

# ============================================================ 4. 主页 444
srv._resp_cache.clear(); getattr(srv,'_user_videos_stale',{}).clear()
calls = []


def flaky_444(path, params, cookie, **kw):
    calls.append(dict(params))
    if len(calls) < 3:
        raise ValueError("接口 HTTP 444")
    return {"status_code": 0, "aweme_list": [aweme_video()],
            "max_cursor": 99, "has_more": 1}


srv.api_get = flaky_444
r = srv.fetch_user_videos("SEC_A", COOKIE, "0", 18)
check("444 自动重试后成功+retry_count",
      len(r["items"]) == 1 and r["retry_count"] == 2
      and len(calls) == 3)
check("备用参数组合逐次变化（去时间线/最小集）",
      calls[0].get("need_time_list") == "1"
      and calls[1].get("need_time_list") == "0"
      and calls[1].get("count") == "10"
      and "whale_cut_token" not in calls[2]
      and calls[2].get("sec_user_id") == "SEC_A")
srv._resp_cache.clear(); getattr(srv,'_user_videos_stale',{}).clear()
calls.clear()
srv.api_get = lambda path, params, cookie, **kw: (
    calls.append(1), (_ for _ in ()).throw(
        ValueError("Cookie 已失效，请重新登录")))[1]
try:
    srv.fetch_user_videos("SEC_A", COOKIE, "0", 18)
    check("非风控错误不重试", False)
except ValueError as e:
    check("非风控错误不重试", len(calls) == 1
          and "主页作品列表" in str(e), str(e))
srv._resp_cache.clear(); getattr(srv,'_user_videos_stale',{}).clear()
calls.clear()


def always_444(path, params, cookie, **kw):
    calls.append(1)
    raise ValueError("接口 HTTP 444")


srv.api_get = always_444
try:
    srv.fetch_user_videos("SEC_A", COOKIE, "0", 18)
    check("444 三次尝试后透传子接口名", False)
except ValueError as e:
    check("444 三次尝试后透传子接口名",
          len(calls) == 3 and "主页作品列表" in str(e)
          and "/aweme/v1/web/aweme/post/" in str(e), str(e))

# 降频间隔生效
srv._PROFILE_MIN_INTERVAL = 0.25
srv._profile_last_at[0] = 0.0
t0 = time.monotonic()
srv._profile_gate()
srv._profile_gate()
check("aweme/post 降频间隔生效",
      time.monotonic() - t0 >= 0.2, f"{time.monotonic() - t0:.2f}s")
srv._PROFILE_MIN_INTERVAL = 0

# 概览：作品 444 不拖垮统计（features.profile_overview）
fv.srv.api_get = lambda path, params, cookie, **kw: {
    "status_code": 0,
    "user": {"sec_uid": "SEC_ME", "nickname": "我",
             "total_favorited": 10, "following_count": 1,
             "follower_count": 2, "aweme_count": 3,
             "avatar_thumb": {"url_list": ["https://example.com/a.jpg"]}}}
fv.srv.fetch_user_videos = lambda *a, **k: (_ for _ in ()).throw(
    ValueError("主页作品列表加载失败（/aweme/v1/web/aweme/post/）："
               "接口 HTTP 444"))
try:
    ov = fv.profile_overview()
    check("概览作品 444 不拖垮统计",
          ov["success"] is True and ov["work_count"] == 3
          and ov["top_works"] == [] and "444" in ov["works_error"])
except Exception as e:
    check("概览作品 444 不拖垮统计", False, repr(e))

# 自检同步：444 建议 + 格式分布 + 私信免打扰计数
check("自检 444 建议提及自动重试",
      "自动降频" in sc.advice_for("接口 HTTP 444"))
check("自检格式分布 detail",
      sc._kind_detail([{"media_kind": "video"},
                       {"media_kind": "live_photo"}])
      == "（视频1/实况1）")

srv.api_get, srv.api_request = orig_api_get, orig_api_request
srv.get_config, srv.current_sec_uid = orig_get_config, orig_current
srv._resp_cache.clear(); getattr(srv,'_user_videos_stale',{}).clear()

# ============================================================ 5. dist 缺失
html = srv._frontend_missing_html()
check("dist 缺失人话 HTML 指引 Releases 下 DouCang.exe",
      "DouCang.exe" in html and "releases" in html
      and "界面文件缺失" in html and not html.strip().startswith("{"))
handler = srv.Handler.__new__(srv.Handler)
handler.wfile = io.BytesIO()
sent = {}
handler.send_response = lambda code: sent.update(code=code)
handler.send_header = lambda k, v: sent.setdefault("headers", {}) \
    .update({k: v})
handler.end_headers = lambda: None
orig_static_root = srv._STATIC_ROOT
srv._STATIC_ROOT = Path("/tmp/doucang-no-dist-test")
try:
    handler.serve_static("/")
finally:
    srv._STATIC_ROOT = orig_static_root
body = handler.wfile.getvalue().decode("utf-8", "ignore")
check("serve_static dist 缺失回 HTML 503 非 JSON",
      sent.get("code") == 503
      and "text/html" in sent.get("headers", {}).get("Content-Type", "")
      and "DouCang.exe" in body)

# ============================================================ 6. 抓包下线
check("后端不再实例化 capture_manager",
      not hasattr(srv, "capture_manager"))
handler2 = srv.Handler.__new__(srv.Handler)
sent2 = {}
handler2.send_json = lambda obj, code=200: sent2.update(obj, _code=code)
handler2._capture_gone()
check("capture 路由 410 人话下线提示",
      sent2.get("_code") == 410
      and sent2.get("error_kind") == "capture_removed"
      and "已下线" in sent2.get("message", ""))
src_text = (SRC / "server.py").read_text(encoding="utf-8")
check("server.py 无 capture 功能路由残留",
      "/api/app/capture/start" not in src_text
      and "/api/app/capture/oneclick" not in src_text
      and "CaptureManager" not in src_text)

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
