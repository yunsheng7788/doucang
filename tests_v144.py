#!/usr/bin/env python3
# v1.4.4 搜索同源登录注入+诊断 / 关注动态提速 / 免打扰回滚
import os, sys, time, json
os.chdir(os.path.dirname(os.path.abspath(__file__)))
import server, desktop, features_v120 as f120, dm_v130 as dm
fails=[]
def check(n,c,d=""):
    print(("PASS " if c else "FAIL ")+n+(f" | {d}" if d and not c else ""))
    if not c: fails.append(n)
check("version 与前端一致", server.APP_VERSION in open("frontend/src/lib/app-config.ts",encoding="utf-8").read())
# 注入含 sessionid
js=desktop._cookie_inject_js("sessionid=S; UIFID=u; foo=bar", include_session=True)
check("同源注入含sessionid不含UIFID", "sessionid=S" in js and "UIFID" not in js, js)
check("持久profile", "private_mode=False" in open("desktop.py").read())
# 同源 2483 不再当空结果，诊断可见
server.register_webview_search(lambda *a: {"status_code":2483,"status_msg":"请先登录","__dc_diag":"注入=有"})
check("同源2483返回None", server.webview_search("/x",{},"kw") is None)
check("同源诊断含2483", "2483" in server.webview_diag_text(), server.webview_diag_text())
server.register_webview_search(lambda *a: {"__dc_diag":"搜索窗口页面加载超时"})
check("同源超时诊断", server.webview_search("/x",{},"kw") is None and "超时" in server.webview_diag_text())
server.register_webview_search(None)
check("未注册诊断", server.webview_search("/x",{},"kw") is None and "未注册" in server.webview_diag_text())
# 桌面优先：后端不被调用也出用户
server._resp_cache.clear(); server.clear_search_verify_cooldown()
orig=server.api_get; called=[]
server.api_get=lambda *a,**k: called.append(1) or {"status_code":0,"user_list":[]}
server.register_webview_search(lambda *a: {"status_code":0,"user_list":[{"user_info":{"sec_uid":"S1","nickname":"n"}}],"__dc_diag":"注入=有"})
users=server.fetch_search_user("kw144","sessionid=S")
check("桌面优先同源出用户且后端未调用", users and not called, f"{users} {called}")
server.register_webview_search(None); server.api_get=orig
# 免打扰回滚：枚举/notify_type/正文JSON不误判，真值仍识别
def core(setting=b"",meta=b""):
    c=b""
    if meta: c+=dm.pb_field_bytes(50,dm.pb_field_bytes(10,meta))
    if setting: c+=dm.pb_field_bytes(51,setting)
    return dm.pb_parse(c)
check("setting3=2不误判", not dm._is_muted(core(dm.pb_field_varint(3,2)))[0])
check("setting3=1识别", dm._is_muted(core(dm.pb_field_varint(3,1)))[0])
check("notify_type=1不误判", not dm._is_muted(core(meta=b'{"notify_type":1,"push_type":1,"disturb_type":1}'))[0])
check("is_mute=1识别", dm._is_muted(core(meta=b'{"is_mute":1}'))[0])
check("is_mute=2不误判", not dm._is_muted(core(meta=b'{"is_mute":2}'))[0])
# 关注动态：慢作者不拖首屏（预算）+ 缓存先出
f120._require_login=lambda *a,**k:"sessionid=S"; f120._self_sec_uid=lambda c:"ME"
followings=[{"sec_uid":f"U{i}"} for i in range(60)]
f120._user_list=lambda kind,q: {"items":followings if kind=="following" else [],"has_more":False,"cursor_str":"0"}
def slow_videos(sec,cookie,cursor,count):
    time.sleep(0.5)
    return {"items":[{"aweme_id":f"A{sec}","create_time":int(time.time()),"title":"t","author":"a","sec_uid":sec,"candidates":[{"url":"https://x/v.mp4","urls":["https://x/v.mp4"],"width":720,"height":1280}],"best":{"url":"https://x/v.mp4","urls":["https://x/v.mp4"],"width":720,"height":1280},"images":[],"music":{},"statistics":{},"author_raw":{"nickname":"a","sec_uid":sec}}]}
f120.srv.fetch_user_videos=slow_videos
server._resp_cache.clear(); f120._FEED_BUDGET_SECONDS=2.0
t0=time.time(); feed=f120.following_feed({"scope":["all"],"refresh":["0"]}); dt=time.time()-t0
check("关注动态首屏预算内返回", dt<4 and feed["count"]>0, f"{dt:.1f}s {feed.get('count')}")
t0=time.time(); feed2=f120.following_feed({"scope":["all"],"refresh":["1"]}); dt2=time.time()-t0
check("refresh先出缓存不白屏", dt2<1 and feed2.get("refreshing"), f"{dt2:.2f}s")
print(f"\n{len(fails)} fails"); sys.exit(1 if fails else 0)
