"""抖藏 v1.3.3 用户主页 HTTP 444 修复测试。

运行：python3 tests_v133_profile.py
背景：主页顶部资料正常、弹「加载失败 接口 HTTP 444」——定位为作品
列表子接口 aweme/post（资料 profile/other 宽容、概览吞作品错误、
喜欢/收藏只在 tab 内提示，只有作品列表走整页 toast）。
断言：作品/资料/喜欢/收藏参数形状与 Referer/XHR 头（对照成熟项目
cv-cat/DouYin_Spider 协议事实自写）、444 错误透传具体子接口名、
概览与前端单子接口失败降级、自检新增「主页作品列表」项。
打印计数，失败退出码非 0。登录态真实返回待 Gao 本机主页验证。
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


def make_aweme(aid):
    return {"aweme_id": aid, "desc": "测试作品", "create_time": 1700000000,
            "author": {"sec_uid": "SEC_SELF", "nickname": "作者甲",
                       "avatar_thumb": {"url_list": ["https://example.com/a.jpg"]}},
            "video": {"duration": 15000, "width": 720, "height": 1280,
                      "cover": {"url_list": ["https://example.com/c.jpg"]},
                      "play_addr": {"url_list": [
                          "https://www.douyin.com/aweme/v1/play/?video_id=x"]}},
            "statistics": {"digg_count": 10}, "music": {}}


# ============================================================ 参数形状
p = srv._user_works_params("SEC_SELF", "0", 18, own_sec_uid="SEC_SELF")
check("作品参数第一页形状（sec/max_cursor/locate/直播回放/时间列表）",
      p["sec_user_id"] == "SEC_SELF" and p["max_cursor"] == "0"
      and p["locate_query"] == "false"
      and p["show_live_replay_strategy"] == "1"
      and p["need_time_list"] == "1" and p["time_list_query"] == "0")
check("作品参数 whale_cut_token 空值字段+cut_version+策略类型",
      p["whale_cut_token"] == "" and p["cut_version"] == "1"
      and p["publish_video_strategy_type"] == "2")
check("作品参数 count 为字符串 18、from_user_page 自己主页=0",
      p["count"] == "18" and p["from_user_page"] == "0")
check("作品参数不编造 locate_item_id、值全为字符串",
      "locate_item_id" not in p
      and all(isinstance(v, str) for v in p.values()))

p2 = srv._user_works_params("SEC_OTHER", "1699999999000", 18,
                            own_sec_uid="SEC_SELF")
check("作品参数翻页 need_time_list=0、游标透传、他人主页 from_user_page=1",
      p2["need_time_list"] == "0"
      and p2["max_cursor"] == "1699999999000"
      and p2["from_user_page"] == "1")
check("作品参数 count 钳制（50->20）",
      srv._user_works_params("S", "0", 50)["count"] == "20")
check("主页 Referer 形状（作品/喜欢 tab）",
      srv._profile_referer("SEC_SELF") == "https://www.douyin.com/user/SEC_SELF"
      and srv._profile_referer("SEC_SELF", "like")
      == "https://www.douyin.com/user/SEC_SELF?showTab=like")
check("主页 XHR 头含 sec-ch-ua/sec-fetch-*/Accept",
      "sec-ch-ua" in srv._PROFILE_XHR_HEADERS
      and srv._PROFILE_XHR_HEADERS["sec-fetch-site"] == "same-origin"
      and srv._PROFILE_XHR_HEADERS["sec-fetch-mode"] == "cors"
      and "application/json" in srv._PROFILE_XHR_HEADERS["Accept"])

# ============================================================ 作品接口调用与 444 透传
calls = []
orig_api_get, orig_api_request = srv.api_get, srv.api_request
orig_get_config, orig_current_sec = srv.get_config, srv.current_sec_uid
srv.get_config = lambda: {}
srv.current_sec_uid = lambda cfg=None: "SEC_SELF"


def fake_api_get_ok(path, params, cookie, **kw):
    calls.append((path, params, kw))
    if path == "/aweme/v1/web/aweme/post/":
        return {"status_code": 0, "aweme_list": [make_aweme("111")],
                "max_cursor": 123, "has_more": 1}
    if path == "/aweme/v1/web/user/profile/other/":
        return {"status_code": 0, "user": {
            "sec_uid": "SEC_SELF", "nickname": "作者甲", "uid": "42",
            "avatar_thumb": {"url_list": ["https://example.com/a.jpg"]}}}
    if path == "/aweme/v1/web/aweme/favorite/":
        return {"status_code": 0, "aweme_list": [make_aweme("222")],
                "max_cursor": 0, "has_more": 0}
    raise AssertionError(path)


srv.api_get = fake_api_get_ok
srv._resp_cache.clear(); getattr(srv,'_user_videos_stale',{}).clear()
r = srv.fetch_user_videos("SEC_SELF", "sessionid=x", "0", 18)
path, params, kw = calls[-1]
check("作品接口走 aweme/post 且返回作品/游标/has_more",
      path == "/aweme/v1/web/aweme/post/" and len(r["items"]) == 1
      and r["cursor"] == "123" and r["has_more"] is True)
check("作品接口 Referer=主页、带 XHR 头、from_user_page=0",
      kw.get("referer") == "https://www.douyin.com/user/SEC_SELF"
      and kw.get("extra_headers", {}).get("sec-fetch-site") == "same-origin"
      and params["from_user_page"] == "0")

srv._resp_cache.clear(); getattr(srv,'_user_videos_stale',{}).clear()
srv.fetch_user_detail("SEC_SELF", "sessionid=x")
path, params, kw = calls[-1]
check("资料接口参数补齐（source/personal_center_strategy/land_to）+主页 Referer",
      path == "/aweme/v1/web/user/profile/other/"
      and params["source"] == "channel_pc_web"
      and params["personal_center_strategy"] == "1"
      and params["profile_other_record_enable"] == "1"
      and params["land_to"] == "1"
      and kw.get("referer") == "https://www.douyin.com/user/SEC_SELF")

srv._resp_cache.clear(); getattr(srv,'_user_videos_stale',{}).clear()
srv.fetch_list("liked", "sessionid=x", "SEC_SELF", "0", 18)
path, params, kw = calls[-1]
check("喜欢 tab 参数+Referer showTab=like",
      path == "/aweme/v1/web/aweme/favorite/"
      and params["min_cursor"] == "0" and params["count"] == "18"
      and kw.get("referer")
      == "https://www.douyin.com/user/SEC_SELF?showTab=like")


def fake_api_request_ok(path, params, cookie, **kw):
    calls.append((path, params, kw))
    return {"status_code": 0, "aweme_list": [make_aweme("333")],
            "cursor": 0, "has_more": 0}


srv.api_request = fake_api_request_ok
srv._resp_cache.clear(); getattr(srv,'_user_videos_stale',{}).clear()
srv.fetch_list("collected", "sessionid=x", "SEC_SELF", "0", 18)
path, params, kw = calls[-1]
check("收藏 tab POST listcollection+Referer favorite_collection+XHR 头",
      path == "/aweme/v1/web/aweme/listcollection/"
      and kw.get("method") == "POST"
      and "favorite_collection" in kw.get("referer", "")
      and kw.get("extra_headers", {}).get("sec-fetch-mode") == "cors")


def raise_444(path, params, cookie, **kw):
    raise ValueError("接口 HTTP 444")


srv.api_get = raise_444
srv.api_request = raise_444
for name, fn, want in (
        ("作品列表", lambda: srv.fetch_user_videos("SEC_SELF", "c", "0", 18),
         ("主页作品列表", "/aweme/v1/web/aweme/post/", "444")),
        ("主页资料", lambda: srv.fetch_user_detail("SEC_SELF", "c"),
         ("用户主页资料", "/aweme/v1/web/user/profile/other/", "444")),
        ("喜欢列表", lambda: srv.fetch_list("liked", "c", "SEC_SELF", "0", 18),
         ("主页喜欢列表", "/aweme/v1/web/aweme/favorite/", "444")),
        ("收藏列表",
         lambda: srv.fetch_list("collected", "c", "SEC_SELF", "0", 18),
         ("主页收藏列表", "/aweme/v1/web/aweme/listcollection/", "444"))):
    srv._resp_cache.clear(); getattr(srv,'_user_videos_stale',{}).clear()
    try:
        fn()
        check(f"{name} 444 错误透传具体子接口名", False, "未抛错")
    except ValueError as e:
        check(f"{name} 444 错误透传具体子接口名",
              all(w in str(e) for w in want), str(e))

srv.api_get, srv.api_request = orig_api_get, orig_api_request
srv.get_config, srv.current_sec_uid = orig_get_config, orig_current_sec
srv._resp_cache.clear(); getattr(srv,'_user_videos_stale',{}).clear()

# ============================================================ 概览降级
def make_overview_srv(works_exc=None, self_exc=None):
    def api_get(path, params, cookie, **kw):
        if self_exc:
            raise self_exc
        return {"status_code": 0, "user": {
            "sec_uid": "SEC_SELF", "nickname": "作者甲",
            "avatar_thumb": {"url_list": ["https://example.com/a.jpg"]},
            "total_favorited": 9, "following_count": 3,
            "follower_count": 4, "aweme_count": 5, "favoriting_count": 6}}

    def fetch_user_videos(sec, cookie, cursor, count):
        if works_exc:
            raise works_exc
        return {"items": [], "cursor": "0", "has_more": False}

    return SimpleNamespace(
        get_config=lambda: {},
        current_cookie=lambda cfg=None: "sessionid=x",
        parse_cookie=lambda c: {"sessionid": "x"},
        api_get=api_get, fetch_user_videos=fetch_user_videos,
        _check_status=lambda data, what: data,
        _first_url=lambda v: (v or {}).get("url_list", [""])[0])


fv.srv = make_overview_srv(works_exc=ValueError(
    "主页作品列表加载失败（/aweme/v1/web/aweme/post/）：接口 HTTP 444"))
ov = fv.profile_overview()
check("概览作品 444 不拖垮统计、works_error 透传子接口名",
      ov["success"] is True and ov["stats"]["aweme_count"] == 5
      and "aweme/post" in ov["works_error"] and "444" in ov["works_error"]
      and ov["top_works"] == [])

fv.srv = make_overview_srv(self_exc=ValueError("接口 HTTP 444"))
try:
    fv.profile_overview()
    check("概览 profile/self 444 透传子接口名", False, "未抛错")
except ValueError as e:
    check("概览 profile/self 444 透传子接口名",
          "主页数据概览" in str(e)
          and "/aweme/v1/web/user/profile/self/" in str(e)
          and "444" in str(e), str(e))

# ============================================================ 自检新增项
def make_selfcheck_srv(fetch_user_videos):
    return SimpleNamespace(
        get_config=lambda: {},
        current_cookie=lambda cfg=None: "sessionid=x",
        current_sec_uid=lambda cfg=None: "SEC_SELF",
        parse_cookie=lambda c: {"sessionid": "x"},
        anonymous_cookie=lambda: "anon",
        fetch_user_detail=lambda s, c: {"nickname": "x"},
        fetch_user_videos=fetch_user_videos,
        _f120=None, _dm=None, _f120_error="", _dm_error="")


sc.srv = make_selfcheck_srv(lambda *a, **k: {"items": [1, 2]})
checks = {k: (name, fn) for k, name, fn in sc._build_checks()}
check("自检含「主页作品列表」项且紧跟用户主页",
      "profile_works" in checks
      and checks["profile_works"][0] == "主页作品列表"
      and list(checks).index("profile_works")
      == list(checks).index("profile") + 1)
check("自检主页作品列表通过时报条数",
      "2 条主页作品" in checks["profile_works"][1]())

sc.srv = make_selfcheck_srv(lambda *a, **k: (_ for _ in ()).throw(
    ValueError("主页作品列表加载失败（/aweme/v1/web/aweme/post/）：接口 HTTP 444")))
fn = {k: fn for k, _n, fn in sc._build_checks()}["profile_works"]
try:
    fn()
    check("自检主页作品 444 判失败", False, "未抛错")
except ValueError as e:
    check("自检主页作品 444 判失败且建议提及 444",
          "444" in str(e) and "444" in sc.advice_for(str(e)))

# ============================================================ 前端降级（构造断言）
store = (SRC / "frontend/src/stores/search-store.ts").read_text(
    encoding="utf-8")
grid = (SRC / "frontend/src/components/search/video-grid.tsx").read_text(
    encoding="utf-8")
detail = (SRC / "frontend/src/components/search/user-detail.tsx").read_text(
    encoding="utf-8")
manage = (SRC / "frontend/src/components/v12/profile-manage.tsx").read_text(
    encoding="utf-8")
load_videos_seg = store.split("loadVideos: async", 1)[1].split(
    "loadMore: async", 1)[0]
check("前端作品失败写入 videosError 且不再整页 toast 弹错",
      "videosError: string | null" in store
      and load_videos_seg.count("videosError: message") >= 3
      and 'toast(message, "error"' not in load_videos_seg)
check("前端作品区域内提示+重试（空列表危险态/已有作品横幅）",
      "作品列表加载失败" in grid and "重试加载作品" in grid
      and "videosError" in grid)
check("前端资料失败区域内提示+重试加载资料",
      "重试加载资料" in detail and "不受影响" in detail)
check("前端概览排行降级（worksError 区域内提示、统计照常）",
      "worksError" in manage)

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
