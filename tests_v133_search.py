"""抖藏 v1.3.3 搜索修复测试。

运行：python3 tests_v133_search.py
构造 DouYin_Spider 形态的搜索响应（用户/视频多种嵌套结构）验证解析；
断言搜索参数形状（端点/频道/list_type/count/身份参数等对照成熟项目
协议事实）；验证自检搜索返回 0 条判可疑失败。打印计数，失败退出码非 0。

注意：云端匿名搜索会被要求登录（status_code=2483），本测试只验证到
登录层与响应形状；登录态下真实返回条数待 Gao 本机自检验证。
"""
import sys
from pathlib import Path
from types import SimpleNamespace

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))
import server as srv
import features_v120 as fv
import selfcheck_v132 as sc

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name +
          (f" | {detail}" if detail else ""))


COOKIE = ("sessionid=fake-session; UIFID_TEMP=fake-uifid; "
          "s_v_web_id=fake-fp; msToken=fake-ms")


def make_user(sec, nick, unique=""):
    return {"sec_uid": sec, "nickname": nick, "unique_id": unique,
            "short_id": "12345", "follower_count": 100,
            "avatar_thumb": {"url_list": ["https://example.com/a.jpg"]},
            "avatar_medium": {"url_list": ["https://example.com/b.jpg"]}}


def make_aweme(aid, desc="测试视频"):
    return {"aweme_id": aid, "desc": desc, "create_time": 1700000000,
            "author": {"sec_uid": "SEC_AUTHOR", "nickname": "作者甲",
                       "avatar_thumb": {"url_list": ["https://example.com/a.jpg"]}},
            "video": {"duration": 15000, "width": 720, "height": 1280,
                      "cover": {"url_list": ["https://example.com/c.jpg"]},
                      "play_addr": {"url_list": [
                          "https://www.douyin.com/aweme/v1/play/?video_id=x"]}},
            "statistics": {"digg_count": 10}, "music": {}}


# ============================================================ 用户解析形状
u1, u2 = make_user("SEC1", "抖音小助手", "douyin"), make_user("SEC2", "路人乙")

users = srv._extract_search_users(
    {"status_code": 0, "has_more": 1,
     "user_list": [{"user_info": u1}, {"user_info": u2}]})
check("用户解析 discover 顶层 user_list/user_info",
      [u["sec_uid"] for u in users] == ["SEC1", "SEC2"])

users = srv._extract_search_users(
    {"status_code": 0, "data": [
        {"type": 4, "user_list": [{"user_info": u1}]},
        {"type": 1, "aweme_info": make_aweme("111")}]})
check("用户解析 general data 卡片 user_list（混排作品卡跳过）",
      [u["sec_uid"] for u in users] == ["SEC1"])

users = srv._extract_search_users(
    {"status_code": 0, "data": [{"user_info": u2}]})
check("用户解析 general data 卡片直挂 user_info",
      [u["sec_uid"] for u in users] == ["SEC2"])

users = srv._extract_search_users(
    {"status_code": 0, "data": {"user_list": [{"user": u1}]}})
check("用户解析 data dict/user 变体", [u["sec_uid"] for u in users] == ["SEC1"])

users = srv._extract_search_users(
    {"status_code": 0, "search_user_list": [u1, u1, {"nickname": "无sec"}]})
check("用户解析 search_user_list+去重+无 sec_uid 跳过",
      [u["sec_uid"] for u in users] == ["SEC1"])

check("用户解析空响应返回 []",
      srv._extract_search_users({"status_code": 0, "user_list": []}) == [])

detail = srv._search_nil_detail(
    {"status_code": 0, "user_list": [], "has_more": 0,
     "search_nil_info": {"search_nil_type": "antispam_check"}})
check("空结果详情含 search_nil_type/user_list 条数",
      "search_nil_type=antispam_check" in detail and "user_list=0" in detail,
      detail)
check("antispam 判定", srv._search_is_antispam(detail))

# ============================================================ fetch_search_user
calls = []


def install_server_api(handler):
    calls.clear()
    srv._resp_cache.clear()
    srv.api_get = handler


def api_user_ok(path, params, cookie, **kw):
    calls.append((path, dict(params), kw))
    return {"status_code": 0, "has_more": 1,
            "user_list": [{"user_info": u2}, {"user_info": u1}]}


install_server_api(api_user_ok)
users = srv.fetch_search_user("抖音", COOKIE)
path, params, kw = calls[-1]
check("搜索用户主接口走 discover/search", path == "/aweme/v1/web/discover/search/")
check("搜索用户精确命中排最前", users[0]["sec_uid"] == "SEC1")
check("搜索用户参数频道/来源",
      params["search_channel"] == "aweme_user_web"
      and params["search_source"] == "normal_search"
      and params["query_correct_type"] == "1"
      and params["is_filter_search"] == "0")
check("搜索用户参数 list_type=single/count=25/offset=0",
      params["list_type"] == "single" and params["count"] == "25"
      and params["offset"] == "0" and params["need_filter_settings"] == "1")
check("搜索用户参数 from_group_id/disable_rs/pc_search_top_1_params",
      params["from_group_id"] == "" and params["disable_rs"] == "0"
      and params["pc_search_top_1_params"] == '{"enable_ai_search_top_1":1}')
check("搜索用户版本 170400/17.4.0",
      params["version_code"] == "170400" and params["version_name"] == "17.4.0")
check("搜索用户身份参数 uifid/verifyFp/fp",
      params.get("uifid") == "fake-uifid"
      and params.get("verifyFp") == "fake-fp" and params.get("fp") == "fake-fp")
check("搜索用户 uifid 请求头+referer type=user",
      (kw.get("extra_headers") or {}).get("uifid") == "fake-uifid"
      and kw.get("referer", "").endswith("?type=user"))


def api_user_empty_then_general(path, params, cookie, **kw):
    calls.append((path, dict(params), kw))
    if "discover" in path:
        return {"status_code": 0, "user_list": [], "has_more": 0,
                "search_nil_info": {"search_nil_type": ""}}
    return {"status_code": 0, "has_more": 0,
            "data": [{"user_list": [{"user_info": u1}]}]}


install_server_api(api_user_empty_then_general)
users = srv.fetch_search_user("抖音", COOKIE)
check("主接口空时综合频道兜底拿到用户卡片",
      [u["sec_uid"] for u in users] == ["SEC1"] and len(calls) == 2)
gpath, gparams, _ = calls[-1]
check("综合兜底参数 aweme_general/filter_selected/190600",
      gpath == "/aweme/v1/web/general/search/single/"
      and gparams["search_channel"] == "aweme_general"
      and gparams["search_source"] == "tab_search"
      and '"sort_type":"0"' in gparams["filter_selected"]
      and gparams["version_code"] == "190600"
      and gparams["list_type"] == "single" and gparams["count"] == "15")


def api_user_antispam(path, params, cookie, **kw):
    calls.append((path, dict(params), kw))
    return {"status_code": 0, "user_list": [], "data": [], "has_more": 0,
            "search_nil_info": {"search_nil_type": "antispam_check"}}


install_server_api(api_user_antispam)
try:
    srv.fetch_search_user("抖音", COOKIE)
    check("双接口 antispam 空结果抛错", False, "未抛错")
except ValueError as e:
    # v1.3.4：antispam/verify_check 不再打兜底接口，结构化 need_verify
    check("antispam 空结果 need_verify+search_nil_type+不打兜底",
          getattr(e, "need_verify", False)
          and "antispam_check" in str(e) and len(calls) == 1,
          str(e)[:120])
    srv.clear_search_verify_cooldown()
    srv._search_last_at = 0.0


def api_user_legit_empty(path, params, cookie, **kw):
    calls.append((path, dict(params), kw))
    if "discover" in path:
        return {"status_code": 0, "user_list": [], "has_more": 0}
    return {"status_code": 0, "data": [], "has_more": 0}


srv.clear_search_verify_cooldown()
srv._search_last_at = 0.0
install_server_api(api_user_legit_empty)
try:
    srv.fetch_search_user("不存在的词xyz", COOKIE)
    check("双接口真空抛错", False, "未抛错")
except ValueError as e:
    check("双接口真空报未搜到+status_code/条数详情",
          "未搜到相关用户" in str(e) and "status_code=0" in str(e)
          and "user_list=0" in str(e)
          and "主搜索接口未返回用户" not in str(e), str(e)[:140])


def api_login_required(path, params, cookie, **kw):
    calls.append((path, dict(params), kw))
    return {"status_code": 2483, "status_msg": "请先登录，再继续搜索吧"}


srv.clear_search_verify_cooldown()
srv._search_last_at = 0.0
install_server_api(api_login_required)
try:
    srv.fetch_search_user("抖音", "ttwid=anon")
    check("2483 抛登录错", False, "未抛错")
except ValueError as e:
    check("2483 透传需要登录且不浪费兜底请求",
          "需要登录" in str(e) and "2483" in str(e) and len(calls) == 1,
          str(e)[:100])
check("匿名无身份参数不编造 uifid/verifyFp",
      "uifid" not in calls[-1][1] and "verifyFp" not in calls[-1][1])

# ============================================================ 视频解析形状
a1, a2 = make_aweme("1001"), make_aweme("1002")
fv.srv = SimpleNamespace(
    parse_cookie=srv.parse_cookie, summarize=srv.summarize,
    video_info=srv.video_info, _first_url=srv._first_url,
    _search_nil_detail=srv._search_nil_detail,
    filter_valid_awemes=srv.filter_valid_awemes,
    search_gate=srv.search_gate, mark_search_verify=srv.mark_search_verify,
    SearchVerifyRequired=srv.SearchVerifyRequired,
    get_config=lambda: {}, current_cookie=lambda cfg=None: COOKIE,
    anonymous_cookie=lambda: "ttwid=anon", api_get=None)

awemes = fv._extract_search_awemes(
    {"status_code": 0, "has_more": 1, "data": [
        {"type": 1, "aweme_info": a1}, {"type": 4, "user_list": []},
        {"type": 1, "aweme_info": a2}]})
check("视频解析 search/item data/aweme_info 混排跳过",
      [a["aweme_id"] for a in awemes] == ["1001", "1002"])

awemes = fv._extract_search_awemes({"status_code": 0, "aweme_list": [a1, a1]})
check("视频解析 aweme_list 直挂+去重",
      [a["aweme_id"] for a in awemes] == ["1001"])

awemes = fv._extract_search_awemes(
    {"status_code": 0, "data": {"aweme_list": [{"aweme_info": a2}]}})
check("视频解析 data dict/aweme_list",
      [a["aweme_id"] for a in awemes] == ["1002"])

awemes = fv._extract_search_awemes({"status_code": 0, "data": [a1]})
check("视频解析 data 直挂 aweme", [a["aweme_id"] for a in awemes] == ["1001"])

awemes = fv._extract_search_awemes(
    {"status_code": 0, "data": {"result": {"items": [{"aweme_info": a1}]}}})
check("视频解析未知嵌套全树兜底",
      [a["aweme_id"] for a in awemes] == ["1001"])

check("视频解析无 video 字段跳过",
      fv._extract_search_awemes(
          {"data": [{"aweme_id": "9"}]}) == [])

# ============================================================ search_videos
vcalls = []


def install_fv_api(handler):
    vcalls.clear()
    fv.srv.api_get = handler


def api_video_ok(path, params, cookie, **kw):
    vcalls.append((path, dict(params), kw))
    return {"status_code": 0, "has_more": 1, "guide_search_words": [],
            "data": [{"aweme_info": a1}, {"aweme_info": a2}]}


install_fv_api(api_video_ok)
out = fv.search_videos({"keyword": ["抖音"]})
path, params, kw = vcalls[-1]
check("搜索视频主接口走 search/item", path == "/aweme/v1/web/search/item/")
check("搜索视频返回条数/has_more/游标推进 count",
      out["count"] == 2 and out["has_more"] is True
      and out["cursor_str"] == "16")
check("搜索视频参数频道/来源/筛选",
      params["search_channel"] == "aweme_video_web"
      and params["search_source"] == "normal_search"
      and params["is_filter_search"] == "1"
      and params["enable_history"] == "1"
      and params["sort_type"] == "0" and params["publish_time"] == "0"
      and params["filter_duration"] == "" and params["search_range"] == "0")
check("搜索视频参数 list_type=single/count=16/need_filter=1",
      params["list_type"] == "single" and params["count"] == "16"
      and params["need_filter_settings"] == "1"
      and params["from_group_id"] == ""
      and params["pc_search_top_1_params"] == ""
      and "search_id" not in params)
check("搜索视频版本 170400+身份参数+uifid 头",
      params["version_code"] == "170400"
      and params.get("uifid") == "fake-uifid"
      and params.get("verifyFp") == "fake-fp"
      and (kw.get("extra_headers") or {}).get("uifid") == "fake-uifid"
      and "type=video" in kw.get("referer", "")
      and "aid=" in kw.get("referer", ""))

install_fv_api(api_video_ok)
out = fv.search_videos({"keyword": ["抖音"], "cursor": ["16"]})
check("搜索视频翻页 offset/need_filter=0",
      vcalls[-1][1]["offset"] == "16"
      and vcalls[-1][1]["need_filter_settings"] == "0"
      and out["cursor_str"] == "32")


def api_video_empty_then_general(path, params, cookie, **kw):
    vcalls.append((path, dict(params), kw))
    if "search/item" in path:
        return {"status_code": 0, "data": [], "has_more": 0,
                "search_nil_info": {"search_nil_type": "no_result"}}
    return {"status_code": 0, "has_more": 0,
            "data": [{"aweme_info": a1}]}


install_fv_api(api_video_empty_then_general)
out = fv.search_videos({"keyword": ["抖音"]})
check("视频频道空时综合频道兜底拿到作品",
      out["count"] == 1 and len(vcalls) == 2
      and vcalls[-1][0] == "/aweme/v1/web/general/search/single/"
      and vcalls[-1][1]["search_channel"] == "aweme_general"
      and vcalls[-1][1]["version_code"] == "190600")


def api_video_all_empty(path, params, cookie, **kw):
    vcalls.append((path, dict(params), kw))
    return {"status_code": 0, "data": [], "has_more": 0,
            "search_nil_info": {"search_nil_type": "antispam_check"}}


install_fv_api(api_video_all_empty)
try:
    fv.search_videos({"keyword": ["抖音"]})
    check("视频双接口空首屏抛错", False, "未抛错")
except ValueError as e:
    # v1.3.4：antispam 立即 need_verify，不换频道重试
    check("视频 antispam 空首屏 need_verify 不假装成功",
          getattr(e, "need_verify", False)
          and "antispam_check" in str(e) and len(vcalls) == 1,
          str(e)[:120])
    srv.clear_search_verify_cooldown()
    srv._search_last_at = 0.0

out = fv.search_videos({"keyword": ["抖音"], "cursor": ["32"]})
check("视频翻页末尾空返回成功空列表",
      out["success"] and out["count"] == 0 and out["has_more"] is False)


def api_video_login(path, params, cookie, **kw):
    vcalls.append((path, dict(params), kw))
    return {"status_code": 2483, "status_msg": "请先登录，再继续搜索吧"}


install_fv_api(api_video_login)
try:
    fv.search_videos({"keyword": ["抖音"]})
    check("视频 2483 抛登录错", False, "未抛错")
except ValueError as e:
    check("视频 2483 透传需要登录且不浪费兜底",
          "需要登录" in str(e) and len(vcalls) == 1, str(e)[:100])

# 参数形状直查（话题等其它频道只修正通用字段）
tpath, tparams, _th, _tc = fv._search_params("猫", "aweme_topic_web", 0, COOKIE)
check("其它频道参数 list_type=single+身份参数",
      tpath == "/aweme/v1/web/general/search/single/"
      and tparams["list_type"] == "single"
      and tparams.get("verifyFp") == "fake-fp")

# ============================================================ 自检 0 条判失败
check("自检搜索关键词为抖音", sc._SEARCH_KEYWORD == "抖音")


def make_selfcheck_srv(search_users, search_items):
    f120 = SimpleNamespace(
        search_videos=lambda q: {"items": search_items},
        collections_list=lambda: {"items": [1]},
        _user_list=lambda kind, q: {"items": [1]},
        following_feed=lambda q: {"items": [1]},
        notices_list=lambda q: {"items": [1]},
        _load_subs=lambda: {"items": []})
    dm = SimpleNamespace(conversations=lambda: {"items": [1]})
    return SimpleNamespace(
        APP_VERSION="1.3.2", get_config=lambda: {},
        current_cookie=lambda cfg=None: COOKIE,
        current_sec_uid=lambda cfg=None: "SEC_SELF",
        parse_cookie=lambda c: {"sessionid": "x"},
        anonymous_cookie=lambda: "anon",
        fetch_self=lambda c: {"sec_uid": "SEC_SELF"},
        fetch_list=lambda *a, **k: {"items": [1]},
        fetch_search_user=lambda kw, c: search_users,
        fetch_user_detail=lambda s, c: {"nickname": "x"},
        fetch_user_videos=lambda *a, **k: {"items": [1]},
        fetch_detail=lambda aid, c: {"aweme_id": aid},
        fetch_comments=lambda *a, **k: {"comments": [1]},
        _f120=f120, _dm=dm, _f120_error="", _dm_error="")


sc.init(vars(make_selfcheck_srv([], [])))
by_key = {r["key"]: r for r in sc.run_checks()}
check("自检搜索用户 0 条判失败",
      not by_key["search_user"]["ok"]
      and "返回 0" in by_key["search_user"]["error"])
check("自检搜索视频 0 条判失败（不再误判通过）",
      not by_key["search_video"]["ok"]
      and "返回 0" in by_key["search_video"]["error"])
check("自检搜索 0 条建议指向参数/解析",
      "参数" in by_key["search_video"]["advice"]
      or "解析" in by_key["search_video"]["advice"])

sc.init(vars(make_selfcheck_srv([{"sec_uid": "S"}], [{"aweme_id": "1"}])))
by_key = {r["key"]: r for r in sc.run_checks()}
check("自检搜索有结果判通过",
      by_key["search_user"]["ok"] and by_key["search_video"]["ok"])

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
