#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
抖音无水印下载工具（本地版）
- 单条链接解析：取无水印 CDN 流（playwm->play / watermark=1->0），按 bit_rate 阶梯选最高档，不转码
- 我的账号：点赞 / 收藏 / 推荐流列表（需要粘贴自己的登录 Cookie，仅保存在本机 data/config.json）
- 本地管理：下载记录、搜索、删除、去重
仅供个人保存自己有权保存的内容，请遵守平台规则与版权要求。
"""
import hashlib, http.client, json, mimetypes, os, re, ssl, sys, time, threading, urllib.request, urllib.parse, urllib.error
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if getattr(sys, "frozen", False):  # PyInstaller 打包的桌面版
    ROOT = Path(sys.executable).resolve().parent
    _STATIC_ROOT = Path(getattr(sys, "_MEIPASS", ROOT))
else:
    ROOT = Path(__file__).resolve().parent
    _STATIC_ROOT = ROOT
# v1.1.3 安装布局：根目录只放 DouCang.exe + uninstall.exe，
# 配置文件统一收进 data/ 子文件夹，下载视频在 downloads/（可在设置改）。
DATA_DIR = ROOT / "data"
DL_DIR = ROOT / "downloads"
CONFIG_FILE = DATA_DIR / "config.json"
LIB_FILE = DATA_DIR / "library.json"

def _migrate_legacy_data(root=ROOT, data_dir=DATA_DIR):
    """旧版（≤v1.1.2）配置文件在 exe 同目录，自动迁移进 data/ 不丢登录态。
    data/ 已有同名文件时不覆盖，旧文件改名 .bak 保留。"""
    import shutil
    data_dir.mkdir(parents=True, exist_ok=True)
    moved = []
    for name in ("config.json", "library.json", "failed_downloads.json",
                 "cookie.txt", "capture-ca"):
        src, dst = root / name, data_dir / name
        if not src.exists():
            continue
        try:
            if dst.exists():
                bak = root / (name + ".bak")
                if not bak.exists():
                    shutil.move(str(src), str(bak))
            else:
                shutil.move(str(src), str(dst))
                moved.append(name)
        except Exception:
            pass  # 迁移失败不阻断启动，下次再试
    return moved

_migrate_legacy_data()
DL_DIR.mkdir(exist_ok=True)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36")
lock = threading.Lock()
tasks = {}  # id -> {status, progress, title, error}
cancelled_tasks = set()
paused_tasks = set()
_dl_queue = []          # 待下载 aweme_id 顺序（队列排序的对象）
_dl_jobs = {}           # aweme_id -> (item, cookie, prepare)
_dl_active = 0          # 正在下载数（受 max_concurrent 限制）
_dl_queue_lock = threading.Lock()
FAILED_FILE = DATA_DIR / "failed_downloads.json"
qr_sessions = {}  # session_id -> {token, cookies(dict), status, message, created}
_resp_cache = {}  # key -> (expire_ts, value) 接口短时缓存，避免重复翻页/切页重拉
_cache_lock = threading.Lock()
_img_cache = {}   # url -> (content_type, bytes) 封面/头像内存缓存
_img_cache_lock = threading.Lock()
_conn_pool = {}   # host -> [HTTPSConnection] keep-alive 连接池
_conn_pool_lock = threading.Lock()
_account_status_cache = {}  # cookie 指纹 -> (expire_ts, result) CK 过期检测缓存
_account_status_lock = threading.Lock()

def _cache_get(key):
    with _cache_lock:
        hit = _resp_cache.get(key)
        if hit and hit[0] > time.time():
            return hit[1]
        _resp_cache.pop(key, None)
    return None

def _cache_put(key, value, ttl):
    with _cache_lock:
        if len(_resp_cache) > 200:
            _resp_cache.clear()
        _resp_cache[key] = (time.time() + ttl, value)
    return value

def _ck(*parts):
    return hashlib.md5("|".join(str(x) for x in parts).encode()).hexdigest()

# ---------- 配置与资料库 ----------
def load_json(p, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default

def save_json(p, data):
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

def get_config():
    return load_json(CONFIG_FILE, {"cookie": "", "sec_uid": "", "download_dir": str(DL_DIR)})

def get_library():
    return load_json(LIB_FILE, [])

def add_library(item):
    with lock:
        lib = get_library()
        lib = [x for x in lib if x.get("aweme_id") != item["aweme_id"]]
        lib.insert(0, item)
        save_json(LIB_FILE, lib)

# ---------- HTTP 基础 ----------
def http_get(url, cookie="", referer="https://www.douyin.com/", timeout=25, extra_headers=None):
    headers = {"User-Agent": UA, "Referer": referer,
               "Accept": "application/json, text/plain, */*",
               "Accept-Language": "zh-CN,zh;q=0.9"}
    if cookie:
        headers["Cookie"] = cookie
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.geturl(), r.read()

def parse_cookie(cookie):
    out = {}
    for part in (cookie or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out

# 被 Argus 门禁的端点：除 a_bogus 外还要 x-secsdk-web-signature（需 Cookie 里有 UIFID）
GATED_PATHS = {"/aweme/v1/web/aweme/detail/", "/aweme/v1/web/aweme/favorite/",
               "/aweme/v1/web/aweme/listcollection/", "/aweme/v1/web/aweme/post/",
               "/aweme/v1/web/mix/listcollection/", "/aweme/v1/web/series/aweme/",
               "/aweme/v1/web/mix/aweme/", "/aweme/v1/web/collects/list/",
               "/aweme/v1/web/collects/video/list/"}
# 写操作/门禁端点走 hj 域名（接口清单）；其余走主站
HJ_PATHS = {"/aweme/v1/web/mix/listcollection/", "/aweme/v1/web/series/aweme/"}

def _pooled_fetch(url, method, headers, body):
    """keep-alive 连接池请求，省掉每次 TLS 握手；失败抛异常由调用方兜底。"""
    u = urllib.parse.urlparse(url)
    host = u.hostname
    path = u.path + ("?" + u.query if u.query else "")
    conn = None
    with _conn_pool_lock:
        pool = _conn_pool.setdefault(host, [])
        if pool:
            conn = pool.pop()
    if conn is None:
        conn = http.client.HTTPSConnection(host, 443, timeout=30,
                                           context=ssl.create_default_context())
    try:
        conn.request(method, path, body=body, headers=headers)
        r = conn.getresponse()
        data = r.read()
        status = r.status
        if not r.will_close:
            with _conn_pool_lock:
                pool = _conn_pool.setdefault(host, [])
                if len(pool) < 6:
                    pool.append(conn)
                    conn = None
        return status, data
    finally:
        if conn is not None:
            try: conn.close()
            except Exception: pass


def _base_params(cookie):
    """Web 接口通用参数（api_request 与 WebView 同源搜索共用同一形态）。"""
    cookies = parse_cookie(cookie)
    base = {"device_platform": "webapp", "aid": "6383", "channel": "channel_pc_web",
            "update_version_code": "170400", "pc_client_type": "1",
            "pc_libra_divert": "Windows", "version_code": "290100",
            "version_name": "29.1.0", "cookie_enabled": "true",
            "screen_width": "1536", "screen_height": "864",
            "browser_language": "zh-CN", "browser_platform": "Win32",
            "browser_name": "Chrome", "browser_version": "139.0.0.0",
            "browser_online": "true", "engine_name": "Blink",
            "engine_version": "139.0.0.0", "os_name": "Windows",
            "os_version": "10", "cpu_core_num": "16", "device_memory": "8",
            "platform": "PC", "downlink": "10", "effective_type": "4g",
            "round_trip_time": "200", "support_h265": "1", "support_dash": "1",
            "uifid": "", "msToken": cookies.get("msToken", "")}
    return base

def api_request(path, params, cookie, method="GET", data=None, referer=None, host=None,
                extra_headers=None, gated=None, raw_body=None):
    """抖音 Web 接口，带 a_bogus 签名；门禁端点再补 websign。
    签名实现来自 jiji262/douyin-downloader（MIT），见 signing/ 目录。
    v1.2.0：extra_headers 供写操作注入 bd-ticket-guard/csrf 头；
    gated 显式指定是否走 websign 门禁签名；raw_body 供头像 multipart 上传。"""
    from signing.abogus import ABogus, BrowserFingerprintGenerator
    from signing.websign import sign_web_url, uifid_from_cookies, VERIFY_FP_COOKIE_KEY
    cookies = parse_cookie(cookie)
    base = _base_params(cookie)
    base.update(params)
    gated = (path in GATED_PATHS) if gated is None else gated
    uifid = uifid_from_cookies(cookies) if gated else ""
    if uifid:
        base["uifid"] = uifid
    query = urllib.parse.urlencode(base)
    body_str = urllib.parse.urlencode(data or {})
    fp = BrowserFingerprintGenerator.generate_fingerprint("Chrome")
    signed_query, _ab, ua, _body = ABogus(fp=fp, user_agent=UA).generate_abogus(query, body_str)
    url = "https://" + (host or ("www-hj.douyin.com" if path in HJ_PATHS else "www.douyin.com")) + path + "?" + signed_query
    headers = {"User-Agent": ua, "Referer": referer or "https://www.douyin.com/?recommend=1",
               "Accept": "*/*", "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7"}
    if cookie:
        headers["Cookie"] = cookie
    if uifid:
        url = sign_web_url(url, uifid=uifid,
                           verify_fp=cookies.get(VERIFY_FP_COOKIE_KEY, ""))
        headers["uifid"] = uifid
    if extra_headers:
        headers.update(extra_headers)
    req_data = raw_body if raw_body is not None else (
        body_str.encode() if method == "POST" else None)
    if method == "POST" and "Content-Type" not in headers:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        status, body = _pooled_fetch(url, method, headers, req_data)
    except Exception:
        req = urllib.request.Request(url, data=req_data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                status, body = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, body = e.code, e.read()
    if status >= 400:
        hint = ""
        if gated and not uifid:
            hint = "（Cookie 里缺 UIFID，门禁签名签不了：请在抖音网页版登录后重新复制完整 Cookie）"
        raise ValueError(f"接口 HTTP {status}{hint}")
    if not body:
        raise ValueError("接口返回空响应，多半被风控，稍后再试或换 Cookie")
    return json.loads(body.decode("utf-8", "ignore"))


def api_get(path, params, cookie, **kw):
    return api_request(path, params, cookie, **kw)

# ---------- 解析核心 ----------
def extract_aweme_id(text):
    m = re.search(r"(?:video|note)/(\d{10,})", text)
    if m:
        return m.group(1)
    m = re.search(r"modal_id=(\d{10,})", text)
    if m:
        return m.group(1)
    return None

MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def resolve_link(text):
    """从分享文案/短链拿到 aweme_id。短链只看跳转 Location，不打开落地页（避免 403）。"""
    aid = extract_aweme_id(text)
    if aid:
        return aid
    m = re.search(r"https?://[^\s，。]+", text)
    if not m:
        raise ValueError("没找到链接")
    url = m.group(0).rstrip("/.,，。")
    opener = urllib.request.build_opener(_NoRedirect)
    for ua in (MOBILE_UA, UA):
        cur = url
        for _ in range(5):
            req = urllib.request.Request(cur, headers={"User-Agent": ua})
            try:
                with opener.open(req, timeout=20) as r:
                    aid = extract_aweme_id(r.geturl())
                    if aid:
                        return aid
                    break
            except urllib.error.HTTPError as e:
                loc = e.headers.get("Location") or ""
                aid = extract_aweme_id(loc)
                if aid:
                    return aid
                if loc:
                    cur = urllib.parse.urljoin(cur, loc)
                    continue
                break
    raise ValueError("短链没解析出作品 ID，换成浏览器里打开后的完整链接（douyin.com/video/数字）再试")

def extract_links(text):
    """从整段文本提取全部抖音链接（分享文案混排/多行/txt 导入），去重保序。"""
    text = str(text or "")
    found = []
    for m in re.finditer(r"https?://[^\s，。；、）】\"'<>]+", text):
        url = m.group(0).rstrip("/.,，。；;")
        host = urllib.parse.urlparse(url).hostname or ""
        if "douyin.com" in host or "iesdouyin.com" in host:
            found.append(url)
    for m in re.finditer(r"(?:v\.douyin\.com|www\.douyin\.com)/[^\s，。；、）】\"'<>]+", text):
        url = "https://" + m.group(0).rstrip("/.,，。；;")
        if url not in found:
            found.append(url)
    seen, out = set(), []
    for u in found:
        if u not in seen:
            seen.add(u); out.append(u)
    return out

_anon_cookie = ""

def anonymous_cookie():
    """匿名 ttwid：无登录时让详情接口少被风控。"""
    global _anon_cookie
    if _anon_cookie:
        return _anon_cookie
    try:
        data = json.dumps({"region": "cn", "aid": 1768, "needFid": False,
                           "service": "www.ixigua.com",
                           "migrate_info": {"ticket": "", "source": "node"},
                           "cbUrlProtocol": "https", "union": True}).encode()
        req = urllib.request.Request(
            "https://ttwid.bytedance.com/ttwid/union/register/", data=data,
            headers={"Content-Type": "application/json", "User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            for h in r.headers.get_all("Set-Cookie") or []:
                m = re.search(r"ttwid=([^;]+)", h)
                if m:
                    _anon_cookie = f"ttwid={m.group(1)}"
                    break
    except Exception:
        pass
    return _anon_cookie

def no_watermark(url):
    if not url:
        return url
    return (url.replace("playwm", "play")
               .replace("watermark=1", "watermark=0")
               .replace("/playwm/", "/play/"))

def ordered_media_urls(urls):
    """同一档位的多个播放地址排序：www.douyin.com/aweme/v1/play/ 优先。

    实测（2026-12-23 云端推荐流）：url_list[0]/[1] 的 douyinvod.com 直链
    带签名参数，服务端直接 403；url_list 末尾的 douyin.com/aweme/v1/play/
    地址 Range 请求返回 206 可正常播放/下载。旧代码只取 urls[0] 并丢弃
    其余地址，是「媒体加载失败」的根因。全部保留作降级链。"""
    seen, play_api, others = set(), [], []
    for u in urls or []:
        u = no_watermark(str(u or "").strip())
        if not u or u in seen:
            continue
        seen.add(u)
        if "/aweme/v1/play/" in u:
            play_api.append(u)
        else:
            others.append(u)
    return play_api + others

def candidates_from_aweme(aweme):
    """从作品 JSON 提取全部清晰度候选，最高档在前；每档保留全部备用地址。"""
    video = aweme.get("video") or {}
    out = []
    for br in video.get("bit_rate") or []:
        pa = br.get("play_addr") or {}
        urls = ordered_media_urls(pa.get("url_list") or [])
        if not urls:
            continue
        out.append({
            "url": urls[0],
            "urls": urls,
            "watermarked": all("playwm" in u or "watermark=1" in u for u in urls),
            "is_dash": False,
            "width": pa.get("width") or br.get("width") or 0,
            "height": pa.get("height") or br.get("height") or 0,
            "bit_rate": br.get("bit_rate") or 0,
            "gear": br.get("gear_name") or "",
            "quality_type": br.get("quality_type") or 0,
            "data_size": pa.get("data_size") or 0,
            # is_h265 缺失/为字符串时靠 gear_name 兜底判定：
            # bytevc1/hevc 档就是 H265，误判成 H264 会被选作
            # 在线播放流，WebView2 解不了画面只出声（黑屏有声）
            "is_h265": bool(br.get("is_h265")) and str(
                br.get("is_h265")).lower() not in ("0", "false")
                or any(k in str(br.get("gear_name") or "").lower()
                       for k in ("bytevc", "h265", "hevc")),
        })
    if not out:
        for key in ("play_addr_h264", "play_addr", "download_addr", "dash_addr"):
            pa = video.get(key) or {}
            urls = ordered_media_urls(pa.get("url_list") or [])
            if urls:
                out.append({"url": urls[0], "urls": urls,
                            "watermarked": all("playwm" in u or "watermark=1" in u for u in urls),
                            "is_dash": key == "dash_addr",
                            "width": pa.get("width") or video.get("width") or 0,
                            "height": pa.get("height") or video.get("height") or 0,
                            "bit_rate": 0, "gear": key, "quality_type": 0,
                            "data_size": pa.get("data_size") or 0, "is_h265": False})
                break
    out.sort(key=lambda c: (min(c["width"], c["height"]) or max(c["width"], c["height"]),
                            c["bit_rate"], c["data_size"]), reverse=True)
    return out

def _cand_rank(c):
    """质量档位数值（推断：原版 quality_type 映射后的 rank，越大越好）。
    这里用短边分辨率做 rank，quality_type 作次级。"""
    return (min(c.get("width") or 0, c.get("height") or 0), c.get("quality_type") or 0)

def select_candidate(cands, preference="auto"):
    """下载选流，对齐原版 downloader/quality.rs 伪代码（多集合过滤+元组最大+偏好分发）。
    五个 bool 字段确切对应未定名（伪代码补充 §1），此处推断映射：
    is_h265 / is_h264(=not h265) / watermarked / is_dash。
    preference 与设置页 download_quality 选项对应（9 项 ≈ 原版 10 分支，auto 与最高同路推断）。"""
    if not cands:
        return None
    # 集合 A：可直接下载的候选（排除 DASH 分片流）
    A = [c for c in cands if not c.get("is_dash")] or list(cands)
    def best_of(pool, key):
        return max(pool, key=key) if pool else None
    # 预计算最佳：H264 非水印源优先（伪代码步骤 2）
    pool_h264 = [c for c in A if not c.get("is_h265") and not c.get("watermarked")]
    best_h264 = best_of(pool_h264, lambda c: (_cand_rank(c), c.get("data_size") or 0))
    # 集合 B/C（伪代码步骤 3）：非水印源 -> 其中 H265 子集
    B = [c for c in A if not c.get("watermarked")] or A
    C = [c for c in B if c.get("is_h265")]
    # auto/最高：分辨率档位优先，其次码率；同档偏好 H264（兼容性），
    # 不能因为有 H265 就选低一档的 H265（清晰度下降的根因）
    best_any = best_of(B, lambda c: (_cand_rank(c), c.get("bit_rate") or 0,
                                     not c.get("is_h265"), c.get("data_size") or 0))
    smallest = min((c for c in A if (c.get("data_size") or 0) > 0),
                   key=lambda c: c["data_size"], default=None) or \
        min(A, key=lambda c: _cand_rank(c))
    pref = str(preference or "auto").lower()
    if pref in ("auto", "highest", ""):
        return best_any or best_h264 or A[0]
    if pref == "h264":
        return best_h264 or best_any or A[0]
    if pref == "smallest":
        return smallest
    target = {"4k": 2160, "2k": 1440, "1080p": 1080, "720p": 720, "480p": 480}.get(pref)
    if target:
        under = [c for c in B if min(c.get("width") or 0, c.get("height") or 0) <= target]
        pool = under or B
        return best_of(pool, lambda c: (_cand_rank(c), not c.get("is_h265"),
                                        c.get("data_size") or 0))
    return best_any or A[0]


def playback_candidate(cands):
    """在线播放选流：优先 H264 最高档（WebView2/Chromium 对 H265 支持
    依赖系统解码器，常黑屏/报错）；没有 H264 才用最高档。下载不受影响。"""
    if not cands:
        return None
    h264 = [c for c in cands if not c.get("is_h265") and not c.get("is_dash")]
    pool = h264 or [c for c in cands if not c.get("is_dash")] or cands
    return max(pool, key=lambda c: (_cand_rank(c), c.get("bit_rate") or 0,
                                    c.get("data_size") or 0))

# ---------- 无效条目过滤（v1.3.3） ----------
# 推荐流/各列表会混入广告卡、直播占位、已删除/失效作品的空壳条目，
# 渲染出来就是「未知/无标题/未知作者」空白卡。列表组装层统一剔除；
# 单条解析（fetch_detail）不走过滤，用户粘的链接照常解析/报错。
_VALID_AWEME_TYPES = {0, 68}  # 0=视频 68=图文；其余多为直播/广告/活动卡


def _url_list_first(obj):
    if isinstance(obj, dict):
        for u in obj.get("url_list") or []:
            if u:
                return str(u)
    elif isinstance(obj, str) and obj:
        return obj
    return ""


def _aweme_image_nodes(aweme):
    """图片节点全量提取：aweme.images / image_post_info.images /
    note_info.images / image_list 等形态都认，避免只拿到首图。"""
    candidates = [aweme.get("images"), aweme.get("image_list")]
    for key in ("image_post_info", "note_info", "note", "image_info"):
        node = aweme.get(key)
        if isinstance(node, dict):
            candidates += [node.get("images"), node.get("image_list"),
                           node.get("note_images")]
    best = []
    for cand in candidates:
        if isinstance(cand, list) and len(cand) > len(best):
            best = cand
    return [x for x in best if isinstance(x, (dict, str))]


def _image_node_url(img):
    if isinstance(img, str):
        return img
    if not isinstance(img, dict):
        return ""
    for key in ("url_list", "display_image", "origin_image",
                "download_image", "large_image", "image", "cover"):
        node = img.get(key)
        url = next((str(u) for u in node if u), "") \
            if isinstance(node, list) else _url_list_first(node)
        if url:
            return url
    for key in ("url", "display_url", "download_url"):
        if isinstance(img.get(key), str) and img[key]:
            return img[key]
    return ""


def _aweme_images(aweme):
    return [no_watermark(u) for u in
            (_image_node_url(x) for x in _aweme_image_nodes(aweme)) if u]


def _aweme_cover(aweme):
    video = aweme.get("video") or {}
    for key in ("origin_cover", "cover", "dynamic_cover"):
        url = _url_list_first(video.get(key))
        if url:
            return url
    images = _aweme_images(aweme)
    return images[0] if images else ""


def _aweme_live_photos(aweme):
    """实况照片动效地址（与 images 等长对齐，无实况的位置为 ""）。

    协议事实：实况图每张是「静态首帧 + 短 mp4」，静态图在
    images[i].url_list，动效在 images[i].video.play_addr.url_list
    （个别形态为 images[i].live_photo.play_addr / video_url）。
    普通图集没有 video 字段，不会凭空多出动效。"""
    out = []
    for img in _aweme_image_nodes(aweme):
        url = ""
        if isinstance(img, dict):
            for node in (img.get("video"), img.get("live_photo")):
                if isinstance(node, dict):
                    url = _url_list_first(node.get("play_addr")) or \
                        _url_list_first(node.get("download_addr")) or \
                        (node.get("play_url") if isinstance(
                            node.get("play_url"), str) else "")
                    if url:
                        break
            if not url and isinstance(img.get("video_url"), str):
                url = img["video_url"]
        out.append(no_watermark(url) if url else "")
    return out


def _url_list_all(node):
    """url_list 全部地址（保序去重）；字符串/ dict 形态兼容。"""
    out = []
    def add(u):
        if isinstance(u, str) and u and u not in out:
            out.append(u)
    if isinstance(node, str):
        add(node)
    elif isinstance(node, dict):
        for u in node.get("url_list") or []:
            add(u)
        add(node.get("url"))
    elif isinstance(node, list):
        for u in node:
            add(u if isinstance(u, str) else _url_list_first(u))
    return out


def _aweme_bgm_candidates(aweme, is_image_post=False):
    """配乐候选链：music 各字段全部 url_list + 图集幻灯片流兜底。
    此前只取第一个地址，CDN 首址 403（prime 直链常见）就静默无声，
    前端按候选链逐个重试。"""
    music = aweme.get("music") or {}
    out = []
    # v1.4.11 删除臆测的 /aweme/v1/play/music/ 候选（实测全灭，
    # 返回非音频污染候选链）；新鲜地址走 music/detail 同源接口。
    for key in ("play_url", "play_url_lowbr", "play_addr", "audio_url",
                "audio_addr", "url", "download_url"):
        for u in _url_list_all(music.get(key)):
            if u not in out:
                out.append(u)
    if is_image_post:
        video = aweme.get("video") or {}
        for key in ("play_addr", "audio_addr", "download_addr"):
            for u in _url_list_all(video.get(key)):
                if u not in out:
                    out.append(u)
    return out


def _aweme_bgm_url(aweme, is_image_post=False):
    cands = _aweme_bgm_candidates(aweme, is_image_post)
    return cands[0] if cands else ""

def _music_id_of(music):
    music = music or {}
    for k in ("id", "mid", "music_id"):
        if music.get(k):
            return str(music[k])
    return ""

def _bgm_candidates_from_music_detail(data):
    """music/detail 响应形态多变：递归找 music 节点取候选。"""
    out = []
    def walk(node, depth=0):
        if depth > 6 or not isinstance(node, dict):
            return
        if any(k in node for k in ("play_url", "play_addr", "audio_url")):
            for u in _aweme_bgm_candidates({"music": node}):
                if u not in out:
                    out.append(u)
        for v in node.values():
            if isinstance(v, dict):
                walk(v, depth + 1)
            elif isinstance(v, list):
                for it in v[:20]:
                    walk(it, depth + 1)
    walk(data or {})
    return out

def _probe_bgm_candidates_detailed(cands, cookie=""):
    """服务端逐个探活，返回 (通的, 不通的, 诊断列表)。

    探活的请求形状必须与 media_proxy 实际转发一致，否则探活判死、
    代理却能播（或反之）：代理依次试 带Cookie+Referer /
    无Cookie带Referer / 裸请求 三种头，且客户端不带 Range 时
    代理也不带 Range。旧探活只试两种头且恒带 Range，CDN 拒
    Range/拒 Cookie 时把能播的地址也判死。"""
    good, bad, diag = [], [], []
    base_variants = [
        {"User-Agent": UA, "Referer": "https://www.douyin.com/",
         "Accept-Encoding": "identity",
         **({"Cookie": cookie} if cookie else {})},
        {"User-Agent": UA, "Referer": "https://www.douyin.com/",
         "Accept-Encoding": "identity"},
        {"User-Agent": UA, "Accept-Encoding": "identity"},
    ]
    for u in cands[:12]:
        host = urllib.parse.urlparse(u).hostname or ""
        ok = False; note = ""
        # 先 Range 探（与 audio 元素经代理的请求一致），全灭再
        # 无 Range 探一轮（代理无 Range 时的形状）
        for use_range in (True, False):
            if ok:
                break
            for base in base_variants:
                hdrs = dict(base)
                if use_range:
                    hdrs["Range"] = "bytes=0-1"
                try:
                    req = urllib.request.Request(u, headers=hdrs)
                    with urllib.request.urlopen(req, timeout=8) as r:
                        ctype = (r.headers.get("Content-Type") or "").lower()
                        r.read(2)
                        if r.status in (200, 206) and not ctype.startswith(
                                ("text/", "application/json")):
                            ok = True; note = f"{r.status} {ctype}"
                            break
                        note = f"{r.status} {ctype or '无类型'}"
                except Exception as e:
                    note = f"{type(e).__name__} {getattr(e, 'code', '')}".strip()
        diag.append(f"{host}:{'通' if ok else '不通'}({note})")
        (good if ok else bad).append(u)
    return good, bad, diag


def _probe_bgm_candidates(cands, cookie=""):
    """兼容旧调用：返回 (通的在前+不通的, 诊断列表)。"""
    good, bad, diag = _probe_bgm_candidates_detailed(cands, cookie)
    return good + bad, diag


def refresh_bgm_candidates(aweme_id, music_id="", cookie=""):
    """BGM 刷新：同源详情 + music/detail 取新鲜地址，探活后只回
    真能播的。任一来源失败不拖垮其他来源（旧实现同源已拿到
    候选后仍无条件 fetch_detail，详情被风控抛错就整单失败，
    前端只看到「刷新失败」）；全探不通时 success=False 并带
    诊断，不再把死地址原样回给前端逐个重试一遍。"""
    cands, errors = [], []
    if webview_available():
        try:
            _wv = webview_search(
                "/aweme/v1/web/aweme/detail/",
                {**_base_params(cookie), "aweme_id": aweme_id})
            _detail = (_wv or {}).get("aweme_detail") or {}
            if _detail:
                music_id = music_id or _music_id_of(_detail.get("music"))
                cands = _aweme_bgm_candidates(
                    _detail, bool(_detail.get("images")))
        except Exception as e:
            errors.append(f"同源详情 {type(e).__name__}")
        if music_id:
            try:
                _md = webview_search(
                    "/aweme/v1/web/music/detail/",
                    {**_base_params(cookie), "music_id": music_id})
                fresh = [u for u in _bgm_candidates_from_music_detail(_md)
                         if u not in cands]
                cands = fresh + cands
            except Exception as e:
                errors.append(f"music/detail {type(e).__name__}")
    if not cands:
        # 同源没拿到才走后端详情/分享页兜底；抛错只记诊断
        try:
            item = fetch_detail(aweme_id, cookie)
            for _u in item.get("bgm_candidates") or []:
                if _u not in cands:
                    cands.append(_u)
            if not cands and item.get("bgm_url"):
                cands.append(item["bgm_url"])
        except Exception as e:
            errors.append(f"详情兜底 {e}")
    good, _bad, diag = _probe_bgm_candidates_detailed(cands, cookie)
    if good:
        return {"success": True, "bgm_url": good[0],
                "bgm_candidates": good, "bgm_diag": diag,
                "bgm_errors": errors}
    return {"success": False, "bgm_url": "", "bgm_candidates": [],
            "bgm_diag": diag, "bgm_errors": errors,
            "message": "BGM 刷新后仍无可播地址（"
                       + ("；".join(diag) or "没取到配乐地址")
                       + ("；" + "；".join(errors) if errors else "")
                       + "）"}


def classify_media(aweme, images=None, live_photos=None, cands=None):
    """作品格式分类（v1.4.0），返回 media_kind：
    video 普通视频 / images 图集 / live_photo 实况照片 /
    note 图文笔记 / unknown 无媒体。

    判定顺序（结构优先于类型码，类型码缺失也能判）：
    1. 任一图片带实况动效 -> live_photo（哪怕混排普通图）；
    2. 有图片：aweme_type=68 且带笔记信号（media_type=2、
       note/is_note 字段、或正文 >=140 字长文）-> note，
       其余图片作品 -> images（图集）；
    3. 有可播视频候选 -> video；
    4. 其余 unknown。
    注意图集的 video.play_addr 是配乐不是视频，调用方须先按
    is_image_post 结构把这类伪候选清掉再传入 cands。"""
    if images is None:
        images = _aweme_images(aweme)
    if live_photos is None:
        live_photos = _aweme_live_photos(aweme)
    if any(live_photos):
        return "live_photo"
    if images:
        try:
            atype = int(aweme.get("aweme_type"))
        except (TypeError, ValueError):
            atype = None
        try:
            mtype = int(aweme.get("media_type"))
        except (TypeError, ValueError):
            mtype = None
        desc = str(aweme.get("desc") or "")
        if atype == 68 and (mtype == 2 or aweme.get("note")
                            or aweme.get("is_note")
                            or len(desc.strip()) >= 140):
            return "note"
        return "images"
    if cands:
        return "video"
    return "unknown"


def _is_ad_aweme(aweme):
    if aweme.get("is_ads") or aweme.get("is_ad"):
        return True
    return any(aweme.get(k) for k in ("ad_info", "raw_ad_data", "ads_info"))


def _is_live_placeholder(aweme, has_media):
    if aweme.get("is_live") or aweme.get("is_living"):
        return True
    for key in ("live_room", "room", "cell_room", "live_info"):
        room = aweme.get(key)
        if isinstance(room, dict) and room:
            rid = room.get("room_id") or room.get("id") or room.get("id_str")
            if (rid and str(rid) != "0") or room.get("status") in (1, 2, "1", "2"):
                return True
    # 裸 room_id：直播回放等可播条目也可能带，有可播媒体时不误杀
    if not has_media:
        for key in ("room_id", "live_room_id"):
            v = aweme.get(key)
            if v and str(v) != "0":
                return True
    return False


def aweme_invalid_reason(aweme):
    """原始 aweme 是否为无效占位条目；有效返回 None，否则返回原因码。"""
    if not isinstance(aweme, dict):
        return "not_dict"
    aid = str(aweme.get("aweme_id") or "").strip()
    if not aid or aid == "0":
        return "no_aweme_id"
    if _is_ad_aweme(aweme):
        return "ad"
    atype = aweme.get("aweme_type")
    if atype is not None:
        try:
            if int(atype) not in _VALID_AWEME_TYPES:
                return "aweme_type"
        except (TypeError, ValueError):
            return "aweme_type"
    status = aweme.get("status") if isinstance(aweme.get("status"), dict) else {}
    if status.get("is_delete") or aweme.get("is_deleted"):
        return "deleted"
    images = _aweme_images(aweme)
    has_media = bool(images) or bool(candidates_from_aweme(aweme))
    if _is_live_placeholder(aweme, has_media):
        return "live"
    if not has_media:
        return "no_media"
    author = aweme.get("author") or {}
    has_author = bool(str(author.get("nickname") or "").strip()
                      or author.get("sec_uid") or author.get("uid"))
    if not has_author and not _aweme_cover(aweme):
        return "no_author_no_cover"
    return None


def is_valid_aweme(aweme):
    return aweme_invalid_reason(aweme) is None


def filter_valid_awemes(awemes):
    return [a for a in awemes or [] if is_valid_aweme(a)]


def summarize_list(awemes):
    """列表组装统一入口：过滤无效条目后再 summarize。"""
    return [summarize(a) for a in filter_valid_awemes(awemes)]


def is_valid_item(item):
    """summarize() 结果的同类过滤（关注动态等已组装列表用）。"""
    if not isinstance(item, dict):
        return False
    aid = str(item.get("aweme_id") or "").strip()
    if not aid or aid == "0" or item.get("is_ads"):
        return False
    atype = item.get("aweme_type")
    if atype is not None:
        try:
            if int(atype) not in _VALID_AWEME_TYPES:
                return False
        except (TypeError, ValueError):
            return False
    images = item.get("images") or []
    if not images and not (item.get("candidates") or item.get("best")
                           or item.get("live_photo_urls")):
        return False
    has_author = bool(str(item.get("author") or "").strip()
                      or item.get("sec_uid"))
    if not has_author and not (item.get("cover") or images):
        return False
    return True


def filter_valid_items(items):
    return [it for it in items or [] if is_valid_item(it)]


def summarize(aweme):
    """原始 aweme -> 列表条目（全列表接口统一形状，v1.4.0 补格式）。

    media_kind: video/images/live_photo/note/unknown（见
    classify_media）；图集/图文给 images 图片列表 + bgm_url 配乐，
    实况给 live_photos（与 images 对齐的动效视频地址）+
    live_photo_urls（仅动效地址列表）。图集 video.play_addr 是
    配乐音频不是视频流，必须清掉伪候选，否则图集被当视频播 mp3。"""
    author = aweme.get("author") or {}
    video = aweme.get("video") or {}
    images = _aweme_images(aweme)
    live_photos = _aweme_live_photos(aweme)
    cover = _aweme_cover(aweme) or None
    cands = candidates_from_aweme(aweme)
    try:
        atype = int(aweme.get("aweme_type"))
    except (TypeError, ValueError):
        atype = None
    try:
        mtype = int(aweme.get("media_type"))
    except (TypeError, ValueError):
        mtype = None
    # 图片作品结构：有图且（图文类型码/media_type=2/无 bit_rate 阶梯）
    is_image_post = bool(images) and (
        atype == 68 or mtype == 2 or not video.get("bit_rate"))
    if is_image_post:
        cands = []
    media_kind = classify_media(aweme, images, live_photos, cands)
    if media_kind in ("images", "live_photo", "note"):
        is_image_post = True
    stats = aweme.get("statistics") or {}
    music = aweme.get("music") or {}
    desc = aweme.get("desc") or ""
    live_urls = [u for u in live_photos if u]
    return {
        "aweme_id": str(aweme.get("aweme_id") or ""),
        "title": desc if desc.strip() else "（无标题作品）",
        "aweme_type": aweme.get("aweme_type"),
        "media_kind": media_kind,
        # media_type 兼容旧前端取值（image/video/live_photo），
        # 精细分类认 media_kind
        "media_type": "image" if media_kind in ("images", "note")
        else media_kind,
        "is_ads": _is_ad_aweme(aweme),
        "desc": aweme.get("desc") or "",
        "author_raw": author,
        "statistics": stats,
        "music": music,
        "bgm_url": _aweme_bgm_url(aweme, is_image_post),
        "bgm_candidates": _aweme_bgm_candidates(aweme, is_image_post),
        "is_liked": bool((aweme.get("status") or {}).get("is_liked")) if isinstance(aweme.get("status"), dict) else False,
        "author": author.get("remark_name") or author.get("nickname") or "",  # v1.4.7 备注优先
        "remark_name": author.get("remark_name") or "",
        "original_nickname": author.get("nickname") or "",
        "display_name": author.get("remark_name")
        or author.get("nickname") or "",
        "sec_uid": author.get("sec_uid") or "",
        "cover": cover,
        "duration": (video.get("duration") or 0) // 1000
        if media_kind == "video" else 0,
        "create_time": aweme.get("create_time") or 0,
        "candidates": cands,
        "best": cands[0] if cands else None,
        "images": images,
        "image_count": len(images),
        "live_photos": live_photos,
        "live_photo_urls": live_urls,
        "has_live_photo": bool(live_urls),
        "is_image_post": is_image_post,
    }

def _find_aweme(obj):
    """在任意嵌套 JSON 里找带 video 的作品对象。"""
    if isinstance(obj, dict):
        if obj.get("aweme_id") and isinstance(obj.get("video"), dict):
            return obj
        for v in obj.values():
            r = _find_aweme(v)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_aweme(v)
            if r:
                return r
    return None

def fetch_detail_share_page(aweme_id):
    """分享页兜底：iesdouyin 分享页内嵌 _ROUTER_DATA，无需登录/签名。"""
    url = f"https://www.iesdouyin.com/share/video/{aweme_id}/"
    _, _, body = http_get(url, referer="https://www.iesdouyin.com/",
                          extra_headers={"User-Agent": MOBILE_UA})
    html = body.decode("utf-8", "ignore")
    for pat in (r"window\._ROUTER_DATA\s*=\s*(\{.*?\})\s*</script>",
                r'id="RENDER_DATA"[^>]*>(.*?)</script>'):
        m = re.search(pat, html, re.S)
        if not m:
            continue
        raw = urllib.parse.unquote(m.group(1))
        try:
            data = json.loads(raw)
        except Exception:
            continue
        aweme = _find_aweme(data)
        if aweme:
            return summarize(aweme)
    raise ValueError("分享页里没找到作品数据")

def fetch_detail(aweme_id, cookie):
    errors = []
    try:
        data = api_get("/aweme/v1/web/aweme/detail/", {"aweme_id": aweme_id},
                       cookie or anonymous_cookie())
        detail = data.get("aweme_detail")
        if detail:
            return summarize(detail)
        errors.append(f"详情接口 status_code={data.get('status_code')}")
    except Exception as e:
        errors.append(f"详情接口 {e}")
    try:
        return fetch_detail_share_page(aweme_id)
    except Exception as e:
        errors.append(f"分享页 {e}")
    raise ValueError("解析失败（" + "；".join(errors) + "）。"
                     "多半是被风控：到设置里粘贴登录 Cookie 再试，或换完整链接")

_feed_counter = [1]
_feed_counter_lock = threading.Lock()

def _feed_once(cookie, count):
    # refresh_index 必须递增，否则每批都回同样的几条（推荐慢/重复的根因之一）
    with _feed_counter_lock:
        _feed_counter[0] += 1
        idx = _feed_counter[0]
    data = api_get("/aweme/v1/web/tab/feed/",
                   {"count": count, "refresh_index": str(idx), "aweme_ids": "",
                    "insert_ids": "", "pull_type": "0"}, cookie or anonymous_cookie())
    return [a for a in data.get("aweme_list") or []
            if isinstance(a, dict) and a.get("aweme_id")]


def _feed_page(fetch_batches, want, max_refill=3):
    """推荐流凑满一页：首轮 fetch_batches(True)（可并发多批合并），
    过滤广告/直播/空壳并去重后不足 want，再逐批补拉
    fetch_batches(False)，最多补 max_refill 批防死循环/风控；
    补拉失败时已有条目照常返回，一条都没有才抛错。"""
    raw, seen = [], set()

    def absorb(items):
        for a in items or []:
            if not isinstance(a, dict):
                continue
            aid = str(a.get("aweme_id") or "")
            if not aid or aid in seen:
                continue
            seen.add(aid)
            if is_valid_aweme(a):
                raw.append(a)

    absorb(fetch_batches(True))
    refills = 0
    while len(raw) < want and refills < max_refill:
        refills += 1
        try:
            items = fetch_batches(False)
        except Exception:
            if raw:
                break
            raise
        if not items:
            break
        absorb(items)
    return raw[:want]


_feed_refreshing = set()


def _fetch_feed_fresh(cookie, count):
    return fetch_list("feed_fresh", cookie, "", "0", count)


def fetch_list(kind, cookie, sec_uid, cursor="0", count=20):
    """kind: liked 点赞 / collected 收藏 / feed 推荐"""
    count = max(1, min(int(count or 20), 50))
    if kind == "feed":
        # v1.4.7 缓存先出+后台预取下一批：骨架屏久的主因是每进
        # 推荐都现拉 3 批+补拉。有缓存秒回，后台刷新供下次。
        _fk = _ck("feed-page", count)
        _hit = _cache_get(_fk)
        if _hit is not None:
            if _fk not in _feed_refreshing:
                _feed_refreshing.add(_fk)
                def _bg_feed():
                    try:
                        _cache_put(_fk, _fetch_feed_fresh(cookie, count), 120)
                    except Exception:
                        pass
                    finally:
                        _feed_refreshing.discard(_fk)
                threading.Thread(target=_bg_feed, daemon=True).start()
            return _hit
        result = _fetch_feed_fresh(cookie, count)
        return _cache_put(_fk, result, 120)
    if kind == "feed_fresh":
        # tab/feed 单次只回几条：首轮并发拉 3 批去重，过滤无效条目后
        # 不足一页再逐批补拉（上限见 _feed_page），避免前端串行 loadMore
        want = count
        batches = 3 if want > 6 else 1

        def fetch_batches(first):
            n = batches if first else 1
            if n == 1:
                return _feed_once(cookie, want)
            merged = []
            from concurrent.futures import wait as _wait
            ex = ThreadPoolExecutor(max_workers=n)
            futs = [ex.submit(_feed_once, cookie, want) for _ in range(n)]
            done, _p = _wait(futs, timeout=2.5)  # 慢批不拖首屏
            for f in done:
                try:
                    merged.extend(f.result())
                except Exception:
                    pass
            ex.shutdown(wait=False, cancel_futures=True)
            if not merged:  # 全慢/全失败才等第一批结果透传错误
                merged = futs[0].result(timeout=15)
            return merged

        raw = _feed_page(fetch_batches, want)
        return {"items": [summarize(a) for a in raw],
                "cursor": "0", "has_more": True}
    if not sec_uid:
        raise ValueError("先在设置里填你的 sec_uid（主页链接 user/ 后面那串），或点「自动获取」")
    cache_key = _ck(kind, sec_uid, cursor, count)
    hit = _cache_get(cache_key)
    if hit is not None:
        return hit
    # 主页喜欢/收藏 tab：Referer 与 XHR 头对齐主页形状（见
    # _PROFILE_XHR_HEADERS 处 v1.3.3 444 说明），失败透传子接口名，
    # 前端只在该 tab 区域内提示、不整页弹错。
    try:
        if kind == "liked":
            data = api_get("/aweme/v1/web/aweme/favorite/",
                           {"sec_user_id": sec_uid, "max_cursor": str(cursor),
                            "min_cursor": "0", "count": str(count),
                            "whale_cut_token": "", "cut_version": "1",
                            "publish_video_strategy_type": "2",
                            "round_trip_time": "0"}, cookie,
                           referer=_profile_referer(sec_uid, "like"),
                           extra_headers=dict(_PROFILE_XHR_HEADERS))
        elif kind == "collected":
            # 收藏接口是 POST，cursor/count 在表单体里
            data = api_request("/aweme/v1/web/aweme/listcollection/",
                               {"publish_video_strategy_type": "2",
                                "version_code": "170400", "version_name": "17.4.0",
                                "round_trip_time": "0"},
                               cookie, method="POST",
                               data={"count": count, "cursor": cursor},
                               referer="https://www.douyin.com/user/self?showTab=favorite_collection",
                               extra_headers=dict(_PROFILE_XHR_HEADERS))
        else:
            raise ValueError("未知列表类型")
    except ValueError as e:
        if kind == "liked":
            raise _profile_api_error(
                "主页喜欢列表", "/aweme/v1/web/aweme/favorite/", e) from e
        if kind == "collected":
            raise _profile_api_error(
                "主页收藏列表", "/aweme/v1/web/aweme/listcollection/", e) from e
        raise
    _check_status(data, "主页喜欢列表" if kind == "liked" else "主页收藏列表")
    items = data.get("aweme_list") or []
    result = {"items": summarize_list(items),
              "cursor": str(data.get("max_cursor") or data.get("cursor") or "0"),
              "has_more": bool(data.get("has_more"))}
    return _cache_put(cache_key, result, 300)

def fetch_self(cookie):
    data = api_get("/aweme/v1/web/user/profile/self/", {}, cookie)
    user = data.get("user") or {}
    if not user.get("sec_uid"):
        raise ValueError("没拿到账号信息，Cookie 可能已失效，请重新登录抖音网页版后复制")
    return {"nickname": user.get("nickname"), "sec_uid": user.get("sec_uid"),
            "uid": str(user.get("uid") or ""),
            "unique_id": user.get("unique_id"),
            "avatar_thumb": _first_url(user.get("avatar_thumb")) if "_first_url" in globals() else ""}

# ---------- 多账号（原版 accounts/current_sec_uid 配置层） ----------
def _accounts(cfg):
    """返回账号列表；旧版单 Cookie 配置自动迁移为一个账号。"""
    accs = cfg.get("accounts") or []
    if not accs and cfg.get("cookie"):
        accs = [{"sec_uid": cfg.get("sec_uid", ""), "nickname": cfg.get("nickname", ""),
                 "avatar_thumb": cfg.get("avatar", ""), "unique_id": cfg.get("unique_id", ""),
                 "cookie": cfg["cookie"], "is_valid": True}]
        cfg["accounts"] = accs
        if not cfg.get("current_sec_uid"):
            cfg["current_sec_uid"] = cfg.get("sec_uid", "")
    return accs

def current_account(cfg):
    accs = _accounts(cfg)
    cur = cfg.get("current_sec_uid") or cfg.get("sec_uid") or ""
    for a in accs:
        if a.get("sec_uid") and a["sec_uid"] == cur:
            return a
    return accs[0] if accs else None

def current_cookie(cfg=None):
    cfg = cfg if cfg is not None else get_config()
    acc = current_account(cfg)
    if acc and acc.get("cookie"):
        return acc["cookie"]
    return cfg.get("cookie", "")

def current_sec_uid(cfg=None):
    cfg = cfg if cfg is not None else get_config()
    acc = current_account(cfg)
    return (acc or {}).get("sec_uid") or cfg.get("sec_uid", "")

def _sync_legacy(cfg):
    acc = current_account(cfg)
    if acc:
        cfg["cookie"] = acc.get("cookie", "")
        cfg["sec_uid"] = acc.get("sec_uid", "")
        cfg["nickname"] = acc.get("nickname", "")
        cfg["current_sec_uid"] = acc.get("sec_uid", "")
    return cfg

def upsert_account(cfg, cookie, me):
    accs = _accounts(cfg)
    sec = me.get("sec_uid", "")
    for a in accs:
        if a.get("sec_uid") == sec:
            a.update({"cookie": cookie, "nickname": me.get("nickname") or a.get("nickname", ""),
                      "avatar_thumb": me.get("avatar_thumb") or a.get("avatar_thumb", ""),
                      "unique_id": me.get("unique_id") or a.get("unique_id", ""),
                      "is_valid": True})
            break
    else:
        accs.append({"sec_uid": sec, "nickname": me.get("nickname") or "",
                     "avatar_thumb": me.get("avatar_thumb") or "",
                     "unique_id": me.get("unique_id") or "",
                     "cookie": cookie, "is_valid": True})
    cfg["accounts"] = accs
    cfg["current_sec_uid"] = sec
    return _sync_legacy(cfg)

def public_accounts(cfg):
    return [{"sec_uid": a.get("sec_uid", ""), "nickname": a.get("nickname", ""),
             "avatar_thumb": a.get("avatar_thumb", ""), "unique_id": a.get("unique_id", ""),
             "is_valid": bool(a.get("is_valid", True)),
             "ck_state": a.get("ck_state", ""),
             "ck_checked_at": a.get("ck_checked_at", 0),
             "cookie": a.get("cookie", "")} for a in _accounts(cfg)]

# ---------- CK 过期检测（v1.4.2） ----------
# 背景：左下角此前只看本地有没有账号记录，Cookie 过期仍显示已登录，
# 与自检「登录状态失败」矛盾。统一用 profile/self 轻量校验当前账号，
# 结果写回 is_valid/ck_state 并缓存：启动一次、进设置/自检走缓存、
# 手动刷新才强制重查，避免频繁打接口触发风控。
_ACCOUNT_STATUS_TTL = 300       # valid/expired/logged_out 缓存 5 分钟
_ACCOUNT_STATUS_UNKNOWN_TTL = 30  # 网络/风控无法确认时短缓存
_EXPIRED_MARKERS = ("没拿到账号信息", "Cookie 可能已失效", "status_code=8",
                    "用户未登录", "请先登录", "登录已过期", "sessionid")


def _account_status_result(cfg, state, message, me=None, cached=False):
    acc = current_account(cfg) or {}
    return {
        "success": True,
        "state": state,  # valid | expired | logged_out | unknown
        "valid": state == "valid",
        "expired": state == "expired",
        "need_login": state in ("expired", "logged_out"),
        "need_verify": state == "unknown",
        "message": message,
        "nickname": (me or {}).get("nickname") or acc.get("nickname", ""),
        "user_name": (me or {}).get("nickname") or acc.get("nickname", "") or None,
        "unique_id": (me or {}).get("unique_id") or acc.get("unique_id", ""),
        "user_id": (me or {}).get("unique_id") or acc.get("unique_id", "") or None,
        "sec_uid": (me or {}).get("sec_uid") or acc.get("sec_uid", ""),
        "avatar_thumb": (me or {}).get("avatar_thumb") or acc.get("avatar_thumb", ""),
        "accounts": public_accounts(cfg),
        "current_sec_uid": current_sec_uid(cfg),
        "checked_at": int(time.time()),
        "cached": cached,
    }


def _clear_account_status_cache():
    with _account_status_lock:
        _account_status_cache.clear()


def account_status(force=False):
    """校验当前账号 Cookie 有效性（带缓存）。三处状态统一数据源：
    左下角、设置账号管理、自检登录项都以本结果为准。"""
    with _account_status_lock:
        cfg = get_config()
        acc = current_account(cfg)
        cookie = current_cookie(cfg)
        if not acc or not cookie or "sessionid" not in parse_cookie(cookie):
            return _account_status_result(
                cfg, "logged_out", "尚未登录，请先扫码登录抖音账号")
        key = hashlib.sha256(cookie.encode()).hexdigest()
        if not force:
            hit = _account_status_cache.get(key)
            if hit and hit[0] > time.time():
                # 账号列表可能已变（退出/切换），用最新 cfg 重组外壳，
                # 但校验结论沿用缓存，不再打上游接口。
                cached = dict(hit[1])
                fresh = _account_status_result(
                    cfg, cached["state"], cached["message"], cached=True)
                fresh["checked_at"] = cached.get("checked_at", fresh["checked_at"])
                return fresh
        try:
            me = fetch_self(cookie)
        except Exception as e:  # noqa: BLE001 - 分类后透传人话原因
            msg = str(e)
            if any(m in msg for m in _EXPIRED_MARKERS):
                state, ttl = "expired", _ACCOUNT_STATUS_TTL
                message = "登录已过期，点击重新扫码"
                if acc.get("is_valid") is not False or acc.get("ck_state") != state:
                    acc["is_valid"] = False
                    acc["ck_state"] = state
                    acc["ck_checked_at"] = int(time.time())
                    save_json(CONFIG_FILE, cfg)
            else:
                # 网络抖动/风控拦截无法确认过期，不误报红点
                state, ttl = "unknown", _ACCOUNT_STATUS_UNKNOWN_TTL
                message = f"登录状态暂时无法确认：{msg}"
            result = _account_status_result(cfg, state, message)
        else:
            state, ttl = "valid", _ACCOUNT_STATUS_TTL
            changed = (acc.get("is_valid") is not True
                       or acc.get("ck_state") != state
                       or acc.get("nickname") != (me.get("nickname") or acc.get("nickname")))
            cfg = upsert_account(cfg, cookie, me)
            acc = current_account(cfg)
            if acc is not None:
                acc["ck_state"] = state
                acc["ck_checked_at"] = int(time.time())
            if changed:
                save_json(CONFIG_FILE, cfg)
            result = _account_status_result(cfg, state, "登录有效", me=me)
        _account_status_cache.clear()
        _account_status_cache[key] = (time.time() + ttl, result)
        return result


# ---------- P0 内容接口（搜索/主页/评论/合集） ----------
def user_info(raw):
    raw = raw or {}
    a = author_info(raw)
    return {**a, "avatar_larger": _first_url(raw.get("avatar_larger")) or a["avatar_medium"],
            "total_favorited": raw.get("total_favorited") or 0,
            "short_id": str(raw.get("short_id") or "")}

def _check_status(data, what):
    if isinstance(data, dict) and data.get("status_code") not in (0, None):
        raise ValueError(f"{what}失败 status_code={data.get('status_code')}"
                         f" {data.get('status_msg') or ''}（可能被风控或 Cookie 失效）")
    return data

# ---------- 搜索人机验证（v1.3.4） ----------
# Gao 自检 v1.3.3：搜索参数已对，但 search_nil_type=verify_check 被
# 抖音人机验证拦下。处理：结构化 need_verify 给前端弹「打开验证窗口」
# （桌面版 pywebview 打开抖音搜索页、注入登录态，用户完成滑块后自动
# 重试）；同时搜索降频+验证冷却，避免连续重试风暴加重风控。
class SearchVerifyRequired(ValueError):
    """搜索被 verify_check 拦下：need_verify/verify_url 供前端开验证窗。"""
    need_verify = True
    error_kind = "verify_check"

    def __init__(self, message, keyword="", search_type="general"):
        try:
            message = f"{message}（{verify_diag_text()}；{webview_diag_text()}）"
        except Exception:
            pass
        super().__init__(message)
        self.keyword = keyword or ""
        self.search_type = search_type or "general"
        self.verify_url = search_verify_url(self.keyword, self.search_type)


def search_verify_url(keyword, search_type="general"):
    """抖音网页搜索页地址：在该页完成人机验证后搜索接口恢复。"""
    kw = urllib.parse.quote(str(keyword or "").strip() or "抖音")
    t = search_type if search_type in ("user", "video", "general") else "general"
    return f"https://www.douyin.com/search/{kw}?type={t}"


_SEARCH_MIN_INTERVAL = 1.0     # 两次上游搜索请求最小间隔（秒）
_SEARCH_VERIFY_COOLDOWN = 20.0  # verify_check 后冷却，避免重试风暴
_search_throttle_lock = threading.Lock()
_search_last_at = 0.0
_search_verify_until = 0.0


def mark_search_verify():
    global _search_verify_until
    with _search_throttle_lock:
        _search_verify_until = time.monotonic() + _SEARCH_VERIFY_COOLDOWN


def clear_search_verify_cooldown():
    """用户完成验证后调用：解除冷却，允许立即重试搜索。"""
    global _search_verify_until
    with _search_throttle_lock:
        _search_verify_until = 0.0
    return True


# v1.4.3 诊断：最近一次验证票据回写状态（只记键名，脱敏）。
# Gao v1.4.2 实测网页验证后仍被拦，且无从判断收获/合并是否真执行，
# 搜索失败提示必须带上这段。
_last_verify_diag = {"harvested_keys": [], "changed_keys": [],
                     "source": "尚未回写", "at": 0}


def verify_diag_text():
    d = _last_verify_diag
    keys = set(d.get("harvested_keys") or [])
    core = [k for k in ("UIFID", "UIFID_TEMP", "s_v_web_id", "ttwid",
                        "msToken", "sessionid") if k in keys]
    return (f"票据回写[{d.get('source')}]：收获{len(keys)}键"
            f"（关键键{','.join(core) or '无'}），"
            f"更新{len(d.get('changed_keys') or [])}键")


# v1.4.3 WebView 同源搜索通道：桌面版注册回调，后端搜索被
# verify_check 拦时改在抖音页面上下文里 fetch（页面 secsdk 自动补
# a_bogus/msToken/x-secsdk-web-signature/webid 等动态签名——这正是
# 验证窗内能搜、后端裸请求不能搜的差别，光合并 Cookie 票据补不齐）。
_webview_search_fn = None
_webview_search_lock = threading.Lock()
_last_webview_diag = "同源通道尚未调用"  # v1.4.4：断在哪步必须可见


def webview_available():
    return _webview_search_fn is not None


def webview_diag_text():
    return f"同源通道[{_last_webview_diag}]"


_webview_prewarm_fn = None


def register_webview_search(fn, prewarm=None):
    global _webview_search_fn, _webview_prewarm_fn
    _webview_search_fn = fn
    _webview_prewarm_fn = prewarm


def prewarm_webview_search():
    """v1.4.10 自检/启动预热同源窗口：冷建窗+注入刷新最长 50 秒，
    曾拖爆自检搜索 35 秒上限；预热后搜索只剩 fetch 本身。"""
    global _last_webview_diag
    fn = _webview_prewarm_fn
    if fn is None:
        _last_webview_diag = "预热不可用（非桌面版）"
        return _last_webview_diag
    if not _webview_search_lock.acquire(timeout=5):
        return "预热跳过（同源通道忙，窗口应已热）"
    try:
        diag = str(fn() or "")
        _last_webview_diag = f"预热 {diag}"
        return _last_webview_diag
    except Exception as e:
        _last_webview_diag = f"预热异常 {type(e).__name__}: {e}"
        return _last_webview_diag
    finally:
        _webview_search_lock.release()


def webview_search(path, params, keyword=""):
    """经 WebView 同源 fetch 搜索。成功返回响应 dict；失败返回 None
    并把断点写入 _last_webview_diag（未注册/忙/异常/2483未登录/
    verify_check/空结果），错误提示必须带上，不再静默吞。"""
    global _last_webview_diag
    fn = _webview_search_fn
    if fn is None:
        _last_webview_diag = "未注册（非桌面版或桌面通道未启动）"
        return None
    if not _webview_search_lock.acquire(timeout=60):
        _last_webview_diag = "忙（上一次同源搜索未结束）"
        return None
    try:
        data = fn(path, dict(params), keyword)
        if not isinstance(data, dict):
            _last_webview_diag = f"返回非对象 {type(data).__name__}"
            return None
        diag = str(data.pop("__dc_diag", "") or "")
        if set(data) <= {"__dc_diag"} or not data:
            _last_webview_diag = diag or "无响应数据"
            return None
        detail = _search_nil_detail(data)
        if data.get("status_code") not in (0, None):
            _last_webview_diag = f"接口拒绝 {detail}（{diag}）"
            return None
        if _search_is_antispam(detail):
            _last_webview_diag = f"同源也被拦 {detail}（{diag}）"
            return None
        _last_webview_diag = f"成功 {detail}（{diag}）"
        return data
    except Exception as e:
        _last_webview_diag = f"异常 {type(e).__name__}: {e}"
        return None
    finally:
        _webview_search_lock.release()


# 验证窗口收获的身份票据键：验证通过后抖音在 WebView 里刷新这些
# Cookie，后端若继续用旧 Cookie 请求，搜索仍被 verify_check 拦
# （Gao 实测：验证窗内能出结果，关窗重试仍无结果的根因）。
_VERIFY_IDENTITY_KEYS = {
    "UIFID", "UIFID_TEMP", "s_v_web_id", "ttwid", "msToken",
    "passport_csrf_token", "passport_csrf_token_default",
    "__ac_nonce", "__ac_signature", "__ac_referer",
    "bd_ticket_guard_client_data", "bd_ticket_guard_ree_public_key",
    "bd_ticket_guard_client_web_domain", "odin_tt", "tt_chain_token",
    "sessionid_ss", "sid_guard", "uid_tt", "uid_tt_ss", "sid_tt",
    "sso_uid_tt", "sso_uid_tt_ss", "toutiao_sso_user",
    "toutiao_sso_user_ss", "is_staff_user", "has_biz_token",
    "biz_token", "store-region", "store-region-src",
}


def merge_verify_cookies(cookie_str):
    """把验证窗口收获的 Cookie 合并进当前账号并清搜索缓存/冷却。

    sessionid 只在与已保存一致（或本地缺失）时更新，防止验证窗
    登录了别的账号把当前账号顶掉；身份票据键无条件以新值为准。
    返回合并的键数。"""
    incoming = parse_cookie(cookie_str or "")
    _last_verify_diag.update(
        harvested_keys=sorted(incoming), changed_keys=[],
        source="验证窗回写" if incoming else "空回写（外部浏览器验证或收获失败）",
        at=int(time.time()))
    if not incoming:
        clear_search_verify_cooldown()
        return 0
    cfg = get_config()
    acc = current_account(cfg)
    merged = parse_cookie(current_cookie(cfg))
    same_session = (not merged.get("sessionid")
                    or not incoming.get("sessionid")
                    or merged.get("sessionid") == incoming.get("sessionid"))
    changed = 0
    changed_keys = []
    for key, value in incoming.items():
        if not value:
            continue
        if key == "sessionid" and not same_session:
            continue
        if key in _VERIFY_IDENTITY_KEYS or same_session:
            if merged.get(key) != value:
                merged[key] = value
                changed += 1
                changed_keys.append(key)
    if changed:
        new_cookie = "; ".join(f"{k}={v}" for k, v in merged.items())
        if acc is not None:
            acc["cookie"] = new_cookie
            acc["is_valid"] = True
            acc["ck_state"] = "valid"
        cfg["cookie"] = new_cookie
        _sync_legacy(cfg)
        save_json(CONFIG_FILE, cfg)
        _clear_account_status_cache()
    _last_verify_diag["changed_keys"] = sorted(changed_keys)
    with _cache_lock:
        _resp_cache.clear()
    clear_search_verify_cooldown()
    return changed


def search_gate(keyword="", search_type="general"):
    """上游搜索请求前降频：冷却期内直接抛 need_verify 不打接口；
    否则保证与上次搜索至少间隔 _SEARCH_MIN_INTERVAL 秒。"""
    global _search_last_at
    while True:
        with _search_throttle_lock:
            now = time.monotonic()
            if now < _search_verify_until:
                wait = _search_verify_until - now
                raise SearchVerifyRequired(
                    "搜索被抖音人机验证拦下（verify_check），"
                    f"请点「打开验证窗口」完成一次验证后再搜"
                    f"（冷却中，约 {max(1, int(wait + 0.5))} 秒内别连续重试）",
                    keyword, search_type)
            gap = _search_last_at + _SEARCH_MIN_INTERVAL - now
            if gap <= 0:
                _search_last_at = now
                return
        time.sleep(min(gap, 0.5))


def _search_identity(cookie):
    """搜索接口的身份参数（对照 DouYin_Spider 搜索实现核对的协议事实，
    自写实现）：uifid 取 UIFID_TEMP/UIFID Cookie 且要同时放请求头，
    verifyFp/fp 取 s_v_web_id。缺了搜索接口会静默返回空列表，
    这是旧版「主搜索接口未返回用户」的根因之一。
    webid 本地 Cookie 里没有（在页面里），拿不到就不编造。"""
    cookies = parse_cookie(cookie)
    uifid = ""
    for key in ("UIFID_TEMP", "UIFID"):
        if str(cookies.get(key) or "").strip():
            uifid = str(cookies[key]).strip()
            break
    params, headers = {}, {}
    if uifid:
        params["uifid"] = uifid
        headers["uifid"] = uifid
    fp = str(cookies.get("s_v_web_id") or "").strip()
    if fp:
        params["verifyFp"] = fp
        params["fp"] = fp
    return params, headers

def _search_nil_detail(data):
    """从搜索响应提取「为什么为空」的真实原因，不笼统报错：
    status_code/status_msg、search_nil_info.search_nil_type、
    结果容器是否存在及条数、has_more。"""
    if not isinstance(data, dict):
        return f"响应不是对象（{type(data).__name__}）"
    parts = [f"status_code={data.get('status_code')}"]
    msg = str(data.get("status_msg") or "").strip()
    if msg:
        parts.append(msg)
    nil = data.get("search_nil_info")
    if isinstance(nil, dict) and nil:
        nil_type = (nil.get("search_nil_type") or nil.get("nil_type")
                    or nil.get("type") or "")
        if nil_type:
            parts.append(f"search_nil_type={nil_type}")
        elif nil.get("is_nil") or nil.get("text_type") is not None:
            parts.append(f"search_nil_info={ {k: nil.get(k) for k in ('is_nil', 'text_type') if k in nil} }")
    elif nil:
        parts.append(f"search_nil_info={nil}")
    for key in ("user_list", "data", "aweme_list"):
        if key in data:
            v = data.get(key)
            parts.append(f"{key}={len(v) if isinstance(v, (list, dict)) else v}条"
                         if isinstance(v, (list, dict)) else f"{key}={v}")
    if "has_more" in data:
        parts.append(f"has_more={data.get('has_more')}")
    return "，".join(parts)

def _search_is_antispam(data_or_text):
    text = (data_or_text if isinstance(data_or_text, str)
            else _search_nil_detail(data_or_text))
    low = text.lower()
    return any(k in low for k in ("antispam", "verify_check", "verifycheck",
                                  "captcha", "风控", "人机", "验证码"))

def _extract_search_users(data):
    """兼容多种搜索响应结构（对照 DouYin_Spider 形态）：
    - discover/search 用户频道：顶层 user_list:[{user_info:{...}}]
    - general/search/single 综合频道：data:[{user_list:[{user_info}]}, ...]
      或 data:[{type:.., user_info:{...}}]
    - data:{user_list:[...]} / search_user_list / users 变体
    先按已知容器结构化提取，提不到再全树兜底找 user_list。"""
    users, seen = [], set()
    def add(info):
        if isinstance(info, dict) and info.get("sec_uid") \
                and info["sec_uid"] not in seen:
            seen.add(info["sec_uid"])
            users.append(user_info(info))
    def add_list(v):
        if isinstance(v, list):
            for entry in v:
                if isinstance(entry, dict):
                    add(entry.get("user_info") or entry.get("user") or entry)
    if isinstance(data, dict):
        for key in ("user_list", "search_user_list", "users"):
            add_list(data.get(key))
        inner = data.get("data")
        if isinstance(inner, dict):
            for key in ("user_list", "search_user_list", "users"):
                add_list(inner.get(key))
        elif isinstance(inner, list):
            for card in inner:
                if not isinstance(card, dict):
                    continue
                for key in ("user_list", "search_user_list", "users"):
                    add_list(card.get(key))
                if isinstance(card.get("user_info"), dict):
                    add(card["user_info"])
    if users:
        return users
    def walk(obj):
        if isinstance(obj, dict):
            for key in ("user_list", "search_user_list", "users"):
                add_list(obj.get(key))
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)
    walk(data)
    return users

def _search_user_params(keyword, cookie):
    """用户频道参数：discover/search + aweme_user_web（网页版用户 tab
    的现行接口；general/search/single 只认 aweme_general 综合频道，
    拿它查 aweme_user_web 会 status_code=0 但不返回用户）。
    list_type=single（multi 是旧写法，同样静默空结果）、count=25、
    from_group_id/disable_rs/pc_search_top_1_params 浏览器都发。"""
    params = {"keyword": keyword, "search_channel": "aweme_user_web",
              "search_source": "normal_search", "query_correct_type": "1",
              "is_filter_search": "0", "from_group_id": "",
              "disable_rs": "0", "offset": "0", "count": "25",
              "need_filter_settings": "1", "list_type": "single",
              "pc_search_top_1_params": '{"enable_ai_search_top_1":1}',
              "version_code": "170400", "version_name": "17.4.0",
              "round_trip_time": "50"}
    identity, headers = _search_identity(cookie)
    params.update(identity)
    return params, headers

def _search_general_params(keyword, cookie):
    """综合频道参数（兜底找用户卡片）：general/search/single +
    aweme_general，筛选条件走 filter_selected JSON，版本 190600/19.6.0
    与主站通用版本不同。"""
    params = {"keyword": keyword, "search_channel": "aweme_general",
              "enable_history": "1",
              "filter_selected": ('{"sort_type":"0","publish_time":"0",'
                                  '"filter_duration":"","search_range":"",'
                                  '"content_type":""}'),
              "search_source": "tab_search", "query_correct_type": "1",
              "is_filter_search": "0", "from_group_id": "",
              "disable_rs": "0", "offset": "0", "count": "15",
              "need_filter_settings": "1", "list_type": "single",
              "pc_search_top_1_params": '{"enable_ai_search_top_1":1}',
              "search_id": "", "version_code": "190600",
              "version_name": "19.6.0", "round_trip_time": "0"}
    identity, headers = _search_identity(cookie)
    params.update(identity)
    return params, headers


def _search_user_sort_key(keyword):
    def key(u):
        if keyword in (u.get("unique_id"), u.get("short_id"),
                       u.get("nickname")):
            return 0
        if keyword and keyword in (u.get("nickname") or ""):
            return 1
        return 2
    return key

def fetch_search_user(keyword, cookie):
    keyword = (keyword or "").strip()
    if not keyword:
        raise ValueError("请输入搜索关键词")
    cache_key = _ck("search", keyword, bool(cookie and "sessionid" in cookie))
    hit = _cache_get(cache_key)
    if hit is not None:
        return hit
    referer = ("https://www.douyin.com/search/" +
               urllib.parse.quote(keyword) + "?type=user")
    errors = []
    params, headers = _search_user_params(keyword, cookie)
    # v1.4.4 桌面优先同源：后端裸请求在 Gao 机器上必被 verify_check，
    # 先走已注入登录态的 WebView 同源 fetch，失败再后端兜底+诊断
    _wv_tried = False
    if webview_available():
        _wv_tried = True
        wv = webview_search(
            "/aweme/v1/web/discover/search/",
            {**_base_params(cookie), **params}, keyword)
        if wv is not None:
            wusers = _extract_search_users(wv)
            if wusers:
                clear_search_verify_cooldown()
                wusers.sort(key=_search_user_sort_key(keyword))
                return _cache_put(cache_key, wusers, 120)
            errors.append(f"同源返回0位用户（{_search_nil_detail(wv)}）")
    # 主接口 discover/search 用户频道（对照 DouYin_Spider search_user）
    try:
        search_gate(keyword, "user")
        data = api_get("/aweme/v1/web/discover/search/", params, cookie,
                       referer=referer, extra_headers=headers or None)
        if isinstance(data, dict) and data.get("status_code") not in (0, None):
            raise ValueError(f"用户搜索接口 {_search_nil_detail(data)}")
        users = _extract_search_users(data)
        if users:
            # 抖音号/昵称精确命中排最前
            users.sort(key=_search_user_sort_key(keyword))
            return _cache_put(cache_key, users, 120)
        detail = _search_nil_detail(data)
        if _search_is_antispam(detail):
            # v1.4.3：先走 WebView 同源 fetch（页面 secsdk 动态签名，
            # 验证窗内能搜就是这条链），成功直接出结果，不再让用户
            # 反复验证；失败才抛 need_verify 开验证窗口。
            wv = None if _wv_tried else webview_search(
                "/aweme/v1/web/discover/search/",
                {**_base_params(cookie), **params}, keyword)
            if wv is not None:
                wusers = _extract_search_users(wv)
                if wusers:
                    clear_search_verify_cooldown()
                    wusers.sort(key=_search_user_sort_key(keyword))
                    return _cache_put(cache_key, wusers, 120)
            mark_search_verify()
            raise SearchVerifyRequired(
                "搜索被抖音人机验证拦下（verify_check）："
                f"用户搜索接口返回 0 位用户（{detail}）。"
                "点「打开验证窗口」完成一次验证后会自动重试",
                keyword, "user")
        errors.append(f"用户搜索接口返回 0 位用户（{detail}）")
    except SearchVerifyRequired:
        # 冷却期被 gate 拦下时也试 WebView 同源通道
        wv = None if _wv_tried else webview_search(
            "/aweme/v1/web/discover/search/",
            {**_base_params(cookie), **params}, keyword)
        if wv is not None:
            wusers = _extract_search_users(wv)
            if wusers:
                clear_search_verify_cooldown()
                wusers.sort(key=_search_user_sort_key(keyword))
                return _cache_put(cache_key, wusers, 120)
        raise
    except Exception as e:
        if "请先登录" in str(e) or "status_code=2483" in str(e):
            raise ValueError("搜索需要登录：请先在设置里扫码登录抖音账号再搜索"
                             f"（{e}）")
        errors.append(str(e))
    # 兜底 general/search/single 综合频道（结果里可能带用户卡片）
    try:
        import uuid as _uuid
        search_gate(keyword, "user")
        params, headers = _search_general_params(keyword, cookie)
        data = api_get("/aweme/v1/web/general/search/single/", params, cookie,
                       referer=("https://www.douyin.com/search/" +
                                urllib.parse.quote(keyword) +
                                f"?aid={_uuid.uuid4()}&type=general"),
                       extra_headers=headers or None)
        if isinstance(data, dict) and data.get("status_code") not in (0, None):
            errors.append(f"综合搜索接口 {_search_nil_detail(data)}")
        else:
            users = _extract_search_users(data)
            if users:
                users.sort(key=_search_user_sort_key(keyword))
                return _cache_put(cache_key, users, 120)
            errors.append(
                f"综合搜索接口也未返回用户（{_search_nil_detail(data)}）")
    except Exception as e:
        errors.append(str(e))
    # 明确区分「没搜到 / 被风控 / 需要登录」，透传真实原因
    joined = "；".join(errors)
    if "请先登录" in joined or "status_code=2483" in joined:
        raise ValueError("搜索需要登录：请先在设置里扫码登录抖音账号再搜索"
                         f"（{joined}）")
    if _search_is_antispam(joined):
        mark_search_verify()
        raise SearchVerifyRequired(
            f"搜索被抖音人机验证拦下（verify_check：{joined}）。"
            "点「打开验证窗口」完成一次验证后会自动重试",
            keyword, "user")
    raise ValueError(f"未搜到相关用户（{joined}）。"
                     "关键词没问题的话多半是接口参数/解析失效，"
                     "复制自检报告发给维护者")

def fetch_liked_authors(cookie, sec_uid, max_pages=10):
    """点赞作者：聚合点赞视频去重作者（原版无独立接口证据，走聚合），
    带点赞作品数，按点赞数排序。结果缓存 5 分钟。"""
    if not cookie or "sessionid" not in cookie:
        raise ValueError("点赞作者需要登录 Cookie，请先在设置里扫码登录")
    if not sec_uid:
        raise ValueError("先在设置里填你的 sec_uid，或点「自动获取」")
    cache_key = _ck("liked-authors", sec_uid)
    hit = _cache_get(cache_key)
    if hit is not None:
        return hit
    authors, cursor = {}, "0"
    for _ in range(max_pages):
        page = fetch_list("liked", cookie, sec_uid, cursor, 20)
        for item in page["items"]:
            raw = item.get("author_raw") or {}
            sec = raw.get("sec_uid") or item.get("sec_uid") or ""
            if not sec:
                continue
            if sec not in authors:
                info = user_info(raw)
                info["liked_video_count"] = 0
                authors[sec] = info
            authors[sec]["liked_video_count"] += 1
        if not page["has_more"] or page["cursor"] in ("0", cursor):
            break
        cursor = page["cursor"]
    result = sorted(authors.values(),
                    key=lambda a: a["liked_video_count"], reverse=True)
    return _cache_put(cache_key, result, 300)

# 主页子接口（资料/作品/喜欢/收藏）共用的浏览器 XHR 头与 Referer。
# v1.3.3 修复主页 HTTP 444：此前作品列表等子接口用默认 Referer
# （?recommend=1 推荐页）且缺 sec-ch-ua/sec-fetch-* 头、缺
# from_user_page 参数，与浏览器在主页发出的请求形状不一致，被风控
# 直接以 444 拒绝（资料接口宽容所以顶部正常、只有作品列表弹错）。
# 参数/头形状对照成熟项目 cv-cat/DouYin_Spider 的用户作品/资料/喜欢
# 接口协议事实自写（该项目无许可证，只参考协议事实、不抄代码）。
_PROFILE_XHR_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "sec-ch-ua": '"Chromium";v="139", "Google Chrome";v="139", "Not-A.Brand";v="99"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "priority": "u=1, i",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
}

def _profile_referer(sec_uid, tab=""):
    url = "https://www.douyin.com/user/" + urllib.parse.quote(
        str(sec_uid or ""), safe="")
    return url + (f"?showTab={tab}" if tab else "")

def _profile_api_error(what, path, exc):
    """子接口失败透传具体名称+路径，前端据此只降级对应区域。"""
    msg = str(exc or "").strip() or type(exc).__name__
    if path in msg:
        return ValueError(msg)
    return ValueError(f"{what}加载失败（{path}）：{msg}")

def _user_works_params(sec_uid, cursor="0", count=20, own_sec_uid=""):
    """aweme/post 参数形状：值全为字符串；need_time_list 只在第一页
    为 1；from_user_page 自己主页 0 / 他人主页 1（浏览器实录形状，
    此前整项缺失）；count 钳到浏览器一页的量级。locate_item_id
    浏览器不发（只有 locate_query=false），不编造。"""
    cursor = str(cursor if cursor not in (None, "") else "0")
    try:
        count = int(count or 18)
    except (TypeError, ValueError):
        count = 18
    count = max(1, min(count, 20))
    return {"sec_user_id": str(sec_uid), "max_cursor": cursor,
            "locate_query": "false", "show_live_replay_strategy": "1",
            "need_time_list": "1" if cursor == "0" else "0",
            "time_list_query": "0",
            "whale_cut_token": "", "cut_version": "1",
            "count": str(count),
            "publish_video_strategy_type": "2",
            "from_user_page": "0" if own_sec_uid
            and str(own_sec_uid) == str(sec_uid) else "1",
            "round_trip_time": "0"}

def fetch_user_detail(sec_uid, cookie):
    if not sec_uid:
        raise ValueError("缺少 sec_uid")
    cache_key = _ck("user-detail", sec_uid)
    hit = _cache_get(cache_key)
    if hit is not None:
        return hit
    try:
        data = api_get("/aweme/v1/web/user/profile/other/",
                       {"sec_user_id": sec_uid,
                        "publish_video_strategy_type": "2",
                        "source": "channel_pc_web",
                        "personal_center_strategy": "1",
                        "profile_other_record_enable": "1",
                        "land_to": "1", "round_trip_time": "0"}, cookie,
                       referer=_profile_referer(sec_uid),
                       extra_headers=dict(_PROFILE_XHR_HEADERS))
    except Exception as e:
        raise _profile_api_error(
            "用户主页资料", "/aweme/v1/web/user/profile/other/", e) from e
    _check_status(data, "用户主页资料")
    user = data.get("user") or {}
    if not user.get("sec_uid"):
        raise ValueError("用户主页资料加载失败"
                         "（/aweme/v1/web/user/profile/other/）："
                         "没拿到用户资料，可能被风控或用户不存在")
    return _cache_put(cache_key, user_info(user), 300)

# 主页作品 aweme/post 降频+重试（v1.4.0）：444 多为短时高频/请求
# 形状被风控。全局最小间隔把并发聚合（关注动态一次拉多位作者）
# 也摊开；444/429/403 时退避后换备用参数组合重试，最多 3 次尝试，
# 全部失败才抛错（概览层已隔离 works_error，不拖垮其他数据）。
# 间隔/退避做成模块变量，测试可置 0。
_PROFILE_MIN_INTERVAL = 0.12  # v1.4.4: 0.35 串行化 200 作者=70秒
_PROFILE_RETRY_DELAYS = (1.5, 4.0)  # v1.4.7 444退避拉长
_user_videos_stale = {}
_user_videos_refreshing = set()  # (sec,cursor,count)->上次成功结果，444兜底
_profile_gate_lock = threading.Lock()
_profile_last_at = [0.0]


def _profile_gate():
    """aweme/post 全局降频：预约出发槽位后锁外等待，不把并发
    聚合串行化（v1.4.4：旧实现锁内 sleep，200 作者至少 70 秒）。"""
    with _profile_gate_lock:
        now = time.monotonic()
        slot = max(now, _profile_last_at[0] + _PROFILE_MIN_INTERVAL)
        _profile_last_at[0] = slot
    wait = slot - time.monotonic()
    if wait > 0:
        time.sleep(wait)


def _user_works_param_variants(sec_uid, cursor, count, own_sec_uid=""):
    """aweme/post 参数组合（按序尝试）：
    1. 浏览器主页形状（_user_works_params）；
    2. 去时间线/直播回放策略、页大小收小（风控对大页更敏感）；
    3. 最小参数集（只留 sec_user_id/max_cursor/count/from_user_page）。
    游标语义不变：max_cursor 原样传，返回 cursor 以响应为准。"""
    base = _user_works_params(sec_uid, cursor, count, own_sec_uid)
    alt = dict(base, need_time_list="0", time_list_query="0",
               show_live_replay_strategy="0",
               count=str(max(1, min(int(base["count"]), 10))))
    minimal = {"sec_user_id": str(sec_uid),
               "max_cursor": base["max_cursor"],
               "count": base["count"],
               "from_user_page": base["from_user_page"],
               "publish_video_strategy_type": "2",
               "round_trip_time": "0"}
    return [base, alt, minimal]


def _is_profile_retryable(exc):
    msg = str(exc or "")
    return any(k in msg for k in ("444", "429", "403", "频繁",
                                  "too many", "Too Many"))


def fetch_user_videos(sec_uid, cookie, cursor="0", count=20, _force=False, prefer_webview=False):
    if not sec_uid:
        raise ValueError("缺少 sec_uid")
    cache_key = _ck("user-videos", sec_uid, cursor, count)
    hit = _cache_get(cache_key)
    if hit is not None and not _force:
        return hit
    # v1.4.7 stale-while-revalidate：有上次成功数据先秒回首屏，
    # 后台刷新补新（主页概览/他人主页骨架屏久、444 整块报错根因）
    stale = _user_videos_stale.get(cache_key)
    if stale is not None and not _force:
        if cache_key not in _user_videos_refreshing:
            _user_videos_refreshing.add(cache_key)
            def _bg():
                try:
                    fetch_user_videos(sec_uid, cookie, cursor, count,
                                      _force=True,
                                      prefer_webview=prefer_webview)
                except Exception:
                    pass
                finally:
                    _user_videos_refreshing.discard(cache_key)
            threading.Thread(target=_bg, daemon=True).start()
        return {**stale, "stale": True}
    try:
        own_sec_uid = current_sec_uid(get_config())
    except Exception:
        own_sec_uid = ""
    variants = _user_works_param_variants(sec_uid, cursor, count,
                                          own_sec_uid)
    def _via_webview():
        """v1.4.10 同源 fetch 绕 444：页面 secsdk 签名+已登录窗口，
        后端裸请求被风控时主页作品仍可出。"""
        if not webview_available():
            return None
        data = webview_search("/aweme/v1/web/aweme/post/",
                              {**_base_params(cookie), **variants[0]})
        if not data or data.get("status_code") not in (0, None):
            return None
        items = summarize_list(data.get("aweme_list"))
        if not items:
            # 空列表不算成功：风控/参数形状不对时同源接口常回
            # status_code=0 + 空 aweme_list，旧实现把首屏空列表
            # 当成功缓存 300 秒且永不回退后端请求，主页作品
            # 整块空白。回退 api_get 变体；真没作品的账号由
            # api_get 路径回空列表（那才是可信的空）。
            return None
        result = {"items": items,
                  "cursor": str(data.get("max_cursor") or "0"),
                  "has_more": bool(data.get("has_more")),
                  "retry_count": 0, "via_webview": True}
        _user_videos_stale[cache_key] = result
        return _cache_put(cache_key, result, 300)
    if prefer_webview:
        hit_wv = _via_webview()
        if hit_wv is not None:
            return hit_wv
    last_error = None
    for attempt, params in enumerate(variants):
        if attempt:
            delay = _PROFILE_RETRY_DELAYS[
                min(attempt - 1, len(_PROFILE_RETRY_DELAYS) - 1)] \
                if _PROFILE_RETRY_DELAYS else 0
            if delay:
                time.sleep(delay)
        _profile_gate()
        try:
            data = api_get("/aweme/v1/web/aweme/post/", params, cookie,
                           referer=_profile_referer(sec_uid),
                           extra_headers=dict(_PROFILE_XHR_HEADERS))
            _check_status(data, "主页作品列表")
        except Exception as e:
            last_error = e
            # 只对风控类错误换参数重试；登录失效/参数错误重试无意义
            if attempt + 1 < len(variants) and _is_profile_retryable(e):
                continue
            break
        items = summarize_list(data.get("aweme_list"))
        result = {"items": items,
                  "cursor": str(data.get("max_cursor") or "0"),
                  "has_more": bool(data.get("has_more")),
                  "retry_count": attempt}
        _user_videos_stale[cache_key] = result
        return _cache_put(cache_key, result, 300)
    # v1.4.7：444 等风控重试全失败时用上次成功数据兜底并标注 stale，
    # 不再整块报错排行空白；从未成功过才抛错
    if _is_profile_retryable(last_error):
        hit_wv = _via_webview()
        if hit_wv is not None:
            return hit_wv
    stale = _user_videos_stale.get(cache_key)
    if stale is not None and _is_profile_retryable(last_error):
        return {**stale, "stale": True,
                "stale_error": str(last_error or "")}
    raise _profile_api_error("主页作品列表", "/aweme/v1/web/aweme/post/",
                             last_error or ValueError("未知错误"))

def parse_comment_audio(raw):
    """解析评论语音条 comment_audio（结构源自 App 评论对象，参考开源
    DouyinEnhancer CommentAudioHooker）：comment_audio.content 为 JSON 字符串
    {"video_list":[{"main_url":..., "backup_url":...}]}，main_url 即原声音频。
    兼容 content 已解析为对象、audio_list/list、url/play_url 等命名变体。"""
    ca = (raw or {}).get("comment_audio") or (raw or {}).get("audio") or {}
    if isinstance(ca, str):
        try:
            ca = json.loads(ca)
        except Exception:
            ca = {}
    if not isinstance(ca, dict):
        ca = {}
    if not ca:
        vl = (raw or {}).get("video_list") or []
        if not (vl and isinstance(vl[0], dict) and vl[0].get("main_url")):
            return {"audio_url": "", "audio_backup_url": "", "audio_duration": 0}
    content = ca.get("content") or ca.get("data") or ca
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except Exception:
            content = {}
    if not isinstance(content, dict):
        content = {}
    items = (content.get("video_list") or content.get("audio_list")
             or content.get("list") or ca.get("video_list") or [])
    if not items:
        # 兜底：评论级 video_list 直接带 main_url 的形态
        vl = (raw or {}).get("video_list") or []
        if vl and isinstance(vl[0], dict) and vl[0].get("main_url"):
            items = vl
    first = items[0] if items and isinstance(items[0], dict) else {}
    def pick(*sources_keys):
        for src, keys in sources_keys:
            for k in keys:
                v = src.get(k)
                if isinstance(v, str) and v.startswith("http"):
                    return v
                if isinstance(v, dict):
                    u = _first_url(v)
                    if u:
                        return u
                if isinstance(v, list) and v and isinstance(v[0], str):
                    return v[0]
        return ""
    main = pick((first, ("main_url", "url", "play_url", "audio_url", "src")),
                (content, ("main_url", "url", "audio_url")),
                (ca, ("main_url", "url", "audio_url", "play_url")))
    backup = pick((first, ("backup_url", "backup", "fallback_url")),
                  (content, ("backup_url",)), (ca, ("backup_url",)))
    dur = 0
    for src in (first, content, ca, raw or {}):
        for k in ("duration", "audio_duration", "duration_ms", "length"):
            v = src.get(k)
            if isinstance(v, (int, float)) and v > 0:
                dur = v / 1000 if v > 600 else v  # >600 视为毫秒
                break
        if dur:
            break
    return {"audio_url": main, "audio_backup_url": backup,
            "audio_duration": round(float(dur), 1) if dur else 0}

def comment_info(raw):
    raw = raw or {}
    user = raw.get("user") or {}
    sticker = _first_url((raw.get("sticker") or {}).get("static_url")) or \
        _first_url((raw.get("sticker") or {}).get("animate_url"))
    return {"cid": str(raw.get("cid") or ""), "text": raw.get("text") or "",
            "create_time": raw.get("create_time") or 0,
            "user": {"uid": str(user.get("uid") or ""), "nickname": user.get("nickname") or "",
                     "avatar_thumb": _first_url(user.get("avatar_thumb")),
                     "sec_uid": user.get("sec_uid") or ""},
            "digg_count": raw.get("digg_count") or 0,
            "user_digged": raw.get("user_digged") or 0,
            "reply_comment_total": raw.get("reply_comment_total") or 0,
            "sub_comments": [comment_info(c) for c in raw.get("reply_comment") or []] or None,
            "reply_id": str(raw.get("reply_id") or ""),
            "reply_to_reply_id": str(raw.get("reply_to_reply_id") or ""),
            "reply_to_user_id": str((raw.get("reply_to_user") or {}).get("uid") or ""),
            "reply_to_user_name": (raw.get("reply_to_user") or {}).get("nickname") or "",
            "status": raw.get("status") or 1, "ip_label": raw.get("ip_label") or "",
            "sticker_url": sticker or "", **parse_comment_audio(raw)}

def fetch_comments(aweme_id, cookie, cursor="0", count=20, insert_ids=""):
    if not aweme_id:
        raise ValueError("缺少作品 ID")
    params = {"aweme_id": aweme_id, "cursor": cursor, "count": count,
              "item_type": "0", "insert_ids": insert_ids or "",
              "whale_cut_token": "", "cut_version": "1", "rcFT": ""}
    data = api_get("/aweme/v1/web/comment/list/", params, cookie)
    _check_status(data, "评论列表")
    comments = [comment_info(c) for c in data.get("comments") or []]
    return {"comments": comments, "cursor": str(data.get("cursor") or "0"),
            "has_more": bool(data.get("has_more")), "total": data.get("total") or len(comments)}

def fetch_comment_replies(aweme_id, cid, cookie, cursor="0", count=20):
    if not aweme_id or not cid:
        raise ValueError("缺少作品 ID 或评论 ID")
    data = api_get("/aweme/v1/web/comment/list/reply/",
                   {"item_id": aweme_id, "comment_id": cid, "cursor": cursor,
                    "count": count, "item_type": "0"}, cookie)
    _check_status(data, "评论回复")
    comments = [comment_info(c) for c in data.get("comments") or []]
    return {"comments": comments, "cursor": str(data.get("cursor") or "0"),
            "has_more": bool(data.get("has_more")), "total": data.get("total") or len(comments)}

def _comments_page_raw(aweme_id, cookie, cursor="0", count=20):
    params = {"aweme_id": aweme_id, "cursor": cursor, "count": count,
              "item_type": "0", "insert_ids": "", "whale_cut_token": "",
              "cut_version": "1", "rcFT": ""}
    data = api_get("/aweme/v1/web/comment/list/", params, cookie)
    _check_status(data, "评论列表")
    return data

def _replies_page_raw(aweme_id, cid, cookie, cursor="0", count=20):
    data = api_get("/aweme/v1/web/comment/list/reply/",
                   {"item_id": aweme_id, "comment_id": cid, "cursor": cursor,
                    "count": count, "item_type": "0"}, cookie)
    _check_status(data, "评论回复")
    return data

_SENSITIVE_KEYS = {"uid", "sec_uid", "unique_id", "short_id", "avatar_thumb",
                   "avatar_medium", "avatar_larger", "cover_url", "signature",
                   "region", "ip_label", "user_digged", "follow_status",
                   "follower_status", "is_block", "is_ad_fake", "account_cert_info"}

def _sanitize_raw(obj, depth=0):
    """导出诊断用：去掉 user 敏感字段，只留结构与媒体字段。"""
    if depth > 8:
        return "..."
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in _SENSITIVE_KEYS:
                continue
            if k == "user" and isinstance(v, dict):
                out[k] = {"nickname": v.get("nickname") or ""}
            else:
                out[k] = _sanitize_raw(v, depth + 1)
        return out
    if isinstance(obj, list):
        return [_sanitize_raw(x, depth + 1) for x in obj[:50]]
    if isinstance(obj, str) and len(obj) > 2000:
        return obj[:2000] + "..."
    return obj

def export_comment_raw(aweme_id, cookie):
    if not aweme_id:
        raise ValueError("缺少作品 ID")
    data = _comments_page_raw(aweme_id, cookie, "0", 20)
    comments = data.get("comments") or []
    has_audio_field = any(isinstance(c, dict) and "comment_audio" in c for c in comments)
    audio = [parse_comment_audio(c) for c in comments if isinstance(c, dict)]
    audio_count = sum(1 for a in audio if a["audio_url"])
    cfg = get_config()
    out_dir = Path(cfg.get("download_dir") or DL_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"doucang-comment-raw-{aweme_id}.json"
    payload = {"aweme_id": aweme_id, "exported_at": int(time.time()),
               "note": "已脱敏：user 仅保留昵称；用于确认网页接口是否下发 comment_audio",
               "has_comment_audio_field": has_audio_field,
               "audio_url_count_first_page": audio_count,
               "raw": _sanitize_raw(data)}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"path": str(path), "has_comment_audio_field": has_audio_field,
            "audio_url_count": audio_count, "comment_count": len(comments)}

_AUDIO_EXT_BY_TYPE = {"audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/mp4": "m4a",
                      "audio/x-m4a": "m4a", "audio/aac": "aac", "audio/ogg": "ogg",
                      "audio/wav": "wav", "audio/amr": "amr", "audio/opus": "opus"}

def _audio_ext(url, content_type):
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct in _AUDIO_EXT_BY_TYPE:
        return _AUDIO_EXT_BY_TYPE[ct]
    m = re.search(r"\.(mp3|m4a|aac|ogg|wav|amr|opus)(?:\?|$)", url or "", re.I)
    return m.group(1).lower() if m else "m4a"

def download_comment_audio(audio_url, backup_url, author, cid, subdir=None):
    """下载语音条原声到下载目录（或子文件夹），命名 作者_评论ID.扩展名。"""
    urls = [u for u in (audio_url, backup_url) if u]
    if not urls:
        raise ValueError("没有语音条音频地址")
    cfg = get_config()
    out_dir = Path(cfg.get("download_dir") or DL_DIR)
    if subdir:
        out_dir = out_dir / safe_name(subdir, 80)
    out_dir.mkdir(parents=True, exist_ok=True)
    last_err = None
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA, "Referer": "https://www.douyin.com/"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read()
                ext = _audio_ext(url, r.headers.get("Content-Type"))
            if len(data) < 100:
                raise ValueError("音频文件异常（太小）")
            name = f"{safe_name(author or '抖音用户', 30)}_{safe_name(str(cid or 'comment'), 40)}.{ext}"
            path = out_dir / name
            path.write_bytes(data)
            return {"path": str(path), "size": len(data), "ext": ext}
        except Exception as e:
            last_err = e
    raise ValueError(f"语音条下载失败：{last_err}")

_audio_jobs = {}  # job_id -> {status, found, downloaded, failed, dir, message}

# ---------- 语音条抓包已下线（v1.4.0） ----------
# 评论语音条网页接口不下发、抓包路线已被抖音证书锁定且操作麻烦，
# 前端入口已移除；后端不再 import capture_proxy、不再提供
# /api/app/capture/* 功能路由，旧客户端打过来只回 410 人话提示
# （见 Handler 里的 _capture_gone），不留可启动代理的死接口。

def extract_all_comment_audio(aweme_id, cookie, job_id):
    """翻页拉全部一级+子评论，批量下载语音条原声到子文件夹。"""
    job = _audio_jobs[job_id]
    subdir = f"语音条_{aweme_id}"
    seen_cids = set()
    try:
        cursor, pages = "0", 0
        while pages < 50:
            data = _comments_page_raw(aweme_id, cookie, cursor, 20)
            comments = data.get("comments") or []
            pages += 1
            for c in comments:
                if not isinstance(c, dict):
                    continue
                batch = [c] + [x for x in (c.get("reply_comment") or []) if isinstance(x, dict)]
                # 子评论翻页
                if (c.get("reply_comment_total") or 0) > len(batch) - 1 and c.get("cid"):
                    rcursor, rpages = "0", 0
                    while rpages < 20:
                        try:
                            rdata = _replies_page_raw(aweme_id, str(c["cid"]), cookie, rcursor, 20)
                        except Exception:
                            break
                        rcomments = rdata.get("comments") or []
                        batch += [x for x in rcomments if isinstance(x, dict)]
                        rpages += 1
                        if not rdata.get("has_more") or not rcomments:
                            break
                        rcursor = str(rdata.get("cursor") or "0")
                for item in batch:
                    cid = str(item.get("cid") or "")
                    if cid and cid in seen_cids:
                        continue
                    seen_cids.add(cid)
                    a = parse_comment_audio(item)
                    if not a["audio_url"]:
                        continue
                    job["found"] += 1
                    author = (item.get("user") or {}).get("nickname") or "抖音用户"
                    try:
                        download_comment_audio(a["audio_url"], a["audio_backup_url"],
                                               author, cid, subdir=subdir)
                        job["downloaded"] += 1
                    except Exception:
                        job["failed"] += 1
                    job["message"] = (f"已扫描 {pages} 页评论，找到语音条 {job['found']} 条，"
                                      f"已下载 {job['downloaded']} 条")
            if not data.get("has_more") or not comments:
                break
            cursor = str(data.get("cursor") or "0")
        cfg = get_config()
        job["dir"] = str(Path(cfg.get("download_dir") or DL_DIR) / safe_name(subdir, 80))
        job["status"] = "done"
        if job["found"] == 0:
            job["message"] = ("未找到语音条：网页接口可能未下发 comment_audio，"
                              "或该视频评论区没有语音条。可先「导出原始数据」确认字段，"
                              "若无字段需手机端抓包获取原声。")
        else:
            job["message"] = (f"完成：找到 {job['found']} 条，已下载 {job['downloaded']} 条"
                              + (f"，失败 {job['failed']} 条" if job["failed"] else "")
                              + f"，保存在 {job['dir']}")
    except Exception as e:
        job["status"] = "error"
        job["message"] = f"提取失败：{e}"

def mix_info(raw):
    raw = raw or {}
    author = raw.get("author") or {}
    statis = raw.get("statis") or raw.get("statistics") or {}
    cover = _first_url(raw.get("cover_url")) or _first_url(raw.get("cover")) or \
        raw.get("cover_url") if isinstance(raw.get("cover_url"), str) else ""
    return {"mix_id": str(raw.get("mix_id") or raw.get("series_id") or ""),
            "mix_name": raw.get("mix_name") or raw.get("series_name") or raw.get("name") or "",
            "desc": raw.get("desc") or "", "cover_url": cover or "",
            "author": {"nickname": author.get("nickname") or "",
                       "sec_uid": author.get("sec_uid") or "",
                       "avatar_thumb": _first_url(author.get("avatar_thumb"))},
            "statis": {"collect_vv": statis.get("collect_vv") or 0,
                       "play_vv": statis.get("play_vv") or 0,
                       "updated_to_episode": statis.get("updated_to_episode") or
                       raw.get("updated_to_episode") or 0},
            "create_time": raw.get("create_time") or 0,
            "update_time": raw.get("update_time") or 0,
            "mix_type": raw.get("mix_type") or 0}

def fetch_collected_mixes(cookie, cursor="0", count=20):
    data = api_get("/aweme/v1/web/mix/listcollection/",
                   {"cursor": cursor, "count": count}, cookie,
                   referer="https://www.douyin.com/user/self?showTab=favorite_collection")
    _check_status(data, "收藏合集")
    mixes = [mix_info(m) for m in data.get("mix_infos") or data.get("series_infos") or []]
    mixes = [m for m in mixes if m["mix_id"]]
    return {"items": mixes, "cursor": str(data.get("cursor") or "0"),
            "has_more": bool(data.get("has_more"))}

def fetch_mix_videos(mix_id, cookie, cursor="0", count=20):
    if not mix_id:
        raise ValueError("缺少合集 ID")
    errors = []
    for path, params in (
            ("/aweme/v1/web/series/aweme/", {"series_id": mix_id, "cursor": cursor,
                                             "count": count, "pull_type": "0"}),
            ("/aweme/v1/web/mix/aweme/", {"mix_id": mix_id, "cursor": cursor,
                                          "count": count})):
        try:
            data = api_get(path, params, cookie)
            _check_status(data, "合集视频")
            items = summarize_list(data.get("aweme_list"))
            if items or not data.get("has_more"):
                return {"items": items, "cursor": str(data.get("cursor") or "0"),
                        "has_more": bool(data.get("has_more"))}
        except Exception as e:
            errors.append(str(e))
    raise ValueError("合集视频获取失败：" + "；".join(errors))


# ---------- 下载 ----------
def safe_name(s, limit=60):
    s = re.sub(r'[\\/:*?"<>|\r\n]+', "_", s or "").strip()
    return s[:limit] or "video"

def downloaded_aweme_ids():
    """已下载且文件仍存在的 aweme_id 集合（重复下载检测）。"""
    ids = set()
    for rec in get_library():
        files = rec.get("files") or []
        if rec.get("aweme_id") and any(os.path.exists(f) for f in files):
            ids.add(str(rec["aweme_id"]))
    return ids

def _max_concurrent():
    try:
        return max(1, min(10, int(get_config().get("max_concurrent") or 3)))
    except Exception:
        return 3

def enqueue_download(item, cookie, prepare=None, front=False):
    """入队下载：超过并发上限的排队等待，队列顺序可在界面上移/下移。"""
    aid = str(item["aweme_id"])
    cancelled_tasks.discard(aid)
    paused_tasks.discard(aid)
    with _dl_queue_lock:
        _dl_jobs[aid] = (item, cookie, prepare)
        if aid not in _dl_queue and tasks.get(aid, {}).get("status") != "downloading":
            if front:
                _dl_queue.insert(0, aid)
            else:
                _dl_queue.append(aid)
        tasks[aid] = {"status": "pending", "progress": 0,
                      "title": item.get("title", ""), "error": "", "item": item,
                      "created_at": time.time()}
    _pump_queue()
    return aid

def _pump_queue():
    global _dl_active
    while True:
        with _dl_queue_lock:
            if _dl_active >= _max_concurrent() or not _dl_queue:
                return
            aid = _dl_queue.pop(0)
            job = _dl_jobs.pop(aid, None)
            if not job or aid in cancelled_tasks:
                continue
            _dl_active += 1
        item, cookie, prepare = job
        def _run(it=item, ck=cookie, prep=prepare):
            global _dl_active
            try:
                if prep:
                    try:
                        it = prep(it) or it
                    except Exception:
                        pass
                download_item(it, ck)
            except Exception:
                pass
            finally:
                with _dl_queue_lock:
                    _dl_active -= 1
                _pump_queue()
        threading.Thread(target=_run, daemon=True).start()

def reorder_queue(task_id, direction):
    """队列上移/下移（direction=-1/+1），返回新队列顺序。"""
    with _dl_queue_lock:
        if task_id not in _dl_queue:
            raise ValueError("任务不在等待队列中（已开始下载或已完成）")
        i = _dl_queue.index(task_id)
        j = i + (1 if direction > 0 else -1)
        if 0 <= j < len(_dl_queue):
            _dl_queue[i], _dl_queue[j] = _dl_queue[j], _dl_queue[i]
        return list(_dl_queue)

def download_item(item, cookie):
    """item: summarize() 结果。流式下载最高档，不转码。"""
    aweme_id = item["aweme_id"]
    tasks[aweme_id] = {"status": "downloading", "progress": 0, "title": item["title"],
                       "error": "", "item": item,
                       "created_at": tasks.get(aweme_id, {}).get("created_at") or time.time()}
    try:
        cfg = get_config()
        out_dir = Path(cfg.get("download_dir") or DL_DIR)
        out_dir.mkdir(parents=True, exist_ok=True)
        author_dir = out_dir / safe_name(item.get("author") or "未知作者", 30)
        author_dir.mkdir(exist_ok=True)
        files = []
        # 重复下载检测：库里已有且文件存在则跳过（不重复占带宽）
        if aweme_id in downloaded_aweme_ids() and not item.get("force_redownload"):
            rec = next((x for x in get_library() if str(x.get("aweme_id")) == aweme_id), {})
            tasks[aweme_id].update(status="done", progress=100, skipped=True,
                                   file_path=(rec.get("files") or [""])[0])
            return rec
        if item.get("is_image_post"):
            live_photos = item.get("live_photos") or []
            for i, url in enumerate(item["images"], 1):
                fp = author_dir / f"{safe_name(item['title'])}_{aweme_id}_{i}.jpg"
                _stream(url, fp, cookie, aweme_id)
                files.append(str(fp))
                # 实况照片：静态图之外把动效短片一并存下（v1.4.0）
                live_url = live_photos[i - 1] \
                    if i - 1 < len(live_photos) else ""
                if live_url:
                    live_fp = author_dir / (
                        f"{safe_name(item['title'])}_{aweme_id}_{i}_live.mp4")
                    _stream(live_url, live_fp, cookie, aweme_id)
                    files.append(str(live_fp))
        else:
            # 按原版 quality 逻辑选流（download_quality 偏好）
            best = select_candidate(item.get("candidates") or [],
                                    get_config().get("download_quality", "auto")) or item.get("best")
            if not best:
                raise ValueError("没有可下载的视频流")
            item["best"] = best
            fp = author_dir / f"{safe_name(item['title'])}_{aweme_id}.mp4"
            if fp.exists() and fp.stat().st_size > 0:
                tasks[aweme_id].update(status="done", progress=100)
                files.append(str(fp))
            else:
                _stream(best.get("urls") or [best["url"]], fp, cookie, aweme_id)
                files.append(str(fp))
        # 封面/文案导出（设置开关，默认关）：与视频同名 .jpg / .txt
        if cfg.get("save_cover") and item.get("cover") and files:
            try:
                cover_fp = Path(files[0]).with_suffix(".jpg")
                if not cover_fp.exists():
                    _stream([item["cover"]], cover_fp, cookie, aweme_id,
                            track_progress=False)
            except Exception:
                pass
        if cfg.get("save_caption") and files:
            try:
                cap_fp = Path(files[0]).with_suffix(".txt")
                lines = [item.get("desc") or item.get("title") or "",
                         f"作者：{item.get('author') or ''}",
                         f"作品ID：{aweme_id}",
                         f"链接：https://www.douyin.com/video/{aweme_id}"]
                cap_fp.write_text("\n".join(lines), encoding="utf-8")
            except Exception:
                pass
        rec = {k: item.get(k) for k in ("aweme_id", "title", "author", "cover", "duration")}
        rec.update({"files": files, "downloaded_at": int(time.time()),
                    "quality": (f"{item['best']['width']}x{item['best']['height']}"
                                if item.get("best") else "图集"),
                    "size": sum(os.path.getsize(f) for f in files if os.path.exists(f))})
        add_library(rec)
        tasks[aweme_id].update(status="done", progress=100,
                               file_path=files[0] if files else "")
        remove_failed(aweme_id)
        return rec
    except Exception as e:
        if aweme_id in cancelled_tasks:
            tasks[aweme_id].update(status="cancelled", error="已取消")
        else:
            tasks[aweme_id].update(status="error", error=str(e))
            record_failed(item, str(e))
        raise

def _stream(urls, fp, cookie, task_id, track_progress=True):
    """流式下载，支持 .part 断点续传；多地址按序降级（首地址 403 换下一个）。"""
    if isinstance(urls, str):
        urls = [urls]
    errors = []
    for url in urls:
        try:
            _stream_one(url, fp, cookie, task_id, track_progress)
            return
        except ValueError:
            raise  # 取消不降级
        except Exception as e:
            errors.append(f"{urllib.parse.urlparse(url).hostname}: {e}")
    raise ValueError("全部下载地址失败（" + "；".join(errors) + "）")

def _stream_one(url, fp, cookie, task_id, track_progress=True):
    headers = {"User-Agent": UA, "Referer": "https://www.douyin.com/"}
    if cookie:
        headers["Cookie"] = cookie
    tmp = fp.with_suffix(fp.suffix + ".part")
    offset = tmp.stat().st_size if tmp.exists() else 0
    if offset:
        headers["Range"] = f"bytes={offset}-"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        append = offset > 0 and r.status == 206
        if offset and not append:
            offset = 0  # 服务端不支持续传，从头下
        total = offset + int(r.headers.get("Content-Length") or 0)
        done = offset
        with open(tmp, "ab" if append else "wb") as f:
            while True:
                if task_id in cancelled_tasks:
                    raise ValueError("已取消")
                while task_id in paused_tasks:
                    if task_id in cancelled_tasks:
                        raise ValueError("已取消")
                    if task_id in tasks:
                        tasks[task_id]["status"] = "paused"
                    time.sleep(0.3)
                if task_id in tasks and tasks[task_id].get("status") == "paused":
                    tasks[task_id]["status"] = "downloading"
                chunk = r.read(1024 * 256)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if total and track_progress and task_id in tasks:
                    tasks[task_id]["progress"] = round(done * 100 / total)
    tmp.replace(fp)

# ---------- 失败下载（原版 failed_downloads 三件套） ----------
def get_failed():
    return load_json(FAILED_FILE, [])

def record_failed(item, error):
    with lock:
        failed = [x for x in get_failed() if x.get("aweme_id") != item["aweme_id"]]
        failed.insert(0, {"aweme_id": item["aweme_id"], "title": item.get("title", ""),
                          "author": item.get("author", ""), "cover": item.get("cover"),
                          "error": error, "failed_at": int(time.time()), "item": item})
        save_json(FAILED_FILE, failed[:100])

def remove_failed(aweme_id):
    with lock:
        save_json(FAILED_FILE, [x for x in get_failed() if x.get("aweme_id") != aweme_id])


# ---------- better-douyin 界面契约（contracts.ts 形状） ----------
APP_VERSION = "1.4.12"

def _is_desktop_backend():
    return os.environ.get("DOUCANG_DESKTOP") == "1" or bool(getattr(sys, "frozen", False))

def _cmp_version(a, b):
    pa=[int(x) if x.isdigit() else 0 for x in str(a).lstrip("v").split(".")]
    pb=[int(x) if x.isdigit() else 0 for x in str(b).lstrip("v").split(".")]
    pa += [0]*(3-len(pa)); pb += [0]*(3-len(pb))
    return (pa>pb)-(pa<pb)

CLOSE_ACTIONS = ("ask", "exit", "tray")

def normalize_close_action(cfg):
    """关闭窗口行为：ask=每次弹窗选 / exit=直接退出清干净 /
    tray=最小化到托盘。旧版只有 tray_minimize 布尔：True 迁移为
    tray；False/未设置迁移为 ask（新版首次关闭弹窗选并记住，
    设置里可改回任意一种）。非法值一律 ask，不猜。"""
    cfg = cfg or {}
    action = str(cfg.get("close_action") or "").strip().lower()
    if action in CLOSE_ACTIONS:
        return action
    if cfg.get("tray_minimize"):
        return "tray"
    return "ask"

def check_latest_release(opener=None):
    """后端查最新 Release（/releases/latest，旧版跨多个版本也
    直接升到最新一版，不逐版升级）：直连 GitHub API 失败自动换
    国内镜像查，避免 WebView 前端 fetch 被网络/CORS 拦下后误判
    为只能手动下载。强制更新：只要有新版 has_update/forced 恒为
    True（含同版上次更新失败——失败原因透传供弹窗展示并手动
    重试，不再压掉提示放行旧版，也不会自动重试成循环）。
    返回与前端 checkUpdate 相同形状；全失败 success=False 透传原因
    （查不到新版信息时不锁死软件，前端稍后自动重查）。"""
    api="https://api.github.com/repos/yunsheng7788/doucang/releases/latest"
    sources=[("GitHub Release",api),
             ("国内镜像 gh-proxy.org","https://gh-proxy.org/"+api),
             ("国内镜像 gh-proxy.com","https://gh-proxy.com/"+api),
             ("国内镜像 ghproxy.vip","https://ghproxy.vip/"+api)]
    errors=[]
    for label,url in sources:
        try:
            req=urllib.request.Request(url,headers={"User-Agent":"DouCang/"+APP_VERSION,
                "Accept":"application/vnd.github+json"})
            open_fn=opener or (lambda r,timeout=15: urllib.request.urlopen(r,timeout=timeout))
            with open_fn(req,timeout=15) as resp:
                rel=json.loads(resp.read().decode("utf-8","ignore"))
            latest=str(rel.get("tag_name") or "").lstrip("v")
            if not latest: raise ValueError("Release 数据缺少版本号")
            assets=rel.get("assets") or []
            asset=next((a for a in assets if a.get("name")=="DouCang.exe"),None) or                   next((a for a in assets if str(a.get("name","")).lower().endswith(".exe")
                        and "setup" not in str(a.get("name","")).lower()),None)
            has=_cmp_version(latest,APP_VERSION)>0
            attempt={}
            try:
                import updater_v133 as _up
                _base=os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys,"frozen",False) else os.path.dirname(os.path.abspath(__file__))
                attempt=_up.read_update_attempt(_base)
            except Exception:
                attempt={}
            # 强制更新：同版上次自检失败也不放行旧版，has_update
            # 保持 True，失败原因透传弹窗；重试只由用户点按钮触发，
            # 不自动重试，不会闪退循环
            failed_same=bool(has and attempt.get("version")==latest
                             and attempt.get("status")=="preflight_failed")
            return {"success":True,"has_update":has,"forced":has,
                "direct_to_latest":True,"version":latest,
                "update_failed_same_version":failed_same,
                "update_failure_detail":attempt.get("detail","") if failed_same else "",
                "current_version":APP_VERSION,"notes":str(rel.get("body") or ""),
                "message":(f"v{latest} 上次更新未成功：{attempt.get('detail','')}，请点「立即更新」重试" if failed_same else (f"发现新版本 v{latest}，必须更新后才能继续使用" if has else "已是最新版本")),
                "html_url":rel.get("html_url") or "https://github.com/yunsheng7788/doucang/releases/latest",
                "download_url":(asset or {}).get("browser_download_url") or "",
                "asset_name":(asset or {}).get("name") or "",
                "asset_size":(asset or {}).get("size") or 0,
                "asset_digest":(asset or {}).get("digest") or "",
                "portable":True,"install_mode":"inplace" if _is_desktop_backend() else "manual",
                "manual_only":not bool(asset),"check_source":"backend",
                "source_label":label,"desktop":_is_desktop_backend()}
        except Exception as e:
            errors.append(f"{label}：{e}")
    return {"success":False,"has_update":False,"forced":False,
        "direct_to_latest":True,"version":APP_VERSION,
        "current_version":APP_VERSION,"download_url":"","manual_only":True,
        "desktop":_is_desktop_backend(),
        "message":"检查更新失败（"+"；".join(errors)+"），请稍后重试",
        "html_url":"https://github.com/yunsheng7788/doucang/releases/latest",
        "source_label":"GitHub Release"}

def _first_url(obj):
    if isinstance(obj, dict):
        urls = obj.get("url_list") or []
        return urls[0] if urls else ""
    return ""

def author_info(raw):
    raw = raw or {}
    avatar = _first_url(raw.get("avatar_thumb")) or _first_url(raw.get("avatar_medium"))
    remark = raw.get("remark_name") or raw.get("remark") or ""
    return {
        "uid": str(raw.get("uid") or ""), "sec_uid": raw.get("sec_uid") or "",
        "nickname": raw.get("nickname") or "",
        "remark_name": remark,
        "display_name": remark or raw.get("nickname") or "",
        "avatar_thumb": avatar,
        "avatar_medium": _first_url(raw.get("avatar_medium")) or avatar,
        "signature": raw.get("signature") or "",
        "follower_count": raw.get("follower_count") or 0,
        "following_count": raw.get("following_count") or 0,
        "aweme_count": raw.get("aweme_count") or 0,
        "favoriting_count": raw.get("favoriting_count") or 0,
        "is_follow": bool(raw.get("follow_status")), "follow_status": raw.get("follow_status") or 0,
        "verify_status": raw.get("verify_status") or 0,
        "unique_id": raw.get("unique_id") or "",
    }

def video_info(item):
    """summarize() -> contracts.ts VideoInfo。

    播放地址（preview/play）选 H264 最高档保证 WebView2 能播；
    download_addr 保留最高画质档；每档 play_addr_candidates 带全部备用
    地址（play 接口优先），播放失败时前端按候选链降级重试。"""
    cands = item.get("candidates") or []
    best = item.get("best") or (cands[0] if cands else {})
    play = playback_candidate(cands) or best
    h264 = playback_candidate([c for c in cands if not c.get("is_h265")]) or play
    stats = item.get("statistics") or {}
    music = item.get("music") or {}
    images = item.get("images") or []
    # 格式分类（v1.4.0）：summarize 已判 media_kind；旧缓存条目没有
    # 时按结构兜底推断，保证全列表接口输出一致
    live_photos = item.get("live_photos") or []
    live_urls = item.get("live_photo_urls") or [u for u in live_photos if u]
    media_kind = item.get("media_kind") or (
        "live_photo" if live_urls else
        "images" if images and item.get("is_image_post") else
        "video" if cands else "unknown")
    bgm_candidates = item.get("bgm_candidates") or (
        [item["bgm_url"]] if item.get("bgm_url") else [])
    bgm_url = item.get("bgm_url") or _first_url(music.get("play_url"))
    if bgm_url and bgm_url not in bgm_candidates:
        bgm_candidates = [bgm_url] + bgm_candidates
    # 封面缺失时用图集首图顶上；仍没有则 cover_missing 标记，
    # 前端 VideoCover 已有占位渲染，不再出现空白卡
    cover = item.get("cover") or (images[0] if images else "")
    author = author_info(item.get("author_raw") or
                         {"nickname": item.get("author"),
                          "sec_uid": item.get("sec_uid")})
    author_missing = not str(author.get("nickname") or "").strip()
    if author_missing:
        author["nickname"] = "作者信息缺失"
    # 播放候选链：H264 档位从高到低的全部地址，再接其余档位
    chain = []
    for c in sorted(cands, key=lambda c: (bool(c.get("is_h265")),
                                          -min(c.get("width") or 0, c.get("height") or 0),
                                          -(c.get("bit_rate") or 0))):
        for u in c.get("urls") or [c["url"]]:
            if u not in chain:
                chain.append(u)
    return {
        "aweme_id": item["aweme_id"],
        "desc": item.get("desc") or item.get("title") or "（无标题作品）",
        "create_time": item.get("create_time") or 0,
        "author": author, "author_missing": author_missing,
        "cover_missing": not cover,
        "video": {
            "preview_addr": play.get("url"), "play_addr": play.get("url") or "",
            "play_addr_candidates": chain,
            "dash_addr": None, "audio_addr": None,
            "play_addr_h264": h264.get("url"),
            "play_addr_h264_candidates": h264.get("urls") or ([h264["url"]] if h264 else []),
            "play_addr_lowbr": cands[-1]["url"] if cands else None,
            "download_addr": best.get("url"),
            "cover": cover, "dynamic_cover": cover, "origin_cover": cover,
            "width": play.get("width") or 0, "height": play.get("height") or 0,
            "duration": item.get("duration") or 0, "duration_unit": "seconds",
            "ratio": f"{min(play.get('width') or 0, play.get('height') or 0)}p" if play else "",
            "gear_name": play.get("gear") or "",
            "selected_bit_rate": play.get("bit_rate") or 0,
            "quality_label": (f"{play.get('width')}x{play.get('height')} "
                              f"{'H.265' if play.get('is_h265') else 'H.264'}").strip() if play else "",
            "download_quality_label": (f"{best.get('width')}x{best.get('height')} "
                                       f"{best.get('gear') or ''}").strip() if best else "",
            "bit_rate": [{
                "gear_name": c.get("gear") or "", "bit_rate": c.get("bit_rate") or 0,
                "quality_type": c.get("quality_type") or 0, "is_h265": bool(c.get("is_h265")),
                "data_size": c.get("data_size") or 0, "width": c.get("width") or 0,
                "height": c.get("height") or 0, "play_addr": c["url"],
                "play_addr_candidates": c.get("urls") or [c["url"]],
                "play_addr_h264": None if c.get("is_h265") else c["url"],
                "play_addr_h264_candidates": [] if c.get("is_h265") else (c.get("urls") or [c["url"]]),
            } for c in cands],
        },
        "statistics": {
            "play_count": stats.get("play_count") or 0, "digg_count": stats.get("digg_count") or 0,
            "comment_count": stats.get("comment_count") or 0, "share_count": stats.get("share_count") or 0,
            "collect_count": stats.get("collect_count") or 0, "forward_count": stats.get("forward_count") or 0,
        },
        "media_kind": media_kind,
        # 按槽位对齐下发：每张图一个槽，有实况动效播动效、
        # 无动效播静态图；此前实况与图片分开拼，混排时静态图
        # 被前端过滤，只剩第一张实况。
        "media_urls": ([{"type": "live_photo", "url": live_photos[i],
                         "poster": images[i]}
                        if i < len(live_photos) and live_photos[i]
                        else {"type": "image", "url": images[i]}
                        for i in range(len(images))]
                       or [{"type": "live_photo", "url": u}
                           for u in live_urls]
                       or ([{"type": "video", "url": play["url"]}]
                           if play else [])),
        "image_urls": images or None, "images": images or None,
        "image_count": len(images),
        "live_photo_urls": live_urls or None,
        "live_photos": live_photos or None,
        "has_live_photo": bool(live_urls),
        "is_liked": bool(item.get("is_liked")), "is_collected": False,
        "is_image": media_kind in ("images", "live_photo", "note"),
        "media_type": "image" if media_kind in ("images", "note")
        else media_kind,
        "raw_media_type": media_kind,
        "status": None, "bgm_url": bgm_url or None,
        "bgm_candidates": bgm_candidates,
        "cover_url": cover,
        "already_downloaded": item["aweme_id"] in downloaded_aweme_ids(),
        "music": ({"id": _music_id_of(music), "title": music.get("title") or "", "author": music.get("author") or "",
                   "play_url": _first_url(music.get("play_url")) or bgm_url or "",
                   "cover": _first_url(music.get("cover")), "duration": music.get("duration") or 0}
                  if music else None),
    }

def item_from_video_info(v):
    """前端传回的 VideoInfo -> download_item 用的 item。"""
    if "best" in v or "candidates" in v:
        return v
    video = v.get("video") or {}
    author = v.get("author") or {}
    cands = []
    for br in video.get("bit_rate") or []:
        if br.get("play_addr"):
            urls = ordered_media_urls([br["play_addr"]] +
                                      list(br.get("play_addr_candidates") or []))
            cands.append({"url": urls[0], "urls": urls, "width": br.get("width") or 0,
                          "height": br.get("height") or 0, "bit_rate": br.get("bit_rate") or 0,
                          "gear": br.get("gear_name") or "", "quality_type": br.get("quality_type") or 0,
                          "data_size": br.get("data_size") or 0, "is_h265": bool(br.get("is_h265"))})
    if not cands and (video.get("download_addr") or video.get("play_addr")):
        urls = ordered_media_urls([video.get("download_addr") or video["play_addr"]] +
                                  list(video.get("play_addr_candidates") or []))
        cands.append({"url": urls[0], "urls": urls, "width": video.get("width") or 0,
                      "height": video.get("height") or 0, "bit_rate": 0, "gear": "",
                      "quality_type": 0, "data_size": 0, "is_h265": False})
    cands.sort(key=lambda c: (min(c["width"], c["height"]), c["bit_rate"]), reverse=True)
    images = v.get("images") or v.get("image_urls") or []
    live_photos = v.get("live_photos") or []
    live_urls = v.get("live_photo_urls") or [u for u in live_photos if u]
    media_kind = v.get("media_kind") or v.get("media_type") or (
        "live_photo" if live_urls else "images" if images else "video")
    if media_kind == "image":
        media_kind = "images"
    is_image_post = media_kind in ("images", "live_photo", "note") \
        or (bool(v.get("is_image")) and not cands)
    if is_image_post:
        cands = []
    return {"aweme_id": str(v.get("aweme_id") or ""),
            "title": v.get("desc") or "（无标题作品）",
            "author": author.get("remark_name") or author.get("nickname") or "",  # v1.4.7 备注优先 "sec_uid": author.get("sec_uid") or "",
            "cover": v.get("cover_url") or video.get("cover"),
            "duration": video.get("duration") or 0, "candidates": cands,
            "best": cands[0] if cands else None, "images": images,
            "image_count": len(images),
            "live_photos": live_photos, "live_photo_urls": live_urls,
            "has_live_photo": bool(live_urls),
            "bgm_url": v.get("bgm_url") or "",
            "media_kind": media_kind,
            "media_type": "image" if media_kind in ("images", "note")
            else media_kind,
            "is_image_post": is_image_post}

def app_config():
    cfg = get_config()
    dl = cfg.get("download_dir") or str(DL_DIR)
    return {
        "download_path": dl, "download_dir": dl,
        "filename_template": cfg.get("filename_template", "{author}_{title}"),
        "max_concurrent": cfg.get("max_concurrent", 3),
        "download_quality": cfg.get("download_quality", "auto"),
        "download_live_photo_video": True, "download_live_photo_image": True,
        "auto_create_folder": True, "folder_name_template": "{author}",
        "save_metadata": True, "proxy": cfg.get("proxy"), "ssl_verify": True,
        "save_cover": bool(cfg.get("save_cover")),
        "save_caption": bool(cfg.get("save_caption")),
        "clipboard_watch": bool(cfg.get("clipboard_watch")),
        # 关闭行为 ask/exit/tray（旧 tray_minimize 迁移见
        # normalize_close_action）；tray_minimize 保留给旧前端读
        "close_action": normalize_close_action(cfg),
        "tray_minimize": normalize_close_action(cfg) == "tray",
        "auto_check_update": True,  # 强制更新：启动必查，不可关
        "cookie": current_cookie(cfg), "cookie_set": bool(current_cookie(cfg)),
        "accounts": public_accounts(cfg),
        "current_sec_uid": current_sec_uid(cfg),
        "theme": cfg.get("theme", "dark"), "language": "zh-CN",
        # AI/监控/MCP 已禁用，给空配置让设置页不报错
        "ai_interaction": {"enabled": False, "provider": "disabled", "api_base": "",
                           "api_key_set": False, "model": "", "system_prompt": "",
                           "user_prompt": "", "auto_send_comments": False,
                           "auto_send_private_messages": False,
                           "auto_follow_back_on_new_follower": False, "auto_like": False,
                           "auto_collect": False, "auto_send_delay_ms": 0,
                           "auto_send_max_chars": 180, "auto_require_context": True,
                           "auto_monitor_notices": False, "auto_monitor_friends": False,
                           "auto_monitor_comments": False, "auto_monitor_feed": False,
                           "auto_match_keywords": "", "auto_exclude_keywords": "",
                           "auto_private_match_keywords": "", "auto_private_exclude_keywords": "",
                           "auto_comment_match_keywords": "", "auto_comment_exclude_keywords": "",
                           "auto_like_match_keywords": "", "auto_like_exclude_keywords": "",
                           "auto_collect_match_keywords": "", "auto_collect_exclude_keywords": "",
                           "auto_min_digg_count": 0, "auto_min_comment_count": 0,
                           "auto_min_play_count": 0, "auto_scan_interval_seconds": 30,
                           "auto_max_actions_per_run": 5, "auto_return_shared_media": False,
                           "auto_return_shared_allow_images": True,
                           "auto_return_shared_allow_videos": True,
                           "auto_return_shared_max_size_mb": 20,
                           "auto_return_shared_max_media_count": 9},
        "creator_monitor": {"enabled": False, "interval_minutes": 60, "fetch_count": 20,
                            "max_new_downloads_per_check": 5, "targets": []},
        "mcp": {"enabled": False, "preferred_port": 39144, "allow_write_actions": False,
                "require_confirmation": True, "token_set": False, "log_retention": 300},
    }

def save_app_config(body):
    cfg = get_config()
    if "cookie" in body and body["cookie"] is not None:
        new_cookie = str(body["cookie"]).strip()
        cfg["cookie"] = new_cookie
        acc = current_account(cfg)
        if acc:
            acc["cookie"] = new_cookie
            acc["is_valid"] = bool(new_cookie)
    dl = body.get("download_path") or body.get("download_dir")
    if dl:
        cfg["download_dir"] = str(dl).strip()
    for k in ("filename_template", "max_concurrent", "download_quality", "proxy", "theme",
              "save_cover", "save_caption", "clipboard_watch"):
        if k in body:
            cfg[k] = body[k]
    # 关闭行为：close_action 为准并同步旧 tray_minimize；只传旧
    # tray_minimize 的旧前端映射为 tray/ask。非法值不落盘。
    if "close_action" in body:
        action = str(body.get("close_action") or "").strip().lower()
        if action in CLOSE_ACTIONS:
            cfg["close_action"] = action
            cfg["tray_minimize"] = action == "tray"
    elif "tray_minimize" in body:
        cfg["tray_minimize"] = bool(body["tray_minimize"])
        cfg["close_action"] = "tray" if body["tray_minimize"] else "ask"
    # auto_check_update 已强制开启，旧前端传 False 也不落盘关闭
    cfg["auto_check_update"] = True
    if body.get("current_sec_uid"):
        cfg["current_sec_uid"] = body["current_sec_uid"]
        _sync_legacy(cfg)
    save_json(CONFIG_FILE, cfg)
    _pump_queue()  # 并发数调大时立刻放行排队任务
    return cfg

def task_list():
    with _dl_queue_lock:
        queue = list(_dl_queue)
    def sort_key(entry):
        aid, t = entry
        if t.get("status") == "downloading":
            return (0, t.get("created_at") or 0)
        if aid in queue:
            return (1, queue.index(aid))
        return (2, -(t.get("created_at") or 0))
    out = []
    for aid, t in sorted(tasks.items(), key=sort_key):
        status = {"downloading": "downloading", "done": "completed", "paused": "paused",
                  "pending": "pending",
                  "error": "failed", "cancelled": "cancelled"}.get(t.get("status"), t.get("status"))
        out.append({"id": aid, "task_id": aid, "aweme_id": aid, "desc": t.get("title", ""),
                    "display_name": t.get("title", ""), "progress": t.get("progress", 0),
                    "status": status, "error": t.get("error", ""),
                    "message": t.get("error", ""), "total": 1,
                    "queue_position": queue.index(aid) + 1 if aid in queue else 0,
                    "queue_total": len(queue),
                    "skipped": bool(t.get("skipped")),
                    "file_path": t.get("file_path", ""),
                    "completed": 1 if status == "completed" else 0})
    return out

_MEDIA_EXTS = {".mp4": "video", ".mov": "video", ".mkv": "video", ".webm": "video",
               ".jpg": "image", ".jpeg": "image", ".png": "image", ".webp": "image",
               ".mp3": "audio", ".m4a": "audio"}

def history_items():
    """本地文件列表：library 记录展开全部文件 + 扫描下载目录补齐未记录文件。"""
    out, seen_paths = [], set()
    for rec in get_library():
        files = [f for f in (rec.get("files") or []) if f]
        for i, f in enumerate(files):
            seen_paths.add(os.path.normpath(f))
            ext = os.path.splitext(f)[1].lower()
            out.append({"id": rec.get("aweme_id", "") if i == 0 else f"{rec.get('aweme_id','')}:{i}",
                        "aweme_id": rec.get("aweme_id", ""),
                        "filename": os.path.basename(f),
                        "title": rec.get("title", ""), "path": f, "file_path": f,
                        "author": rec.get("author", ""), "desc": rec.get("title", ""),
                        "size": os.path.getsize(f) if os.path.exists(f) else (rec.get("size", 0) if i == 0 else 0),
                        "file_size": os.path.getsize(f) if os.path.exists(f) else 0,
                        "timestamp": rec.get("downloaded_at") or 0,
                        "create_time": rec.get("downloaded_at") or 0,
                        "file_type": _MEDIA_EXTS.get(ext, "video"),
                        "media_type": _MEDIA_EXTS.get(ext, "video"),
                        "cover": rec.get("cover") or "", "author_id": "",
                        "exists": os.path.exists(f)})
    # 扫描下载目录（手动放进去/旧版本下载的文件也能在软件里播放定位）
    cfg = get_config()
    roots = {str(DL_DIR), str(cfg.get("download_dir") or DL_DIR)}
    scanned = []
    for root in roots:
        try:
            for dirpath, _dirs, names in os.walk(root):
                for name in names:
                    ext = os.path.splitext(name)[1].lower()
                    if ext not in _MEDIA_EXTS:
                        continue
                    f = os.path.join(dirpath, name)
                    if os.path.normpath(f) in seen_paths:
                        continue
                    seen_paths.add(os.path.normpath(f))
                    scanned.append(f)
        except OSError:
            continue
    scanned.sort(key=lambda f: os.path.getmtime(f) if os.path.exists(f) else 0,
                 reverse=True)
    for f in scanned[:1000]:
        name = os.path.basename(f)
        m = re.search(r"_(\d{10,})\.[^.]+$", name)
        author = os.path.basename(os.path.dirname(f))
        out.append({"id": m.group(1) if m else f, "aweme_id": m.group(1) if m else "",
                    "filename": name, "title": os.path.splitext(name)[0],
                    "path": f, "file_path": f,
                    "author": author if author not in ("downloads", "") else "",
                    "desc": os.path.splitext(name)[0],
                    "size": os.path.getsize(f), "file_size": os.path.getsize(f),
                    "timestamp": int(os.path.getmtime(f)),
                    "create_time": int(os.path.getmtime(f)),
                    "file_type": _MEDIA_EXTS[os.path.splitext(f)[1].lower()],
                    "media_type": _MEDIA_EXTS[os.path.splitext(f)[1].lower()],
                    "cover": "", "author_id": "", "exists": True})
    out.sort(key=lambda x: x.get("timestamp") or 0, reverse=True)
    return out

# ---------- 扫码登录（原版 login_window 轮询逻辑的 Web 等价实现） ----------
# 原版：WebView 打开登录页 -> 700ms~1s 轮询 Cookie -> 检测到登录 Cookie 后校验
# -> 校验被拒回退已校验 Cookie（伪代码补充 §3）。
# 维护版无 WebView，改走抖音 passport 二维码接口：取码 -> 前端展示 -> 后端轮询
# check_qrconnect -> 确认后收集 Set-Cookie -> verify（profile/self）-> 保存为账号。
# 云端 IP 可能被 passport 风控，错误会透传；需 Gao 本机实测。
def _passport_request(url, cookies):
    headers = {"User-Agent": UA, "Referer": "https://www.douyin.com/",
               "Accept": "application/json, text/plain, */*"}
    if cookies:
        headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            body, set_cookies, status = r.read(), r.headers.get_all("Set-Cookie") or [], r.status
    except urllib.error.HTTPError as e:
        body, set_cookies, status = e.read(), e.headers.get_all("Set-Cookie") or [], e.code
    for sc in set_cookies:
        m = re.match(r"([^=;]+)=([^;]*)", sc)
        if m and m.group(2):
            cookies[m.group(1).strip()] = m.group(2).strip()
    try:
        return status, json.loads(body.decode("utf-8", "ignore"))
    except Exception:
        return status, {"raw": body[:200].decode("utf-8", "ignore")}

def qr_login_start():
    import uuid
    cookies = {}
    anon = anonymous_cookie()
    if anon:
        cookies.update(parse_cookie(anon))
    params = {"aid": "6383", "account_sdk_source": "sso", "sdk_version": "2.2.5",
              "language": "zh", "verifyFp": "", "fp": "",
              "target": "https://www.douyin.com/", "need_logo": "false",
              "is_new_login": "1", "is_from_iesaccountsaas": "1"}
    url = "https://login.douyin.com/passport/web/get_qrcode/?" + urllib.parse.urlencode(params)
    status, data = _passport_request(url, cookies)
    inner = data.get("data") or {}
    token = inner.get("token") or data.get("token") or ""
    qrcode = inner.get("qrcode") or inner.get("qrcode_url") or ""
    if not token:
        raise ValueError(f"获取登录二维码失败（HTTP {status}，"
                         f"{data.get('message') or inner.get('description') or 'passport 接口未返回 token'}）。"
                         "云端/代理 IP 可能被风控，请在本机重试，或用粘贴 Cookie 登录")
    if qrcode and not qrcode.startswith(("http", "data:")):
        qrcode = "data:image/png;base64," + qrcode
    sid = uuid.uuid4().hex
    qr_sessions[sid] = {"token": token, "cookies": cookies, "status": "waiting",
                        "message": "请用抖音 App 扫码登录", "created": time.time(),
                        "verified_cookie": ""}
    return {"session_id": sid, "qrcode": qrcode, "message": "请用抖音 App 扫码登录"}

def qr_login_poll(sid):
    sess = qr_sessions.get(sid)
    if not sess:
        raise ValueError("登录会话不存在或已过期，请重新扫码")
    if sess["status"] in ("success", "error", "cancelled"):
        return sess
    if time.time() - sess["created"] > 300:
        sess.update(status="error", message="登录超时（5 分钟），请重试")
        return sess
    params = {"aid": "6383", "account_sdk_source": "sso", "sdk_version": "2.2.5",
              "language": "zh", "token": sess["token"], "is_new_login": "1",
              "is_from_iesaccountsaas": "1", "target": "https://www.douyin.com/"}
    url = "https://login.douyin.com/passport/web/check_qrconnect/?" + urllib.parse.urlencode(params)
    status, data = _passport_request(url, sess["cookies"])
    inner = data.get("data") or {}
    # passport 状态：1 等待扫码 2 已扫码待确认 3 已确认 4 过期 5 取消（推断，以实测为准）
    code = str(inner.get("status") or data.get("error_code") or "")
    desc = inner.get("description") or data.get("message") or ""
    if code == "2":
        sess.update(status="scanned", message="已扫码，请在手机上确认登录")
    elif code == "3" or sess["cookies"].get("sessionid"):
        cookie_str = "; ".join(f"{k}={v}" for k, v in sess["cookies"].items())
        try:
            me = fetch_self(cookie_str)  # final cookie verified
            cfg = upsert_account(get_config(), cookie_str, me)
            save_json(CONFIG_FILE, cfg)
            sess.update(status="success", message=f"登录成功：{me.get('nickname') or ''}",
                        nickname=me.get("nickname") or "", sec_uid=me.get("sec_uid") or "")
        except Exception as e:
            if sess.get("verified_cookie"):  # 校验被拒回退已校验 Cookie（原版逻辑）
                sess.update(status="success", message="登录成功（使用已校验 Cookie）")
            else:
                sess.update(status="error",
                            message=f"已检测到登录 Cookie，但校验失败：{e}。可改用粘贴 Cookie 登录")
    elif code in ("4", "5"):
        sess.update(status="error", message=desc or "二维码已过期或已取消，请重试")
    else:
        sess.update(status="waiting", message=desc or "请用抖音 App 扫码登录")
    return sess


# ---------- v1.2.0 新功能模块（订阅/媒体库/写操作/主页/通知/搜索增强等） ----------
try:
    import features_v120 as _f120
    _f120.init(globals())
    _f120_error = ""
except Exception as _e:  # 模块缺失/损坏时不拖垮主功能，新接口明确报错
    _f120 = None
    _f120_error = str(_e)

# ---------- v1.3.0 私信媒体模块（会话/历史/媒体保存/导出/实时监听） ----------
try:
    import dm_v130 as _dm
    _dm.init(globals())
    _dm_error = ""
except Exception as _e:  # 私信模块坏了只影响私信接口，不拖垮主功能
    _dm = None
    _dm_error = str(_e)

# ---------- v1.3.2 内置一键自检（本机登录态跑只读接口+脱敏报告） ----------
try:
    import selfcheck_v132 as _selfcheck
    _selfcheck.init(globals())
    _selfcheck_error = ""
except Exception as _e:  # 自检模块坏了只影响自检，不拖垮主功能
    _selfcheck = None
    _selfcheck_error = str(_e)

# ---------- Web 服务 ----------
def _frontend_missing_html():
    """前端 dist/ 缺失时的人话指引页（v1.4.0）。

    普通用户多半是下载了源码包或解压错了文件：直接指引去 GitHub
    Releases 下载 DouCang.exe 成品双击运行；开发者自建前端的命令
    放最后作小字，不再甩 JSON 报错。"""
    return """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>抖藏 DouCang - 还差一步</title>
<style>body{font-family:system-ui,"Microsoft YaHei",sans-serif;
background:#111827;color:#e5e7eb;margin:0;padding:48px 20px}
.card{max-width:560px;margin:0 auto;background:#1f2937;
border-radius:16px;padding:32px}h1{font-size:22px;margin:0 0 12px}
p{line-height:1.7;color:#d1d5db}a.btn{display:inline-block;
background:#fe2c55;color:#fff;text-decoration:none;padding:12px 22px;
border-radius:10px;font-weight:600;margin:12px 0}
small{color:#9ca3af;line-height:1.6;display:block;margin-top:20px}
code{background:#111827;padding:2px 6px;border-radius:6px}</style>
</head><body><div class="card">
<h1>抖藏还没准备好（界面文件缺失）</h1>
<p>你打开的这份是源码版，缺少已经打包好的界面，所以暂时没法用。
不用折腾配置，直接下载成品版即可：</p>
<a class="btn" href="https://github.com/yunsheng7788/doucang/releases">
去下载 DouCang.exe（最新版）</a>
<p>下载后双击 <b>DouCang.exe</b> 就能打开抖藏，登录和下载都在软件里完成。</p>
<small>开发者自建前端：在 frontend/ 目录执行
<code>npm ci --ignore-scripts &amp;&amp; npm run build</code>，
构建产物放到 dist/ 后刷新本页。</small>
</div></body></html>"""



def _cache_stats():
    with _img_cache_lock:
        img_bytes=sum(len(v[1]) for v in _img_cache.values()); img_n=len(_img_cache)
    with _cache_lock:
        resp_n=len(_resp_cache)
    return {"success":True,"total_bytes":img_bytes,
            "items":[{"name":"封面/头像图片缓存","bytes":img_bytes,"count":img_n},
                     {"name":"接口短时缓存","bytes":0,"count":resp_n}]}
def _cache_clear():
    st=_cache_stats()
    with _img_cache_lock: _img_cache.clear()
    with _cache_lock: _resp_cache.clear()
    return {"success":True,"message":"缓存已清理（不含登录态与已下载文件）","freed_bytes":st["total_bytes"]}

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # 本地 keep-alive，封面/接口复用连接
    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def fail(self, e):
        # 程序内部异常（KeyError 等）不把 Python 原文抛给用户，改人话；
        # 详情打到服务端日志方便排查。ValueError 是我们写好的业务提示，透传。
        if isinstance(e, (KeyError, IndexError, TypeError, AttributeError)):
            print(f"[douyin] 内部字段异常 {type(e).__name__}: {e!r}",
                  file=sys.stderr)
            msg = "接口返回的数据格式变了，这块暂时解析不了，请稍后重试；" \
                  "反复出现请截图反馈"
        else:
            msg = str(e)
        need_verify = bool(getattr(e, "need_verify", False)) or \
            "verify_check" in msg
        need_login = (not need_verify) and \
            any(k in msg for k in ("Cookie", "sec_uid", "登录"))
        payload = {"success": False, "message": msg, "error": msg,
                   "need_login": need_login, "need_verify": need_verify}
        if need_verify:
            payload["error_kind"] = getattr(e, "error_kind", "verify_check")
            payload["verify_url"] = getattr(e, "verify_url", "") or \
                search_verify_url(getattr(e, "keyword", ""),
                                  getattr(e, "search_type", "general"))
        self.send_json(payload)

    def _capture_gone(self):
        """语音条抓包下线提示（v1.4.0）：旧版前端/脚本打过来时
        给人话 410，不再启动任何代理。"""
        return self.send_json(
            {"success": False, "error_kind": "capture_removed",
             "message": "语音条抓包功能已下线：抖音已锁定证书、抓不到"
                        "原声了。请更新到最新版抖藏，评论区语音条"
                        "有新办法时会再通知。"}, 410)

    # ----- 静态前端 dist/ -----
    def serve_static(self, path):
        dist = _STATIC_ROOT / "dist"
        rel = urllib.parse.unquote(path).lstrip("/") or "index.html"
        target = (dist / rel).resolve()
        if not str(target).startswith(str(dist.resolve())) or not target.is_file():
            target = dist / "index.html"  # SPA 回退
        if not target.is_file():
            # dist 缺失（多半是直接跑源码/解压了源码包）：回人话
            # HTML 指引去 Releases 下成品，不要 JSON 报错（v1.4.0）
            body = _frontend_missing_html().encode("utf-8")
            self.send_response(503)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)
            return
        data = target.read_bytes()
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") or "javascript" in ctype else ""))
        self.send_header("Content-Length", str(len(data)))
        if "/assets/" in path:
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        else:
            self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    # ----- 媒体代理（防盗链，支持 Range 播放） -----
    def media_proxy(self, query):
        url = (query.get("url") or [""])[0]
        if not re.match(r"https?://", url):
            self.send_json({"success": False, "message": "只允许 http/https 媒体地址"}, 400)
            return
        is_range = bool(self.headers.get("Range"))
        if not is_range:
            with _img_cache_lock:
                hit = _img_cache.get(url)
            if hit:
                ctype, data = hit
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(data)
                return
        headers = {"User-Agent": UA, "Referer": "https://www.douyin.com/",
                   "Accept-Encoding": "identity"}
        cookie = current_cookie(get_config())
        if cookie:
            headers["Cookie"] = cookie
        if is_range:
            headers["Range"] = self.headers["Range"]
        # v1.4.7 音乐 CDN 常拒带 Cookie/Referer 的请求：403 时换
        # 无 Cookie、无 Referer 变体重试，候选链之外再多一层兜底
        variants = [headers,
                    {k: v for k, v in headers.items() if k != "Cookie"},
                    {"User-Agent": UA, "Accept-Encoding": "identity",
                     **({"Range": headers["Range"]} if "Range" in headers else {})}]
        last_http_err = None
        for _vi, _hdrs in enumerate(variants):
            req = urllib.request.Request(url, headers=_hdrs)
            try:
                r = urllib.request.urlopen(req, timeout=30)
                break
            except urllib.error.HTTPError as e:
                last_http_err = e
                if _vi == len(variants) - 1:
                    host = urllib.parse.urlparse(url).hostname or ""
                    self.send_json({"success": False,
                        "message": f"媒体代理失败：上游 {host} 返回 HTTP {e.code}"}, 502)
                    return
            except Exception as e:
                if _vi == len(variants) - 1:
                    host = urllib.parse.urlparse(url).hostname or ""
                    self.send_json({"success": False,
                        "message": f"媒体代理失败：上游 {host} {type(e).__name__}"}, 502)
                    return
        try:
            with r:
                ctype = r.headers.get("Content-Type") or "application/octet-stream"
                if ctype.lower().startswith(("text/html", "application/json")):
                    host = urllib.parse.urlparse(url).hostname or ""
                    self.send_json({"success": False,
                        "message": f"媒体代理失败：上游 {host} 返回 {ctype} 非媒体"}, 502)
                    return
                length = r.headers.get("Content-Length")
                # 小图片整包读入并缓存（封面/头像），视频仍流式转发不转码
                if not is_range and ctype.startswith("image/") and \
                        length and int(length) <= 2 * 1024 * 1024:
                    data = r.read()
                    with _img_cache_lock:
                        if len(_img_cache) > 500:
                            _img_cache.clear()
                        _img_cache[url] = (ctype, data)
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "public, max-age=86400")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(r.status)
                for h in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                    if r.headers.get(h):
                        self.send_header(h, r.headers[h])
                if not r.headers.get("Accept-Ranges"):
                    self.send_header("Accept-Ranges", "bytes")
                if not length:
                    self.send_header("Connection", "close")
                self.end_headers()
                try:
                    while True:
                        chunk = r.read(1024 * 128)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # 播放器拖动进度条会主动断开，正常
        except urllib.error.HTTPError as e:
            host = urllib.parse.urlparse(url).hostname or ""
            hint = ("（CDN 直链被拒，前端会自动换备用地址/降档重试）"
                    if e.code in (403, 404) else "")
            try:
                self.send_json({"success": False,
                                "message": f"媒体代理失败：上游 {host} 返回 HTTP {e.code}{hint}"},
                               502)
            except Exception:
                pass
        except Exception as e:
            try:
                self.send_json({"success": False, "message": f"媒体代理失败：{e}"}, 502)
            except Exception:
                pass

    def local_file(self, query):
        """内置播放本地文件：Range 分段流，拖动进度条秒响应。
        只允许下载目录内或 library 记录过的文件，防任意路径读取。"""
        raw = (query.get("path") or [""])[0]
        target = Path(raw).expanduser()
        try:
            target = target.resolve()
        except Exception:
            target = Path(raw)
        cfg = get_config()
        roots = [DL_DIR.resolve()]
        try:
            roots.append(Path(cfg.get("download_dir") or DL_DIR).resolve())
        except Exception:
            pass
        in_root = any(str(target).startswith(str(r) + os.sep) or target == r
                      for r in roots)
        in_library = any(os.path.normpath(f) == os.path.normpath(str(target))
                         for rec in get_library() for f in (rec.get("files") or []))
        if not (in_root or in_library):
            return self.send_json({"success": False,
                                   "message": "只允许播放下载目录内的文件"}, 403)
        if not target.is_file():
            return self.send_json({"success": False,
                                   "message": f"文件不存在：{target}"}, 404)
        size = target.stat().st_size
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        start, end, status = 0, size - 1, 200
        range_header = self.headers.get("Range") or ""
        m = re.match(r"bytes=(\d*)-(\d*)", range_header)
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:  # suffix range
                start = max(0, size - int(m.group(2)))
            end = min(end, size - 1)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Disposition", "inline")
        self.end_headers()
        try:
            with open(target, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(1024 * 256, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path, query = parsed.path, urllib.parse.parse_qs(parsed.query)
        try:
            if path == "/media-proxy":
                return self.media_proxy(query)
            if path == "/local-file":
                return self.local_file(query)
            if path == "/api/health":
                return self.send_json({"success": True, "service": "better-douyin-maintained",
                                       "version": APP_VERSION, "mode": "real-backend",
                                       "desktop": _is_desktop_backend()})
            if path == "/api/app/update/check":
                return self.send_json(check_latest_release())
            if path == "/api/app/config":
                return self.send_json(app_config())
            if path in ("/api/app/cache/stats","/api/app/cache"):
                return self.send_json(_cache_stats())
            if path in ("/api/app/account", "/api/app/accounts/status"):
                # CK 过期检测统一入口（带缓存，force=1 手动强制重查）；
                # 旧 /api/app/account 兼容字段一并返回，左下角/账号管理/自检同源。
                force = (query.get("force") or ["0"])[0] in ("1", "true")
                result = account_status(force=force)
                result["expires_at"] = None
                result["account"] = {
                    "nickname": result.get("nickname", ""),
                    "sec_uid": result.get("sec_uid", ""),
                    "unique_id": result.get("unique_id", ""),
                    "avatar_thumb": result.get("avatar_thumb", ""),
                } if result.get("sec_uid") else None
                return self.send_json(result)
            if path in ("/api/app/recommended", "/api/app/liked", "/api/app/collected"):
                kind = {"recommended": "feed", "liked": "liked", "collected": "collected"}[path.rsplit("/", 1)[1]]
                cfg = get_config()
                cursor = (query.get("cursor") or ["0"])[0]
                count = int((query.get("count") or ["20"])[0])
                if kind != "feed" and not current_sec_uid(cfg) and current_cookie(cfg):
                    me = fetch_self(current_cookie(cfg))  # 自动补 sec_uid
                    cfg = upsert_account(cfg, current_cookie(cfg), me)
                    save_json(CONFIG_FILE, cfg)
                result = fetch_list(kind, current_cookie(cfg), current_sec_uid(cfg),
                                    str(cursor), count)
                videos = [video_info(x) for x in result["items"]]
                return self.send_json({"success": True, "videos": videos, "data": videos,
                                       "count": len(videos),
                                       "cursor": int(result["cursor"]) if str(result["cursor"]).isdigit() else 0,
                                       "cursor_str": str(result["cursor"]),
                                       "has_more": result["has_more"]})
            if path == "/api/app/accounts":
                cfg = get_config()
                return self.send_json({"success": True, "accounts": public_accounts(cfg),
                                       "current_sec_uid": current_sec_uid(cfg)})
            if path == "/api/app/search-user":
                cfg = get_config()
                users = fetch_search_user((query.get("keyword") or [""])[0],
                                          current_cookie(cfg) or anonymous_cookie())
                return self.send_json({"success": True, "type": "multiple",
                                       "users": users, "user": users[0] if users else None})
            if path == "/api/app/user-detail":
                cfg = get_config()
                sec = (query.get("sec_uid") or [""])[0] or current_sec_uid(cfg)
                if not sec:
                    return self.send_json({"success": False, "need_login": True,
                                           "message": "尚未登录，请先在设置里扫码登录"})
                user = fetch_user_detail(sec, current_cookie(cfg) or anonymous_cookie())
                return self.send_json({"success": True, "user": user})
            if path == "/api/app/liked-authors":
                cfg = get_config()
                if not current_sec_uid(cfg) and current_cookie(cfg):
                    me = fetch_self(current_cookie(cfg))
                    cfg = upsert_account(cfg, current_cookie(cfg), me)
                    save_json(CONFIG_FILE, cfg)
                authors = fetch_liked_authors(current_cookie(cfg), current_sec_uid(cfg))
                return self.send_json({"success": True, "data": authors,
                                       "count": len(authors)})
            if path == "/api/app/user-videos":
                cfg = get_config()
                result = fetch_user_videos((query.get("sec_uid") or [""])[0],
                                           current_cookie(cfg) or anonymous_cookie(),
                                           (query.get("cursor") or ["0"])[0],
                                           int((query.get("count") or ["20"])[0]),
                                           prefer_webview=True)
                videos = [video_info(x) for x in result["items"]]
                return self.send_json({"success": True, "videos": videos,
                                       "has_more": result["has_more"],
                                       "cursor": int(result["cursor"]) if result["cursor"].isdigit() else 0,
                                       "cursor_str": result["cursor"],
                                       "total_count": len(videos)})
            if path == "/api/app/bgm-refresh":
                # BGM 深查：同源详情 + music/detail 取新鲜地址，
                # 探活后只回真能播的；任一来源失败不拖垮整单
                # （见 refresh_bgm_candidates）
                return self.send_json(refresh_bgm_candidates(
                    (query.get("aweme_id") or [""])[0],
                    (query.get("music_id") or [""])[0],
                    current_cookie(get_config())))
            if path == "/api/app/comments":
                cfg = get_config()
                result = fetch_comments((query.get("aweme_id") or [""])[0],
                                        current_cookie(cfg) or anonymous_cookie(),
                                        (query.get("cursor") or ["0"])[0],
                                        int((query.get("count") or ["20"])[0]),
                                        (query.get("insert_ids") or [""])[0])
                return self.send_json({"success": True, **result,
                                       "cursor": int(result["cursor"]) if result["cursor"].isdigit() else 0,
                                       "cursor_str": result["cursor"]})
            if path == "/api/app/comment-replies":
                cfg = get_config()
                result = fetch_comment_replies((query.get("aweme_id") or [""])[0],
                                               (query.get("cid") or [""])[0],
                                               current_cookie(cfg) or anonymous_cookie(),
                                               (query.get("cursor") or ["0"])[0],
                                               int((query.get("count") or ["20"])[0]))
                return self.send_json({"success": True, **result,
                                       "cursor": int(result["cursor"]) if result["cursor"].isdigit() else 0,
                                       "cursor_str": result["cursor"]})
            if path == "/api/app/collected-mixes":
                cfg = get_config()
                result = fetch_collected_mixes(current_cookie(cfg),
                                               (query.get("cursor") or ["0"])[0],
                                               int((query.get("count") or ["20"])[0]))
                return self.send_json({"success": True, "data": result["items"],
                                       "count": len(result["items"]),
                                       "cursor": int(result["cursor"]) if result["cursor"].isdigit() else 0,
                                       "cursor_str": result["cursor"],
                                       "has_more": result["has_more"]})
            if path == "/api/app/mix-videos":
                cfg = get_config()
                result = fetch_mix_videos((query.get("mix_id") or [""])[0],
                                          current_cookie(cfg) or anonymous_cookie(),
                                          (query.get("cursor") or ["0"])[0],
                                          int((query.get("count") or ["20"])[0]))
                videos = [video_info(x) for x in result["items"]]
                return self.send_json({"success": True, "data": videos,
                                       "count": len(videos),
                                       "cursor": int(result["cursor"]) if result["cursor"].isdigit() else 0,
                                       "cursor_str": result["cursor"],
                                       "has_more": result["has_more"]})
            if path == "/api/app/failed-downloads":
                items = [{k: v for k, v in x.items() if k != "item"} for x in get_failed()]
                return self.send_json({"success": True, "items": items, "data": items,
                                       "count": len(items)})
            if path == "/api/app/login/qr/status":
                sess = qr_login_poll((query.get("session_id") or [""])[0])
                return self.send_json({"success": sess["status"] != "error",
                                       "status": sess["status"], "message": sess["message"],
                                       "cookie_set": sess["status"] == "success",
                                       "nickname": sess.get("nickname", ""),
                                       "sec_uid": sess.get("sec_uid", "")})
            if path == "/api/app/comment-audio/extract-status":
                job = _audio_jobs.get((query.get("job_id") or [""])[0])
                if not job:
                    return self.fail(ValueError("提取任务不存在"))
                return self.send_json({"success": True, **job})
            if path.startswith("/api/app/capture/"):
                return self._capture_gone()
            if path == "/api/app/tasks":
                return self.send_json({"success": True, "tasks": task_list()})
            if path == "/api/app/history":
                items = history_items()
                return self.send_json({"success": True, "items": items, "data": items,
                                       "total": len(items),
                                       "totalSize": sum(i["size"] for i in items),
                                       "latest": items[0] if items else None})
            if path == "/api/config":
                cfg = get_config()
                return self.send_json({"has_cookie": bool(cfg.get("cookie")),
                                       "sec_uid": cfg.get("sec_uid", ""),
                                       "download_dir": cfg.get("download_dir", str(DL_DIR))})
            if path == "/api/library":
                return self.send_json({"items": get_library()})
            if path == "/api/tasks":
                return self.send_json({"tasks": tasks})
            if path.startswith("/api/app/selfcheck/"):
                if _selfcheck is None:
                    return self.fail(ValueError(
                        "v1.3.2 自检模块不可用：" + _selfcheck_error))
                result = _selfcheck.handle_get(path, query)
                if result is not None:
                    return self.send_json(result)
            if path.startswith("/api/app/messages/"):
                if _dm is None:
                    return self.fail(ValueError(
                        "v1.3.0 私信模块不可用：" + _dm_error))
                result = _dm.handle_get(path, query)
                if result is not None:
                    return self.send_json(result)
            if path.startswith("/api/app/"):
                if _f120 is None:
                    return self.fail(ValueError(
                        "v1.2.0 功能模块不可用：" + _f120_error))
                result = _f120.handle_get(path, query)
                if result is not None:
                    return self.send_json(result)
            if path.startswith("/api/"):
                return self.send_json({"success": False, "message": "not found"}, 404)
            return self.serve_static(path)
        except Exception as e:
            return self.fail(e)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            body = self.read_json()
            cfg = get_config()
            cookie = current_cookie(cfg)
            if path.startswith("/api/app/selfcheck/"):
                if _selfcheck is None:
                    return self.fail(ValueError(
                        "v1.3.2 自检模块不可用：" + _selfcheck_error))
                result = _selfcheck.handle_post(path, body)
                if result is not None:
                    return self.send_json(result)
            if path.startswith("/api/app/messages/"):
                if _dm is None:
                    return self.fail(ValueError(
                        "v1.3.0 私信模块不可用：" + _dm_error))
                result = _dm.handle_post(path, body)
                if result is not None:
                    return self.send_json(result)
            if path.startswith("/api/app/"):
                if _f120 is not None:
                    result = _f120.handle_post(path, body)
                    if result is not None:
                        return self.send_json(result)
                elif path in ("/api/app/subscriptions/add",
                              "/api/app/subscriptions/remove",
                              "/api/app/subscriptions/settings",
                              "/api/app/subscriptions/check-now",
                              "/api/app/library/delete",
                              "/api/app/library/duplicates/clean",
                              "/api/app/action/like", "/api/app/action/collect",
                              "/api/app/action/follow",
                              "/api/app/action/comment",
                              "/api/app/profile/edit",
                              "/api/app/profile/work-action",
                              "/api/app/collections/create",
                              "/api/app/collections/rename",
                              "/api/app/collections/move",
                              "/api/app/collections/download",
                              "/api/app/comments/export",
                              "/api/app/comments/images-download"):
                    return self.fail(ValueError(
                        "v1.2.0 功能模块不可用：" + _f120_error))
            if path == "/api/app/search-verify-done":
                # 验证完成：合并验证窗口收获的 Cookie（身份票据刷新）
                # + 清搜索缓存/冷却，前端随后自动重试原搜索。
                # 此前只解除冷却、后端仍用旧 Cookie，验证窗内能搜、
                # 关窗重试仍被 verify_check 拦（Gao 实测）。
                changed = merge_verify_cookies(
                    str(body.get("cookie") or ""))
                return self.send_json({
                    "success": True, "merged_cookies": changed,
                    "verify_diag": verify_diag_text(),
                    "harvested_keys": _last_verify_diag["harvested_keys"],
                    "changed_keys": _last_verify_diag["changed_keys"],
                    "message": "验证状态已同步，正在重试搜索（"
                               + verify_diag_text() + "）"})
            if path in ("/api/app/cache/clear","/api/app/cache/clean"):
                return self.send_json(_cache_clear())
            if path == "/api/app/config":
                save_app_config(body)
                return self.send_json({"success": True, "message": "已保存", "config": app_config()})
            if path == "/api/app/parse":
                aid = resolve_link(body.get("text") or body.get("link") or body.get("url") or "")
                item = fetch_detail(aid, cookie)
                return self.send_json({"success": True, "type": "video", "video": video_info(item)})
            if path == "/api/app/parse-batch":
                links = extract_links(body.get("text") or "")
                if not links:
                    return self.fail(ValueError("没提取到抖音链接，粘贴分享文案或每行一条链接再试"))
                links = links[:50]
                downloaded = downloaded_aweme_ids()
                def _parse_one(link):
                    try:
                        aid = resolve_link(link)
                        item = fetch_detail(aid, cookie)
                        return {"link": link, "video": video_info(item),
                                "already_downloaded": aid in downloaded}
                    except Exception as e:
                        return {"link": link, "error": str(e)}
                with ThreadPoolExecutor(max_workers=4) as ex:
                    results = list(ex.map(_parse_one, links))
                videos, seen_ids, failures = [], set(), []
                for r in results:
                    if r.get("video"):
                        vid = r["video"]["aweme_id"]
                        if vid in seen_ids:
                            continue
                        seen_ids.add(vid)
                        videos.append(r["video"])
                    else:
                        failures.append({"link": r["link"], "error": r.get("error", "")})
                return self.send_json({"success": bool(videos), "videos": videos,
                                       "count": len(videos), "total_links": len(links),
                                       "failures": failures,
                                       "message": f"提取 {len(links)} 条链接，解析成功 {len(videos)} 个"
                                                  + (f"，失败 {len(failures)} 条" if failures else "")})
            if path == "/api/app/accounts/add":
                new_cookie = str(body.get("cookie") or "").strip()
                if "sessionid" not in parse_cookie(new_cookie):
                    return self.send_json({"success": False, "blocked": False,
                                           "message": "Cookie 缺少 sessionid，请确认已登录抖音网页版后完整复制"})
                me = fetch_self(new_cookie)
                cfg = upsert_account(cfg, new_cookie, me)
                save_json(CONFIG_FILE, cfg)
                _clear_account_status_cache()
                return self.send_json({"success": True, "message": "账号添加成功并已切换",
                                       "nickname": me.get("nickname") or "",
                                       "sec_uid": me.get("sec_uid") or "",
                                       "avatar_thumb": me.get("avatar_thumb") or ""})
            if path == "/api/app/accounts/switch":
                sec = str(body.get("sec_uid") or "")
                if not any(a.get("sec_uid") == sec for a in _accounts(cfg)):
                    return self.fail(ValueError("账号不存在，请先添加"))
                cfg["current_sec_uid"] = sec
                _sync_legacy(cfg)
                save_json(CONFIG_FILE, cfg)
                _clear_account_status_cache()
                acc = current_account(cfg)
                return self.send_json({"success": True, "message": "已切换账号",
                                       "nickname": (acc or {}).get("nickname", ""),
                                       "sec_uid": sec})
            if path == "/api/app/accounts/delete":
                sec = str(body.get("sec_uid") or "")
                cfg["accounts"] = [a for a in _accounts(cfg) if a.get("sec_uid") != sec]
                if cfg.get("current_sec_uid") == sec:
                    cfg["current_sec_uid"] = cfg["accounts"][0]["sec_uid"] if cfg["accounts"] else ""
                if cfg["accounts"]:
                    _sync_legacy(cfg)
                else:
                    cfg.update({"cookie": "", "sec_uid": "", "nickname": ""})
                save_json(CONFIG_FILE, cfg)
                _clear_account_status_cache()
                return self.send_json({"success": True, "message": "已删除账号"})
            if path == "/api/app/accounts/refresh":
                sec = str(body.get("sec_uid") or current_sec_uid(cfg))
                acc = next((a for a in _accounts(cfg) if a.get("sec_uid") == sec), None)
                if not acc or not acc.get("cookie"):
                    return self.fail(ValueError("账号不存在或没有 Cookie"))
                me = fetch_self(acc["cookie"])
                acc.update({"nickname": me.get("nickname") or acc.get("nickname", ""),
                            "avatar_thumb": me.get("avatar_thumb") or acc.get("avatar_thumb", ""),
                            "unique_id": me.get("unique_id") or acc.get("unique_id", ""),
                            "is_valid": True})
                _sync_legacy(cfg)
                save_json(CONFIG_FILE, cfg)
                _clear_account_status_cache()
                return self.send_json({"success": True, "message": "资料已刷新",
                                       "account": public_accounts(cfg)[0] if public_accounts(cfg) else None,
                                       "accounts": public_accounts(cfg),
                                       "current_sec_uid": current_sec_uid(cfg)})
            if path == "/api/app/logout":
                acc = current_account(cfg)
                if acc:
                    acc["cookie"] = ""
                    acc["is_valid"] = False
                cfg["cookie"] = ""
                save_json(CONFIG_FILE, cfg)
                _clear_account_status_cache()
                return self.send_json({"success": True, "message": "已清除当前账号 Cookie"})
            if path == "/api/app/login/qr/start":
                return self.send_json({"success": True, **qr_login_start()})
            if path == "/api/app/login/qr/cancel":
                sess = qr_sessions.get(str(body.get("session_id") or ""))
                if sess:
                    sess.update(status="cancelled", message="已取消登录")
                return self.send_json({"success": True, "message": "已取消"})
            if path == "/api/app/download-user":
                sec = str(body.get("sec_uid") or "")
                nickname = str(body.get("nickname") or "")
                want = int(body.get("count") or 0)
                want = want if 0 < want <= 500 else 500
                items, cursor = [], "0"
                while len(items) < want:
                    page = fetch_user_videos(sec, cookie or anonymous_cookie(),
                                             cursor, min(20, want - len(items)))
                    items.extend(page["items"])
                    cursor = page["cursor"]
                    if not page["has_more"] or not page["items"]:
                        break
                if not items:
                    return self.fail(ValueError("该作者没有可下载的作品，或接口被风控"))
                downloaded = downloaded_aweme_ids()
                queued = [it for it in items if str(it["aweme_id"]) not in downloaded]
                for item in queued:
                    enqueue_download(item, cookie)
                skipped = len(items) - len(queued)
                return self.send_json({"success": True,
                                       "message": f"已加入下载队列 {len(queued)} 个作品"
                                                  + (f"，跳过已下载 {skipped} 个" if skipped else ""),
                                       "task_id": (queued or items)[0]["aweme_id"],
                                       "total_videos": len(queued), "skipped": skipped,
                                       "nickname": nickname})
            if path == "/api/app/tasks/pause":
                tid = str(body.get("task_id") or "")
                if tid not in tasks or tasks[tid].get("status") not in ("downloading", "paused", "pending"):
                    return self.fail(ValueError("任务不在下载中，无法暂停"))
                with _dl_queue_lock:
                    if tid in _dl_queue:
                        _dl_queue.remove(tid)  # 排队任务暂停=移出队列，恢复时重新入队
                paused_tasks.add(tid)
                tasks[tid]["status"] = "paused"
                return self.send_json({"success": True, "message": "已暂停"})
            if path == "/api/app/tasks/reorder":
                tid = str(body.get("task_id") or "")
                direction = int(body.get("direction") or 0)
                queue = reorder_queue(tid, direction)
                return self.send_json({"success": True, "message": "队列顺序已调整",
                                       "queue": queue})
            if path == "/api/app/tasks/resume":
                tid = str(body.get("task_id") or "")
                if tid in paused_tasks and tasks.get(tid, {}).get("status") == "paused" \
                        and tid in _dl_jobs:
                    # 排队时暂停的任务：重新入队到队首
                    item, ck, prep = _dl_jobs[tid]
                    enqueue_download(item, ck, prepare=prep, front=True)
                    return self.send_json({"success": True, "message": "已恢复并排到队首"})
                if tid in paused_tasks:
                    paused_tasks.discard(tid)
                    if tid in tasks:
                        tasks[tid]["status"] = "downloading"
                    return self.send_json({"success": True, "message": "已恢复下载"})
                # 进程重启后暂停任务不在内存：用失败记录/任务 item 重新开始（.part 续传）
                rec = next((x for x in get_failed() if x["aweme_id"] == tid), None)
                item = (tasks.get(tid) or {}).get("item") or (rec or {}).get("item")
                if not item:
                    return self.fail(ValueError("任务不存在，无法恢复"))
                enqueue_download(item, cookie, front=True)
                return self.send_json({"success": True, "message": "已重新开始下载（断点续传）"})
            if path == "/api/app/failed-downloads/retry":
                ids = body.get("ids") or ([body["aweme_id"]] if body.get("aweme_id") else None)
                failed = get_failed()
                targets = [x for x in failed if ids is None or x["aweme_id"] in ids]
                if not targets:
                    return self.fail(ValueError("没有可重试的失败下载"))
                for rec in targets:
                    item = rec.get("item")
                    if not item:
                        continue
                    item = dict(item, force_redownload=True)
                    # 原版：下载前刷新详情，水印源重解析（队列 worker 里做）
                    enqueue_download(item, cookie,
                                     prepare=lambda it: fetch_detail(it["aweme_id"], cookie))
                return self.send_json({"success": True,
                                       "message": f"已重试 {len(targets)} 个失败下载",
                                       "count": len(targets)})
            if path == "/api/app/failed-downloads/remove":
                ids = body.get("ids") or ([body["aweme_id"]] if body.get("aweme_id") else None)
                if ids is None:
                    save_json(FAILED_FILE, [])
                else:
                    for aid in ids:
                        remove_failed(str(aid))
                return self.send_json({"success": True, "message": "已移除失败记录"})
            if path == "/api/app/download":
                videos = body.get("videos") or ([body["video"]] if body.get("video") else [])
                if not videos:
                    return self.fail(ValueError("没有要下载的作品"))
                downloaded = downloaded_aweme_ids()
                queued, skipped = [], 0
                for v in videos:
                    item = item_from_video_info(v)
                    if not item["aweme_id"]:
                        continue
                    if item["aweme_id"] in downloaded and not body.get("force"):
                        skipped += 1
                        continue
                    if body.get("force"):
                        item["force_redownload"] = True
                    enqueue_download(item, cookie)
                    queued.append(item["aweme_id"])
                if not queued:
                    return self.send_json({"success": True, "skipped": skipped,
                                           "message": f"已跳过 {skipped} 个已下载作品（重复下载检测）",
                                           "task_id": str(videos[0].get("aweme_id") or ""),
                                           "total_videos": 0})
                return self.send_json({"success": True, "skipped": skipped,
                                       "message": f"已加入下载队列 {len(queued)} 个"
                                                  + (f"，跳过已下载 {skipped} 个" if skipped else ""),
                                       "task_id": queued[0],
                                       "total_videos": len(queued)})
            if path == "/api/app/comment-audio/download":
                result = download_comment_audio(
                    str(body.get("audio_url") or ""), str(body.get("audio_backup_url") or ""),
                    str(body.get("author") or ""), str(body.get("cid") or ""))
                return self.send_json({"success": True,
                                       "message": f"原声已保存：{result['path']}", **result})
            if path == "/api/app/comment-audio/extract-all":
                aweme_id = str(body.get("aweme_id") or "")
                if not aweme_id:
                    return self.fail(ValueError("缺少作品 ID"))
                job_id = f"audio-{int(time.time() * 1000)}"
                _audio_jobs[job_id] = {"status": "running", "found": 0, "downloaded": 0,
                                       "failed": 0, "dir": "", "message": "正在扫描评论区…"}
                threading.Thread(target=extract_all_comment_audio,
                                 args=(aweme_id, cookie or anonymous_cookie(), job_id),
                                 daemon=True).start()
                return self.send_json({"success": True, "job_id": job_id,
                                       "message": "已开始提取全部语音条"})
            if path == "/api/app/comments/raw-export":
                result = export_comment_raw(str(body.get("aweme_id") or ""),
                                            cookie or anonymous_cookie())
                msg = (f"原始数据已导出：{result['path']}；"
                       + (f"检测到 comment_audio 字段，第一页语音条 {result['audio_url_count']} 条"
                          if result["has_comment_audio_field"]
                          else "第一页未检测到 comment_audio 字段，网页接口可能未下发语音条"))
                return self.send_json({"success": True, "message": msg, **result})
            if path.startswith("/api/app/capture/"):
                return self._capture_gone()
            if path == "/api/app/tasks/cancel":
                tid = str(body.get("task_id") or "")
                cancelled_tasks.add(tid)
                paused_tasks.discard(tid)
                with _dl_queue_lock:
                    if tid in _dl_queue:
                        _dl_queue.remove(tid)
                    _dl_jobs.pop(tid, None)
                if tid in tasks:
                    tasks[tid].update(status="cancelled", error="已取消")
                return self.send_json({"success": True, "message": "已取消"})
            if path == "/api/app/tasks/remove":
                tid = str(body.get("task_id") or "")
                tasks.pop(tid, None)
                cancelled_tasks.discard(tid)
                with _dl_queue_lock:
                    if tid in _dl_queue:
                        _dl_queue.remove(tid)
                    _dl_jobs.pop(tid, None)
                return self.send_json({"success": True, "message": "已移除"})
            if path == "/api/app/history/delete":
                aid = str(body.get("id") or body.get("aweme_id") or "")
                with lock:
                    lib = get_library()
                    rec = next((x for x in lib if x["aweme_id"] == aid), None)
                    if body.get("delete_files") and rec:
                        for f in rec.get("files", []):
                            try:
                                os.remove(f)
                            except OSError:
                                pass
                    save_json(LIB_FILE, [x for x in lib if x["aweme_id"] != aid])
                return self.send_json({"success": True, "message": "已删除"})
            if path == "/api/app/history/clear":
                save_json(LIB_FILE, [])
                return self.send_json({"success": True, "message": "已清空记录（文件保留）"})
            if path == "/api/app/open-path":
                target = str(body.get("path") or cfg.get("download_dir") or DL_DIR)
                reveal = bool(body.get("reveal"))
                if reveal and not os.path.exists(target):
                    return self.send_json({"success": False,
                                           "message": f"文件不存在，无法定位：{target}"})
                opened, message = False, ""
                try:
                    if sys.platform.startswith("win"):
                        if reveal and os.path.isfile(target):
                            # 资源管理器打开并选中该文件（不是播放）
                            import subprocess
                            subprocess.Popen(["explorer", "/select,", os.path.normpath(target)])
                            opened, message = True, "已在资源管理器中定位"
                        else:
                            os.startfile(target)  # noqa: S606 本地桌面打开目录
                            opened, message = True, "已打开"
                    elif sys.platform == "darwin":
                        import subprocess
                        subprocess.Popen(["open", "-R", target] if reveal else ["open", target])
                        opened, message = True, "已定位"
                    else:
                        import subprocess
                        folder = target if os.path.isdir(target) else os.path.dirname(target)
                        subprocess.Popen(["xdg-open", folder])
                        opened, message = True, "已打开所在目录"
                except Exception as e:
                    message = f"打开失败：{e}"
                return self.send_json({"success": opened,
                                       "message": message or f"目录：{target}"})
            # ----- 旧版工具接口（兼容） -----
            if path == "/api/config":
                if "cookie" in body:
                    cfg["cookie"] = body["cookie"].strip()
                if "sec_uid" in body:
                    cfg["sec_uid"] = body["sec_uid"].strip()
                if "download_dir" in body and body["download_dir"].strip():
                    cfg["download_dir"] = body["download_dir"].strip()
                save_json(CONFIG_FILE, cfg)
                return self.send_json({"ok": True})
            if path == "/api/self":
                me = fetch_self(cookie)
                cfg["sec_uid"] = me["sec_uid"]
                save_json(CONFIG_FILE, cfg)
                return self.send_json(me)
            if path == "/api/parse":
                aid = resolve_link(body.get("text", ""))
                return self.send_json(fetch_detail(aid, cookie))
            if path == "/api/list":
                return self.send_json(fetch_list(body.get("kind", "liked"), cookie,
                                                 cfg.get("sec_uid", ""),
                                                 str(body.get("cursor", "0")),
                                                 int(body.get("count", 20))))
            if path == "/api/download":
                item = body["item"]
                enqueue_download(item, cookie)
                return self.send_json({"ok": True, "aweme_id": item["aweme_id"]})
            if path == "/api/download_batch":
                for item in body.get("items", []):
                    enqueue_download(item, cookie)
                return self.send_json({"ok": True, "count": len(body.get("items", []))})
            if path == "/api/library/delete":
                aid = body.get("aweme_id")
                with lock:
                    lib = get_library()
                    rec = next((x for x in lib if x["aweme_id"] == aid), None)
                    if body.get("delete_files") and rec:
                        for f in rec.get("files", []):
                            try:
                                os.remove(f)
                            except OSError:
                                pass
                    save_json(LIB_FILE, [x for x in lib if x["aweme_id"] != aid])
                return self.send_json({"ok": True})
            return self.send_json({"success": False, "message": "not found"}, 404)
        except Exception as e:
            return self.fail(e)

def _bg_download(item, cookie):
    try:
        download_item(item, cookie)
    except Exception:
        pass

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8788
    print(f"抖藏 DouCang 已启动：http://127.0.0.1:{port}")
    print("按 Ctrl+C 停止。下载目录：", get_config().get("download_dir"))
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
