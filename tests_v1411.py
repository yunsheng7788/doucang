import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import desktop, server
ok=0; tot=0
def check(name, cond):
    global ok, tot; tot+=1; ok+=bool(cond); print(("PASS " if cond else "FAIL ")+name)

class FakeWin:
    def __init__(self, state): self.state=state
    def evaluate_js(self, js): return __import__("json").dumps(self.state)

api = desktop.Api.__new__(desktop.Api)
# Gao 实测形态：ready complete、title 空、bodyLen 数千 -> 不等 title，约3秒放行
t0=time.time(); good, st = api._wait_page_ready(FakeWin(
    {"href":"https://www.douyin.com/search/x","ready":"complete","title":"","bodyLen":4122}), timeout=15)
check("title空正文已渲染放行", good and time.time()-t0 < 6)
# secsdk 存在立即放行
t0=time.time(); good,_ = api._wait_page_ready(FakeWin(
    {"ready":"interactive","title":"","bodyLen":0,"secsdk":True}), timeout=15)
check("secsdk存在立即放行", good and time.time()-t0 < 3)
# 空白页仍超时不误放行
good,_ = api._wait_page_ready(FakeWin(
    {"ready":"loading","title":"","bodyLen":0}), timeout=2)
check("空白页不误放行", not good)
src=open(os.path.join(os.path.dirname(__file__),"desktop.py"),encoding="utf-8").read()
check("page_state探测secsdk", "byted_acrawler" in src and "secsdk" in src)
check("不再要求title非空", 'state.get("title"):' not in src.split("_wait_page_ready")[1].split("def _ensure")[0].replace('state.get("secsdk") or state.get("title")',''))

# BGM：臆测 play/music 候选已删
cands=server._aweme_bgm_candidates({"music":{"id":"123","play_url":{"uri":"123","url_list":["https://sf6-cdn-tos.douyinstatic.com/obj/ies-music/1.mp3"]}}}, True)
check("无臆测play/music候选", not any("play/music" in u for u in cands))
check("music mp3候选保留", any(u.endswith(".mp3") for u in cands))
check("music_id提取", server._music_id_of({"mid":456})=="456")
detail={"music_info":{"id":"9","play_url":{"url_list":["https://x/ies-music/9.mp3"]}}}
check("music/detail递归取候选", server._bgm_candidates_from_music_detail(detail)==["https://x/ies-music/9.mp3"])
# 探活排序：用本地不可达与 data 不行，mock urlopen
import urllib.request
class R:
    status=206; headers={"Content-Type":"audio/mpeg"}
    def read(self,n=-1): return b"ID"
    def __enter__(self): return self
    def __exit__(self,*a): pass
orig=urllib.request.urlopen
def fake(req, timeout=8):
    if "good" in req.full_url: return R()
    raise urllib.error.HTTPError(req.full_url,403,"x",None,None)
urllib.request.urlopen=fake
try:
    ordered,diag=server._probe_bgm_candidates(["https://bad.example/a.mp3","https://good.example/b.mp3"])
finally:
    urllib.request.urlopen=orig
check("探活通的排前面", ordered[0].startswith("https://good"))
check("探活诊断含主机", any("bad.example" in d for d in diag))
ssrc=open(os.path.join(os.path.dirname(__file__),"server.py"),encoding="utf-8").read()
check("bgm-refresh走music/detail", "/aweme/v1/web/music/detail/" in ssrc)
check("媒体代理拒非媒体", "非媒体" in ssrc)
check("版本与前端一致", server.APP_VERSION in open("frontend/src/lib/app-config.ts",encoding="utf-8").read())
# v1.4.11 内修复：verify_check 建议不误导扫码
import selfcheck_v132 as sc
adv=sc.advice_for("verify_check status_code=2483 请先登录 Cookie 参数")
check("verify建议先判", "打开验证窗口" in adv and "不用重新" in adv)
check("纯登录仍扫码", "扫码" in sc.advice_for("登录已过期 Cookie失效"))
# 更新失败文案不让手动浏览器下载
for fn in ("desktop.py","server.py"):
    src=open(os.path.join(os.path.dirname(__file__),fn),encoding="utf-8").read()
    check(fn+"无手动下载文案", "手动下载替换" not in src and "浏览器手动" not in src)
tsrc=open(os.path.join(os.path.dirname(__file__),"frontend/src/lib/tauri.ts"),encoding="utf-8").read()
check("tauri无手动下载文案", "浏览器手动下载" not in tsrc)
# 搜索超时占锁：第一项挂住超时，第二项应立即跳过不拖总时长
import time as _time
sc._ITEM_TIMEOUTS["search_user"]=1; sc._ITEM_TIMEOUTS["search_video"]=1
def hang(): _time.sleep(5); return "x"
orig_build=sc._build_checks
sc._build_checks=lambda: [("search_user","搜索用户",hang),("search_video","搜索视频",hang),("login","登录状态",lambda:"ok")]
try:
    t0=_time.time(); res=sc.run_checks(); dur=_time.time()-t0
finally:
    sc._build_checks=orig_build
by={r["key"]:r for r in res}
check("搜索超时第二项跳过", "跳过" in by["search_video"]["error"])
check("自检不拖总时长", dur<4)
print(f"{ok}/{tot}"); sys.exit(0 if ok==tot else 1)
