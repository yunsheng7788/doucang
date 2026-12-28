"""抖藏 DouCang v1.3.2 内置一键自检。

背景：云端无登录 Cookie 测不了登录态接口，又不能让用户发 Cookie。
自检在用户本机用他自己的登录态一次跑完全部只读接口，逐项给出
通过/失败+原因+耗时，并生成脱敏报告供粘贴反馈，一次修全。

只测只读接口：不点赞/收藏/关注/评论/发私信，不触发订阅自动下载
（订阅项只读拉一位订阅作者最新作品验证通道，不写状态）。
报告绝不含 Cookie、sec_uid、账号 ID、昵称。
"""
import platform
import re
import threading
import time
import uuid
from datetime import datetime

srv = None  # server.py 注入的命名空间

_EXAMPLE_AWEME_ID = "7602962834913927898"  # 示例作品（评论语音教程）
_SEARCH_KEYWORD = "抖音"

_jobs = {}
_jobs_lock = threading.Lock()


def init(ns):
    global srv
    import types
    srv = types.SimpleNamespace(**{k: v for k, v in ns.items()
                                   if not k.startswith("__")})
    return True


# ---------------------------------------------------------------- 脱敏
_SENSITIVE_PATTERNS = [
    # Cookie 键值（sessionid=xxx; UIFID=xxx 等）
    (re.compile(r"(?i)\b(sessionid(?:_ss)?|uifid(?:_temp)?|ttwid|msToken|"
                r"s_v_web_id|verifyFp|passport_csrf_token|sid_tt|uid_tt|"
                r"odin_tt|bd_ticket_guard[^=\s]*|dy_relation_signer|"
                r"cookie)\s*[:=]\s*[^\s;,\"']+"), r"\1=<已脱敏>"),
    # sec_uid 形态
    (re.compile(r"MS4w[A-Za-z0-9_\-]{10,}"), "<sec_uid已脱敏>"),
    # 长数字 ID（账号 uid / 作品 id 等，>=15 位）
    (re.compile(r"\b\d{15,}\b"), "<长ID已脱敏>"),
    # URL 查询串里的 token 类参数
    (re.compile(r"(?i)([?&](?:token|sign|a_bogus|x_bogus|msToken|"
                r"access_key|ticket)=)[^&\s]+"), r"\1<已脱敏>"),
    # 本机路径里的用户名
    (re.compile(r"(?i)([A-Za-z]:\\Users\\)[^\\/\s]+"), r"\1<用户>"),
    (re.compile(r"(/home/)[^/\s]+"), r"\1<用户>"),
]


def sanitize(text):
    """把任意文本里的敏感信息脱敏，报告与界面错误都走这里。"""
    out = str(text or "")
    for pat, repl in _SENSITIVE_PATTERNS:
        out = pat.sub(repl, out)
    return out


def advice_for(error):
    """失败原因 -> 人话建议。"""
    msg = str(error or "")
    low = msg.lower()
    # verify_check 必须最先判：错误文案常同时含登录/Cookie/2483/参数
    # 字样，先判登录会误导用户去扫码（v1.4.11 修复）
    if any(k in low for k in ("antispam", "verify_check", "captcha")) \
            or "人机" in msg:
        return ("被抖音人机验证拦下（verify_check，参数没问题、不用重新"
                "扫码）：到搜索页点「打开验证窗口」完成一次验证后会"
                "自动重试，再自检；别连续重试加重风控")
    if any(k in msg for k in ("登录", "Cookie", "sec_uid", "sessionid")) \
            or "status_code=8" in msg or "2483" in msg:
        return "未登录或登录已过期：到「设置→账号管理」重新扫码登录后再自检"
    if "参数" in msg or "status_code=5" in msg or "status_code=4" in msg:
        return "接口参数问题（多半是抖音改了参数要求）：复制自检报告发给维护者修"
    if "返回 0" in msg or "search_nil" in low or "未搜到" in msg:
        return ("搜索接口返回 0 条（关键词「抖音」应有结果，疑似搜索参数/解析"
                "失效或被静默拦截）：复制自检报告发给维护者对照修")
    if "444" in msg:
        return ("接口 HTTP 444（多为风控或请求参数/签名形状被拒；"
                "主页作品已自动降频+换备用参数重试仍失败）："
                "等几分钟再自检，仍失败就复制自检报告发给维护者")
    if any(k in msg for k in ("风控", "403", "429", "频繁", "验证码")):
        return "被抖音风控限流：等几分钟、别连续重试，稍后再自检"
    if any(k in low for k in ("timeout", "timed out", "connection",
                              "network", "urlopen", "eof")) \
            or "连接" in msg or "超时" in msg:
        return "网络问题：检查本机网络/代理能否打开 douyin.com 后再自检"
    if any(k in msg for k in ("格式变了", "解析不了", "KeyError",
                              "IndexError", "TypeError")):
        return "接口返回格式可能变了：复制自检报告发给维护者对照修"
    if "模块不可用" in msg or "不可用" in msg:
        return "功能模块没加载成功：重装最新版或复制报告反馈"
    return "复制自检报告发给维护者，附上失败项名称即可定位"


# ---------------------------------------------------------------- 检查项
def _count_detail(n, unit="条"):
    return f"返回 {n} {unit}"


_KIND_LABEL = {"video": "视频", "images": "图集",
               "live_photo": "实况", "note": "图文"}


def _kind_detail(items):
    """列表格式分布（v1.4.0）：如「视频3/图集1/实况1」，供本机
    核对 media_kind 分类是否正常；无分类字段返回空串。"""
    counts = {}
    for it in items or []:
        kind = it.get("media_kind") if isinstance(it, dict) else None
        if kind in _KIND_LABEL:
            counts[kind] = counts.get(kind, 0) + 1
    if not counts:
        return ""
    return "（" + "/".join(f"{_KIND_LABEL[k]}{counts[k]}"
                           for k in _KIND_LABEL if k in counts) + "）"


def _build_checks():
    """返回 [(key, 名称, fn)]，fn() -> detail 字符串，抛异常即失败。
    每次构建时从 srv 动态取函数，方便测试注入假实现。"""
    cfg = srv.get_config()
    cookie = srv.current_cookie(cfg)
    sec = srv.current_sec_uid(cfg)
    anon = srv.anonymous_cookie
    f120 = getattr(srv, "_f120", None)
    dm = getattr(srv, "_dm", None)

    def need_module(mod, name):
        if mod is None:
            raise ValueError(f"{name}模块不可用："
                             f"{getattr(srv, '_f120_error', '') or getattr(srv, '_dm_error', '')}")
        return mod

    def check_login():
        if not cookie or "sessionid" not in srv.parse_cookie(cookie):
            raise ValueError("尚未登录：请先在设置里扫码登录抖音账号")
        # 与左下角/账号管理同一数据源：强制重查并刷新缓存，
        # 自检结论与界面三态一致（过期即红点）。
        status_fn = getattr(srv, "account_status", None)
        if callable(status_fn):
            st = status_fn(force=True)
            if st.get("state") == "valid":
                return "登录态有效"
            if st.get("state") == "expired":
                raise ValueError("登录已过期：Cookie 已失效，请重新扫码登录")
            if st.get("state") == "logged_out":
                raise ValueError("尚未登录：请先在设置里扫码登录抖音账号")
            raise ValueError(st.get("message") or "登录状态暂时无法确认")
        srv.fetch_self(cookie)  # 只验证有效，不回传昵称/ID
        return "登录态有效"

    def check_feed():
        r = srv.fetch_list("feed", cookie or anon(), sec, "0", 6)
        return _count_detail(len(r["items"]), "条推荐") + \
            _kind_detail(r["items"])

    def check_search_user():
        users = srv.fetch_search_user(_SEARCH_KEYWORD, cookie or anon())
        if not users:
            # 关键词「抖音」必然有用户，0 条是接口静默空结果/解析失效，
            # 不能再算通过（v1.3.2 搜索视频 0 条误判通过就是这个坑）
            raise ValueError(
                f"搜索用户返回 0 位用户（关键词「{_SEARCH_KEYWORD}」应有"
                "结果，疑似搜索接口参数/解析失效或被静默拦截）")
        return _count_detail(len(users), "位用户")

    def check_search_video():
        r = need_module(f120, "搜索增强").search_videos(
            {"keyword": [_SEARCH_KEYWORD]})
        items = r.get("items") or []
        if not items:
            raise ValueError(
                f"搜索视频返回 0 条视频（关键词「{_SEARCH_KEYWORD}」应有"
                "结果，疑似搜索接口参数/解析失效或被静默拦截）")
        return _count_detail(len(items), "条视频")

    def check_profile():
        if not sec:
            raise ValueError("尚未登录，拿不到自己的主页标识")
        srv.fetch_user_detail(sec, cookie or anon())
        return "主页资料可拉取"

    def check_profile_works():
        # v1.3.3 主页 HTTP 444 就出在这条路径（aweme/post 作品列表），
        # 资料正常不代表作品正常，必须单独覆盖、单独报。
        if not sec:
            raise ValueError("尚未登录，拿不到自己的主页标识")
        r = srv.fetch_user_videos(sec, cookie or anon(), "0", 6)
        detail = _count_detail(len(r["items"]), "条主页作品") + \
            _kind_detail(r["items"])
        if r.get("retry_count"):
            detail += f"（444 自动重试 {r['retry_count']} 次后成功）"
        return detail

    def check_liked():
        r = srv.fetch_list("liked", cookie, sec, "0", 6)
        return _count_detail(len(r["items"]), "条点赞作品")

    def check_collected():
        r = srv.fetch_list("collected", cookie, sec, "0", 6)
        return _count_detail(len(r["items"]), "条收藏作品")

    def check_collections():
        r = need_module(f120, "收藏夹").collections_list()
        return _count_detail(len(r.get("items") or []), "个收藏夹")

    def check_following():
        r = need_module(f120, "关注列表")._user_list("following", {})
        return _count_detail(len(r.get("items") or []), "位关注")

    def check_followers():
        r = need_module(f120, "粉丝列表")._user_list("followers", {})
        return _count_detail(len(r.get("items") or []), "位粉丝")

    def check_following_feed():
        try:
            r = need_module(f120, "关注动态").following_feed({})
        except ValueError as e:
            if "关注列表为空" in str(e):
                return "关注列表为空，无动态可聚合（接口本身正常）"
            raise
        return _count_detail(len(r.get("items") or []), "条动态")

    def check_notices():
        r = need_module(f120, "通知").notices_list({})
        return _count_detail(len(r.get("items") or []), "条通知")

    def check_dm():
        r = need_module(dm, "私信").conversations()
        items = r.get("items") or []
        # 免打扰计数供本机核对 v1.4.0 误判修复：正常应只有真正
        # 开了免打扰的少数会话，未读角标不含免打扰会话
        muted = sum(1 for i in items
                    if isinstance(i, dict) and i.get("is_muted"))
        return (_count_detail(len(items), "个会话")
                + f"，未屏蔽未读 {r.get('unread_unmuted_total', r.get('unread_total', 0))}"
                + f"，屏蔽未读 {r.get('unread_muted_total', 0)}（不计角标）"
                + f"，免打扰 {muted} 个")

    def check_subscriptions():
        mod = need_module(f120, "订阅监控")
        data = mod._load_subs()
        items = data.get("items") or []
        if not items:
            return "暂无订阅作者，订阅数据可读（添加订阅后再验检查通道）"
        # 只读验证：拉第一位订阅作者最新作品，不写状态、不自动下载
        first = next((i for i in items if i.get("sec_uid")), None)
        if not first:
            return f"{len(items)} 位订阅作者，数据可读"
        page = srv.fetch_user_videos(first["sec_uid"], cookie or anon(),
                                     "0", 5)
        return (f"{len(items)} 位订阅作者，抽查一位最新作品"
                f"返回 {len(page['items'])} 条")

    def check_parse():
        item = srv.fetch_detail(_EXAMPLE_AWEME_ID, cookie or anon())
        if not item.get("aweme_id"):
            raise ValueError("示例链接解析没拿到作品信息")
        return "示例作品解析成功"

    def check_comments():
        r = srv.fetch_comments(_EXAMPLE_AWEME_ID, cookie or anon(),
                               "0", 6)
        return _count_detail(len(r.get("comments") or r.get("items") or []),
                             "条评论")

    return [
        ("login", "登录状态", check_login),
        ("feed", "推荐视频", check_feed),
        ("search_user", "搜索用户", check_search_user),
        ("search_video", "搜索视频", check_search_video),
        ("profile", "用户主页", check_profile),
        ("profile_works", "主页作品列表", check_profile_works),
        ("liked", "点赞作品", check_liked),
        ("collected", "收藏作品", check_collected),
        ("collections", "收藏夹", check_collections),
        ("following", "关注列表", check_following),
        ("followers", "粉丝列表", check_followers),
        ("following_feed", "关注动态", check_following_feed),
        ("notices", "通知", check_notices),
        ("dm", "私信会话", check_dm),
        ("subscriptions", "订阅检查", check_subscriptions),
        ("parse", "解析示例链接", check_parse),
        ("comments", "评论", check_comments),
    ]


_ITEM_TIMEOUTS = {"search_user": 35, "search_video": 35,
                  "following_feed": 12}  # v1.4.6 单项上限，搜索类标注
_DEFAULT_TIMEOUT = 15


def run_checks(on_item=None):
    """v1.4.6 并行跑全部检查（6 并发）+单项超时上限，总时长约
    最慢单项而非 17 项串行相加（关注动态 45 秒曾拖满整表）。
    超时项标注失败原因，其余项不受影响；结果顺序与清单一致。"""
    from concurrent.futures import ThreadPoolExecutor, wait
    checks = _build_checks()
    results = [None] * len(checks)
    starts = {}

    def run_one(idx, key, name, fn):
        starts[idx] = time.time()
        try:
            detail = fn()
            return {"key": key, "name": name, "ok": True,
                    "detail": sanitize(detail), "error": "", "advice": ""}
        except Exception as e:
            err = sanitize(str(e)) or type(e).__name__
            return {"key": key, "name": name, "ok": False, "detail": "",
                    "error": err, "advice": advice_for(err)}

    # v1.4.7 搜索用户/视频共用同一同源窗口，必须串行防互相抢占超时
    import threading
    _search_lock = threading.Lock()
    _search_aborted = set()  # 前一项搜索超时后，后一项不再排队等锁
    def run_guarded(i,k,n,f):
        if k in ("search_user","search_video"):
            with _search_lock:
                if k in _search_aborted:
                    starts[i] = time.time()
                    return {"key": k, "name": n, "ok": False, "detail": "",
                            "error": "同源搜索通道前一项已超时，本项跳过"
                                     "（避免占锁拖爆总时长）",
                            "advice": "到搜索页点「打开验证窗口」完成"
                                      "验证后单独重试搜索，再自检"}
                starts.pop(i, None)  # v1.4.8 排队时间不计入单项超时
                return run_one(i,k,n,f)
        return run_one(i,k,n,f)
    # v1.4.10 先预热同源搜索窗（不计入单项超时），搜索只剩 fetch
    prewarm = getattr(srv, "prewarm_webview_search", None)
    if callable(prewarm):
        try:
            prewarm()
        except Exception:
            pass
    ex = ThreadPoolExecutor(max_workers=6)
    futs = {ex.submit(run_guarded, i, k, n, f): i
            for i, (k, n, f) in enumerate(checks)}
    deadline = time.time() + 75  # 总时长硬上限（双搜索串行需留足）
    pending = set(futs)
    while pending and time.time() < deadline:
        done, pending = wait(pending, timeout=0.5)
        for fut in done:
            i = futs[fut]
            item = fut.result()
            item["elapsed_ms"] = int(
                (time.time() - starts.get(i, time.time())) * 1000)
            results[i] = item
            if on_item:
                on_item(item)
        # 单项超时判定
        for fut in list(pending):
            i = futs[fut]
            key, name, _f = checks[i]
            limit = _ITEM_TIMEOUTS.get(key, _DEFAULT_TIMEOUT)
            if i in starts and time.time() - starts[i] > limit:
                item = {"key": key, "name": name, "ok": False, "detail": "",
                        "error": f"自检单项超时（>{limit} 秒上限，已标注，"
                                 "接口可能被风控或网络慢）"
                                 + (f"；{srv.webview_diag_text()}"
                                    if key in ("search_user", "search_video")
                                    and callable(getattr(srv, "webview_diag_text", None))
                                    else ""),
                        "advice": "稍后单独重试该功能；持续超时把报告发维护者",
                        "elapsed_ms": int((time.time() - starts[i]) * 1000)}
                results[i] = item
                pending.discard(fut)
                if key in ("search_user", "search_video"):
                    # 底层线程仍占锁跑，后一项排队只会拖爆总时长：
                    # 立即标记跳过，其线程拿到锁后直接返回不执行
                    for fut2 in list(pending):
                        i2 = futs[fut2]
                        k2, n2, _f2 = checks[i2]
                        if k2 in ("search_user", "search_video") \
                                and i2 not in starts:
                            _search_aborted.add(k2)
                            skip = {"key": k2, "name": n2, "ok": False,
                                    "detail": "",
                                    "error": "同源搜索通道前一项已超时，"
                                             "本项跳过（避免占锁拖爆"
                                             "总时长）",
                                    "advice": "到搜索页点「打开验证窗口」"
                                              "完成验证后单独重试搜索，"
                                              "再自检",
                                    "elapsed_ms": 0}
                            results[i2] = skip
                            pending.discard(fut2)
                            if on_item:
                                on_item(skip)
                if on_item:
                    on_item(item)
    for fut in pending:  # 总上限到点仍未完成
        i = futs[fut]
        key, name, _f = checks[i]
        results[i] = {"key": key, "name": name, "ok": False, "detail": "",
                      "error": "自检总时长超时（75 秒上限）",
                      "advice": "稍后重试", "elapsed_ms": 75000}
        if on_item:
            on_item(results[i])
    ex.shutdown(wait=False, cancel_futures=True)
    return results


def build_report(results, version=""):
    """生成脱敏文本报告：版本号+每项结果+错误，绝不含敏感信息。"""
    passed = sum(1 for r in results if r["ok"])
    lines = [
        "抖藏 DouCang 一键自检报告",
        f"版本：v{version or getattr(srv, 'APP_VERSION', '?')}",
        f"时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"系统：{platform.system()} {platform.release()}",
        f"结果：{passed}/{len(results)} 项通过"
        + ("，全部正常" if passed == len(results)
           else f"，{len(results) - passed} 项失败"),
        "说明：只测只读接口，未执行点赞/收藏/关注/评论等写操作；"
        "报告已脱敏，不含 Cookie 与账号信息。",
        "-" * 40,
    ]
    for r in results:
        mark = "通过" if r["ok"] else "失败"
        line = f"[{mark}] {r['name']}（{r['elapsed_ms']}ms）"
        if r["ok"] and r.get("detail"):
            line += f"：{r['detail']}"
        lines.append(line)
        if not r["ok"]:
            lines.append(f"    错误：{r['error']}")
            lines.append(f"    建议：{r['advice']}")
    return sanitize("\n".join(lines))


# ---------------------------------------------------------------- 任务式接口
def _job_payload(job):
    results = job["results"]
    passed = sum(1 for r in results if r["ok"])
    payload = {
        "success": True,
        "job_id": job["job_id"],
        "status": job["status"],  # running / done
        "total": job["total"],
        "done_count": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "results": results,
        "version": getattr(srv, "APP_VERSION", ""),
    }
    if job["status"] == "done":
        payload["report"] = build_report(results)
        payload["summary"] = (
            f"{passed}/{job['total']} 项通过"
            + ("，全部正常" if passed == job["total"]
               else f"，{job['total'] - passed} 项失败，"
                    "复制报告发给维护者一次修全"))
    return payload


def start(body=None):
    with _jobs_lock:
        running = [j for j in _jobs.values() if j["status"] == "running"]
        if running:
            return _job_payload(running[0]) | {
                "message": "自检正在进行中"}
        job = {"job_id": uuid.uuid4().hex[:12], "status": "running",
               "total": len(_build_checks()), "results": []}
        _jobs[job["job_id"]] = job
        # 只保留最近几个任务
        while len(_jobs) > 5:
            _jobs.pop(next(iter(_jobs)))

    def _run():
        def on_item(item):
            with _jobs_lock:
                job["results"].append(item)
        try:
            run_checks(on_item=on_item)
        finally:
            with _jobs_lock:
                job["status"] = "done"

    threading.Thread(target=_run, daemon=True).start()
    return _job_payload(job) | {"message": "自检已开始"}


def status(query):
    job_id = ((query or {}).get("job_id") or [""])[0]
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None and _jobs:
            job = list(_jobs.values())[-1]
        if job is None:
            raise ValueError("还没有跑过自检，点「开始自检」先跑一次")
        return _job_payload(job)


_GET_ROUTES = {"/api/app/selfcheck/status": status}
_POST_ROUTES = {"/api/app/selfcheck/start": start}


def handle_get(path, query):
    handler = _GET_ROUTES.get(path)
    return handler(query or {}) if handler else None


def handle_post(path, body):
    handler = _POST_ROUTES.get(path)
    return handler(body or {}) if handler else None
