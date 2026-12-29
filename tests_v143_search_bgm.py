#!/usr/bin/env python3
# v1.4.3 搜索 WebView 同源通道/票据诊断 + BGM 候选链
import os, sys, tempfile
os.chdir(os.path.dirname(os.path.abspath(__file__)))
import server, desktop, features_v120 as f120
fails=[]
def check(n,c,d=""):
    print(("PASS " if c else "FAIL ")+n+(f" | {d}" if d and not c else ""))
    if not c: fails.append(n)

check("version 与前端一致", server.APP_VERSION in open("frontend/src/lib/app-config.ts",encoding="utf-8").read())
# 注入不覆盖身份票据
js=desktop._cookie_inject_js("UIFID=old; s_v_web_id=old; msToken=old; foo=bar")
check("注入跳过身份票据", "UIFID" not in js and "foo=bar" in js, js)
# 票据诊断
tmp=tempfile.mkdtemp(); old=server.CONFIG_FILE
server.CONFIG_FILE=type(old)(tmp)/"config.json"
server.save_json(server.CONFIG_FILE,{"cookie":"sessionid=S; UIFID=old","sec_uid":"ME","current_sec_uid":"ME","accounts":[{"sec_uid":"ME","cookie":"sessionid=S; UIFID=old"}]})
server.merge_verify_cookies("sessionid=S; UIFID=new; s_v_web_id=fp; ttwid=t")
diag=server.verify_diag_text()
check("诊断含关键键与更新数", "UIFID" in diag and "s_v_web_id" in diag and "更新" in diag, diag)
check("诊断不含票据值", "new" not in diag and "fp" not in diag.split("关键键")[1].split("）")[0].replace("s_v_web_id",""), diag)
e=server.SearchVerifyRequired("被拦","kw","user")
check("verify 异常带票据诊断", "票据回写" in str(e), str(e))
server.merge_verify_cookies("")
check("空回写诊断明示", "空回写" in server.verify_diag_text())
server.CONFIG_FILE=old
# WebView 通道：后端 verify 后走同源 fetch 出结果
server.clear_search_verify_cooldown(); server._resp_cache.clear()
orig_api=server.api_get
server.api_get=lambda *a,**k: {"status_code":0,"user_list":[],"search_nil_info":{"search_nil_type":"verify_check"}}
seen={}
def fake_wv(path,params,keyword=""):
    seen.update(path=path,params=params)
    return {"status_code":0,"user_list":[{"user_info":{"sec_uid":"SEC1","nickname":"目标","unique_id":"46454135"}}]}
server.register_webview_search(fake_wv)
users=server.fetch_search_user("46454135","sessionid=S; UIFID=u; s_v_web_id=fp")
check("verify 后 WebView 通道出用户", users and users[0]["sec_uid"]=="SEC1", str(users))
check("WebView 参数含 aid/uifid/verifyFp", seen["params"].get("aid")=="6383" and seen["params"].get("uifid")=="u" and seen["params"].get("verifyFp")=="fp", str(seen["params"]))
server.register_webview_search(None); server.api_get=orig_api; server.clear_search_verify_cooldown()
# features 视频搜索 WebView 兜底
check("features 有 webview fallback", hasattr(f120,"_webview_fallback"))
# BGM 候选链
aweme={"aweme_id":"1","aweme_type":68,"media_type":2,"desc":"图文","author":{"nickname":"a","sec_uid":"s"},
 "images":[{"url_list":["https://x/1.jpg"]}],
 "music":{"title":"歌","play_url":{"url_list":["https://cdn-prime/a.mp3","https://cdn2/a.mp3"]}},
 "video":{"play_addr":{"url_list":["https://x/slideshow.mp4"]}}}
item=server.summarize(aweme)
check("BGM 候选全量", item["bgm_candidates"]==["https://cdn-prime/a.mp3","https://cdn2/a.mp3","https://x/slideshow.mp4"], str(item["bgm_candidates"]))
info=server.video_info(item)
check("video_info 下发候选链", info["bgm_candidates"]==item["bgm_candidates"])
check("前端 BGM 候选重试+错误明示", "bgmCandidateIndexRef" in open("frontend/src/components/player/use-player-bgm.ts").read()
      and "bgmError" in open("frontend/src/components/player/player-media-stage.tsx").read())
check("桌面注册 WebView 搜索", "register_webview_search" in open("desktop.py").read()
      and "search_via_webview" in open("desktop.py").read())

# 关注动态：好友排在 50 名之后也要进流 + scope=friends
import features_v120 as _f
_f._require_login=lambda *a,**k: "sessionid=S"
_f._self_sec_uid=lambda c: "ME"
followings=[{"sec_uid":f"U{i}","nickname":f"u{i}"} for i in range(80)]
followings.append({"sec_uid":"FRIEND","nickname":"好友"})
def fake_user_list(kind,query):
    items=followings if kind=="following" else [{"sec_uid":"FRIEND","nickname":"好友"}]
    return {"items":items,"has_more":False,"cursor_str":"0"}
_f._user_list=fake_user_list
import time as _t
def fake_videos(sec,cookie,cursor,count):
    now=int(_t.time())
    if sec=="FRIEND":
        return {"items":[{"aweme_id":"NEW1","create_time":now,"title":"好友新作","author":"好友","sec_uid":"FRIEND","candidates":[{"url":"https://x/v.mp4","urls":["https://x/v.mp4"],"width":720,"height":1280}],"best":{"url":"https://x/v.mp4","urls":["https://x/v.mp4"],"width":720,"height":1280},"images":[],"music":{},"statistics":{},"author_raw":{"nickname":"好友","sec_uid":"FRIEND"}}]}
    return {"items":[]}
_f.srv.fetch_user_videos=fake_videos
server._resp_cache.clear()
feed=_f.following_feed({"cursor":["0"],"scope":["all"],"refresh":["1"]})
check("50名后好友新动态进流且置顶", feed["videos"] and feed["videos"][0]["aweme_id"]=="NEW1" and feed["videos"][0]["is_friend"], str(feed.get("videos"))[:200])
check("关注动态 meta", feed.get("following_total")==81 and feed.get("friend_count")==1, str(feed))
feed2=_f.following_feed({"cursor":["0"],"scope":["friends"],"refresh":["1"]})
check("好友筛选只看好友", feed2["videos"] and all(v["is_friend"] for v in feed2["videos"]))

check("自检未读口径未屏蔽+屏蔽单列", "未屏蔽未读" in open("selfcheck_v132.py").read() and "屏蔽未读" in open("selfcheck_v132.py").read())
import dm_v130 as _dm
_core=_dm.pb_parse(_dm.pb_field_bytes(51,_dm.pb_field_varint(3,2)))
check("免打扰枚举值2不误判(v1.4.4回滚)", not _dm._is_muted(_core)[0])
_core2=_dm.pb_parse(_dm.pb_field_bytes(50,_dm.pb_field_bytes(1,b'{"mute_status":1}')))
check("mute_status枚举不误判(v1.4.4回滚)", not _dm._is_muted(_core2)[0])
print(f"\n{len(fails)} fails"); sys.exit(1 if fails else 0)
