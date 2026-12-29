#!/usr/bin/env python3
# v1.4.11 搜索同源等页面就绪+重试一次+同次不重复调 / 关注动态总预算
import os, sys, time, json
os.chdir(os.path.dirname(os.path.abspath(__file__)))
import server, desktop, features_v120 as f120
fails=[]
def check(n,c,d=""):
    print(("PASS " if c else "FAIL ")+n+(f" | {d}" if d and not c else ""))
    if not c: fails.append(n)
check("version 与前端一致", server.APP_VERSION in open("frontend/src/lib/app-config.ts",encoding="utf-8").read())
src=open("desktop.py").read()
check("等页面就绪再fetch", "_wait_page_ready" in src and 'state.get("title")' in src)
check("原生sessionid判定", "_native_cookie_names" in src)
check("fetch限时+重试一次", "AbortController" in src and "range(2)" in src)

# 假窗口：页面先未就绪(title空)后就绪，fetch第一次异常第二次成功
class FakeWin:
    def __init__(self):
        self.calls=0; self.fetch_n=0; self.dc=None
    def get_cookies(self):
        class M: value="x"
        return [{"sessionid": M()}]
    def evaluate_js(self, js):
        if "document.readyState" in js:
            self.calls+=1
            if self.calls<=2:
                return json.dumps({"href":"https://www.douyin.com/search/x","ready":"loading","title":"","bodyLen":0})
            return json.dumps({"href":"https://www.douyin.com/search/x","ready":"complete","title":"抖音搜索","bodyLen":100})
        if "__dc_search = null" in js:
            self.fetch_n+=1
            self.dc=json.dumps({"__dc_error":"AbortError"}) if self.fetch_n==1 else json.dumps({"status_code":0,"user_list":[]})
            return "started"
        if js.strip()=="window.__dc_search":
            return self.dc
        return "ok"
api=desktop.Api(); fake=FakeWin(); api._search_window=fake; api._search_window_ready=True
desktop.webview=object()
orig_merge=server.merge_verify_cookies; server.merge_verify_cookies=lambda c:0
data=api.search_via_webview("/aweme/v1/web/discover/search/",{"keyword":"x"},"x")
server.merge_verify_cookies=orig_merge; desktop.webview=None
check("未就绪等待+失败重试后成功", isinstance(data,dict) and data.get("status_code")==0, str(data))
check("诊断含原生sessionid与title", "原生sessionid=有" in str(data.get("__dc_diag")) and "抖音搜索" in str(data.get("__dc_diag")), str(data.get("__dc_diag")))

# 同一次搜索用户只调一次同源
server._resp_cache.clear(); server.clear_search_verify_cooldown()
calls=[]
server.register_webview_search(lambda *a: calls.append(1) or {"__dc_diag":"同源fetch超时15秒"})
orig=server.api_get
server.api_get=lambda *a,**k: {"status_code":0,"search_nil_info":{"search_nil_type":"verify_check"},"user_list":[]}
try:
    server.fetch_search_user("kw145","sessionid=S")
except Exception:
    pass
server.register_webview_search(None); server.api_get=orig
check("同次搜索同源只调一次", len(calls)==1, str(calls))

# 关注动态：名单翻页慢(每页0.4s,25页)也必须总预算内首屏
f120._require_login=lambda *a,**k:"sessionid=S"; f120._self_sec_uid=lambda c:"ME"
page_n=[0]
def slow_list(kind,q):
    if kind!="following":
        return {"items":[],"has_more":False,"cursor_str":"0"}
    time.sleep(0.4); page_n[0]+=1
    items=[{"sec_uid":f"U{page_n[0]*20+i}"} for i in range(20)]
    return {"items":items,"has_more":page_n[0]<25,"cursor_str":str(page_n[0])}
f120._user_list=slow_list
def fast_videos(sec,cookie,cursor,count):
    time.sleep(0.3)
    return {"items":[{"aweme_id":f"A{sec}","create_time":int(time.time()),"title":"t","author":"a","sec_uid":sec,"candidates":[{"url":"https://x/v.mp4","urls":["https://x/v.mp4"],"width":720,"height":1280}],"best":{"url":"https://x/v.mp4","urls":["https://x/v.mp4"],"width":720,"height":1280},"images":[],"music":{},"statistics":{},"author_raw":{"nickname":"a","sec_uid":sec}}]}
f120.srv.fetch_user_videos=fast_videos
server._resp_cache.clear(); f120._FEED_BUDGET_SECONDS=4.0
t0=time.time(); feed=f120.following_feed({"scope":["all"],"refresh":["0"]}); dt=time.time()-t0
check("名单慢首屏总预算内", dt<6 and feed["count"]>0, f"{dt:.1f}s count={feed.get('count')}")
t0=time.time(); feed2=f120.following_feed({"scope":["all"],"refresh":["0"]}); dt2=time.time()-t0
check("缓存命中秒回", dt2<1 and feed2["count"]>0, f"{dt2:.2f}s")
# 扫描超时到点就走（慢作者10秒，预算1秒）
f120.srv.fetch_user_videos=lambda *a: (time.sleep(10), {"items":[]})[1]
t0=time.time(); merged=f120._scan_authors([f"S{i}" for i in range(24)],"c",set(),budget=1.0); dt3=time.time()-t0
check("扫描预算到点返回", dt3<2.5, f"{dt3:.1f}s")
inbox=open("frontend/src/components/v12/inbox-view.tsx").read()
check("单聊红群聊灰", "c.is_muted || c.is_group" in inbox and "个人消息未读" in inbox)
# 444 stale兜底
server._resp_cache.clear(); server._user_videos_stale.clear(); server._PROFILE_RETRY_DELAYS=(0,0)
orig_api=server.api_get
server.api_get=lambda *a,**k: {"status_code":0,"aweme_list":[],"max_cursor":"0","has_more":False}
r1=server.fetch_user_videos("SEC145","sessionid=S","0",20)
server._resp_cache.clear()
def boom(*a,**k): raise ValueError("接口 HTTP 444")
server.api_get=boom
r2=server.fetch_user_videos("SEC145","sessionid=S","0",20)
server.api_get=orig_api
check("444用上次成功兜底标注stale", r2.get("stale") is True, str(r2))
pm=open("frontend/src/components/v12/profile-manage.tsx").read()
check("作品数统一头部口径", "user.aweme_count || pick" in pm)
print(f"\n{len(fails)} fails"); sys.exit(1 if fails else 0)
