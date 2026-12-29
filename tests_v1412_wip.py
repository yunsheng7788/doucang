# v1.4.12 一部分（未升版）：BGM 无声/串音/关窗不停、
# 主页作品加载不出、视频黑屏有声 的根因回归。
import os, sys, urllib.error, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server
ok = 0; tot = 0
def check(name, cond):
    global ok, tot; tot += 1; ok += bool(cond)
    print(("PASS " if cond else "FAIL ") + name)

check("版本1.4.12", server.APP_VERSION == "1.4.12")

# --- BGM 刷新：同源拿到候选后详情兜底抛错不拖垮整单 ---
orig_wv, orig_avail, orig_detail, orig_probe = (
    server.webview_search, server.webview_available,
    server.fetch_detail, server._probe_bgm_candidates_detailed)
server.webview_available = lambda: True
def fake_wv(path, params, keyword=""):
    if "music/detail" in path:
        return {"music_info": {"id": "9", "play_url":
                {"url_list": ["https://good.example/fresh.mp3"]}}}
    return {"aweme_detail": {"images": [{}], "music": {"id": "9",
            "play_url": {"url_list": ["https://dead.example/old.mp3"]}}}}
server.webview_search = fake_wv
def boom_detail(aid, cookie):
    raise ValueError("详情接口 HTTP 444")
server.fetch_detail = boom_detail
server._probe_bgm_candidates_detailed = lambda cands, cookie="": (
    [u for u in cands if "good" in u],
    [u for u in cands if "good" not in u],
    ["good.example:通(206 audio/mpeg)", "dead.example:不通(HTTPError 403)"])
try:
    r = server.refresh_bgm_candidates("123", "", "sessionid=x")
finally:
    server.webview_search, server.webview_available = orig_wv, orig_avail
    server.fetch_detail, server._probe_bgm_candidates_detailed = orig_detail, orig_probe
check("BGM刷新同源成功不被详情抛错拖垮", r["success"] and r["bgm_url"].endswith("fresh.mp3"))
check("BGM刷新只回探活通的", r["bgm_candidates"] == ["https://good.example/fresh.mp3"])

# 全探不通：success=False + 诊断，不回死地址
server.webview_available = lambda: False
server.fetch_detail = lambda aid, cookie: {
    "bgm_candidates": ["https://dead.example/a.mp3"], "bgm_url": "https://dead.example/a.mp3"}
server._probe_bgm_candidates_detailed = lambda cands, cookie="": (
    [], list(cands), ["dead.example:不通(HTTPError 403)"])
try:
    r = server.refresh_bgm_candidates("123", "", "")
finally:
    server.webview_available, server.fetch_detail = orig_avail, orig_detail
    server._probe_bgm_candidates_detailed = orig_probe
check("BGM全死 success=False 不回死地址",
      not r["success"] and r["bgm_candidates"] == [] and "403" in r["message"])

# 探活形状与代理一致：拒 Cookie/拒 Range 的地址靠裸无Range探通
class R:
    status = 200; headers = {"Content-Type": "audio/mpeg"}
    def read(self, n=-1): return b"ID"
    def __enter__(self): return self
    def __exit__(self, *a): pass
orig_urlopen = urllib.request.urlopen
def picky(req, timeout=8):
    hdrs = {k.lower(): v for k, v in req.headers.items()}
    if "cookie" in hdrs or "range" in hdrs:
        raise urllib.error.HTTPError(req.full_url, 403, "x", None, None)
    return R()
urllib.request.urlopen = picky
try:
    good, bad, diag = server._probe_bgm_candidates_detailed(
        ["https://cdn.example/a.mp3"], cookie="sessionid=x")
finally:
    urllib.request.urlopen = orig_urlopen
check("探活裸无Range形状能通", good == ["https://cdn.example/a.mp3"] and not bad)

# --- 主页作品：同源空列表回退后端，不缓存空成功 ---
server._resp_cache.clear(); server._user_videos_stale.clear()
server.webview_available = lambda: True
server.webview_search = lambda path, params, keyword="": {
    "status_code": 0, "aweme_list": [], "has_more": 0, "max_cursor": 0}
orig_api_get = server.api_get
aweme = {"aweme_id": "7000000000000000001", "desc": "x", "aweme_type": 0,
         "author": {"nickname": "a", "sec_uid": "SEC_A"},
         "video": {"bit_rate": [{"gear_name": "adapt_720", "is_h265": 0,
                   "play_addr": {"url_list": ["https://v.example/a.mp4"],
                                 "width": 720, "height": 1280}}],
                   "cover": {"url_list": ["https://i.example/c.jpg"]}},
         "statistics": {}}
server.api_get = lambda path, params, cookie, **kw: {
    "status_code": 0, "aweme_list": [aweme], "has_more": 0, "max_cursor": 0}
try:
    r = server.fetch_user_videos("SEC_A", "sessionid=x", "0", 18,
                                 prefer_webview=True)
finally:
    server.webview_available, server.webview_search = orig_avail, orig_wv
    server.api_get = orig_api_get
check("主页同源空列表回退后端拿到作品", len(r["items"]) == 1)

# --- 黑屏有声：gear_name bytevc 判定 H265，播放选 H264 ---
cands = server.candidates_from_aweme({"video": {"bit_rate": [
    {"gear_name": "bytevc1_1080p", "play_addr": {
        "url_list": ["https://v.example/h265.mp4"], "width": 1080, "height": 1920}},
    {"gear_name": "adapt_720", "is_h265": 0, "play_addr": {
        "url_list": ["https://v.example/h264.mp4"], "width": 720, "height": 1280}},
]}})
check("bytevc档判H265", any(c["is_h265"] for c in cands))
check("在线播放选H264不选H265黑屏档",
      server.playback_candidate(cands)["url"].endswith("h264.mp4"))

# --- 前端根因修复（源码断言） ---
root = os.path.dirname(os.path.abspath(__file__))
def src(rel): return open(os.path.join(root, rel), encoding="utf-8").read()
fp = src("frontend/src/components/player/fullscreen-player.tsx")
check("audio ref 稳定回调非内联", "ref={setBgmElementRef}" in fp
      and "ref={(node)" not in fp)
check("BGM候选数组 memo", "bgmProxyCandidates = useMemo" in fp)
check("滚轮切作品同步停旧BGM", "releaseMediaElement(bgmRef.current);\n    setCurrentIndex" in fp)
check("黑屏检测 videoWidth", "checkBlackScreen" in fp and "node.videoWidth" in fp)
check("黑屏降级 H264 优先", 'o.codec === "H.264"' in fp)
bgm = src("frontend/src/components/player/use-player-bgm.ts")
check("BGM代次守卫防串音/关窗重启", "bgmGenerationRef" in bgm
      and "generation !== bgmGenerationRef.current" in bgm)
check("BGM src被剥离时重设", 'audio.getAttribute("src")' in bgm)
check("BGM失败去重不跳候选", "lastFailedSourceRef" in bgm)
pref = src("frontend/src/lib/preferences.ts")
check("默认清晰度避开H265", 'option.codec !== "H.265"' in pref)

print(f"{ok}/{tot}"); sys.exit(0 if ok == tot else 1)
