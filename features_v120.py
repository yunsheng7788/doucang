#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
抖藏 DouCang v1.2.0 后端新功能（订阅监控 / 媒体库 / 写操作 / 主页管理 /
通知私信 / 搜索增强 / 收藏夹 / 评论导出）。

设计：server.py 在 Handler 定义前调用 init(globals()) 把已有能力
（api_get/api_request 签名、下载队列、配置、summarize/video_info 等）
注入进来，本模块只做新接口的业务与路由分发，不重复造轮子。
handle_get/handle_post 返回 dict 表示已处理，返回 None 表示不是本模块的路径；
抛 ValueError 由 server.Handler.fail 统一包装 {success:false,message,error,need_login}，
成功返回 {success:true, ...契约字段}，与现有接口形状一致。

写操作说明（ticket-guard）：关系类写操作（点赞/收藏/关注/评论等）除
a_bogus + x-secsdk-web-signature 外还可能要 bd-ticket-guard-* 头。
签名内容为 "ticket,path,timestamp"（逆向伪代码补充 §2），client-data 为
base64(JSON{ts_sign,req_content,req_sign,timestamp})；新版 ree 形态的
req_sign_ree 需要登录时下发的 ECDH 密钥材料（原版靠 WebView 注入 JS
捕获 dy_relation_signer）。本模块从 Cookie 里提取一切可用的 ticket 材料
（dy_relation_signer / bd_ticket_guard_client_data 等）组装五头，并尝试
取 x-secsdk-csrf-token；材料不全时照常发请求、把接口失败原因透传并附
明确提示，不假装成功。云端无登录 Cookie 无法实测写操作，需本机验证。
"""
import base64
import csv
import hashlib
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

srv = None  # server.py 注入的命名空间（SimpleNamespace）


def init(ns):
    """server.py 调用：注入已有函数/常量，并启动订阅后台检查线程。"""
    global srv
    import types
    srv = types.SimpleNamespace(**{k: v for k, v in ns.items()
                                   if not k.startswith("__")})
    _start_subscription_thread()
    return True


# ---------------------------------------------------------------- 通用小工具
def _cfg():
    return srv.get_config()


def _cookie(cfg=None):
    return srv.current_cookie(cfg or _cfg())


def _cookie_or_anon(cfg=None):
    return _cookie(cfg) or srv.anonymous_cookie()


def _require_login(what="该操作"):
    cookie = _cookie()
    if not cookie or "sessionid" not in srv.parse_cookie(cookie):
        raise ValueError(f"{what}需要登录 Cookie：请先在设置里扫码登录抖音账号再试")
    return cookie


def _self_sec_uid(cookie):
    cfg = _cfg()
    sec = srv.current_sec_uid(cfg)
    if not sec and cookie:
        me = srv.fetch_self(cookie)
        sec = me.get("sec_uid") or ""
        if sec:  # 回填配置，后续接口少走一次 profile/self
            cfg2 = srv.upsert_account(cfg, cookie, me)
            srv.save_json(srv.CONFIG_FILE, cfg2)
    if not sec:
        raise ValueError("没拿到自己的 sec_uid，请重新扫码登录后再试")
    return sec


def _self_uid(cookie):
    """自己的数字 uid（关注/粉丝接口 user_id 参数）；拿不到返回空串，
    服务端可凭 sec_user_id 识别，不阻断列表。"""
    try:
        me = srv.fetch_self(cookie)
        return str(me.get("uid") or "")
    except Exception:
        return ""


def _cursor_pair(cursor):
    s = str(cursor if cursor is not None else "0")
    return {"cursor": int(s) if s.lstrip("-").isdigit() else s,
            "cursor_str": s}


def _walk(obj):
    """递归遍历嵌套 JSON 的所有 dict 节点。"""
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


def _download_roots():
    cfg = _cfg()
    roots = []
    for r in (cfg.get("download_dir") or str(srv.DL_DIR), str(srv.DL_DIR)):
        try:
            p = Path(r).expanduser().resolve()
        except Exception:
            continue
        if p not in roots:
            roots.append(p)
    return roots


def _download_dir():
    return _download_roots()[0]


# ---------------------------------------------------------------- 订阅监控
_SUBS_FILE_NAME = "subscriptions.json"
_subs_lock = threading.Lock()
_subs_check_lock = threading.Lock()
_SUB_DEFAULT_SETTINGS = {"interval_minutes": 60, "enabled": False,
                         "auto_download_default": False}


def _subs_path():
    return srv.DATA_DIR / _SUBS_FILE_NAME


def _load_subs():
    data = srv.load_json(_subs_path(), {})
    if not isinstance(data, dict):
        data = {}
    items = data.get("items") if isinstance(data.get("items"), list) else []
    settings = dict(_SUB_DEFAULT_SETTINGS)
    if isinstance(data.get("settings"), dict):
        settings.update({k: data["settings"][k] for k in
                         ("interval_minutes", "enabled", "auto_download_default",
                          "last_run_at") if k in data["settings"]})
    return {"items": items, "settings": settings}


def _save_subs(data):
    srv.DATA_DIR.mkdir(parents=True, exist_ok=True)
    srv.save_json(_subs_path(), data)


def _sub_public(item):
    return {"id": item.get("sec_uid", ""), "unique_id": item.get("unique_id", ""),
            "enabled": True,
            "last_checked_at": item.get("last_checked", 0),
            "sec_uid": item.get("sec_uid", ""),
            "nickname": item.get("nickname", ""),
            "avatar": item.get("avatar", ""),
            "added_at": item.get("added_at", 0),
            "last_checked": item.get("last_checked", 0),
            "last_aweme_id": item.get("last_aweme_id", ""),
            "new_count": int(item.get("new_count") or 0),
            "auto_download": bool(item.get("auto_download")),
            "live_status": item.get("live_status") or "unknown"}


def _subs_payload(data):
    settings = {k: data["settings"].get(k, _SUB_DEFAULT_SETTINGS[k])
                for k in ("interval_minutes", "enabled", "auto_download_default")}
    settings["auto_download"] = settings["auto_download_default"]
    return {"success": True,
            "items": [_sub_public(x) for x in data["items"]],
            "new_items": [], "new_works": [],
            "settings": settings}


def _live_status(sec_uid, cookie):
    """作者详情原始接口的直播字段：有 live_room/room_id 视为直播中。"""
    try:
        data = srv.api_get("/aweme/v1/web/user/profile/other/",
                           {"sec_user_id": sec_uid,
                            "publish_video_strategy_type": "2"}, cookie)
        user = data.get("user") or {}
        room = user.get("live_room") or user.get("room") or {}
        room_id = (user.get("room_id") or user.get("live_room_id")
                   or (room.get("id") if isinstance(room, dict) else ""))
        status = user.get("live_status")
        if status in (1, "1", True) or (room_id and str(room_id) not in ("0", "")):
            return "live", user
        if status in (0, "0", False) or "live_room" in user or "room_id" in user:
            return "offline", user
        return "unknown", user
    except Exception:
        return None, {}


def subs_add(body):
    sec = str(body.get("sec_uid") or "").strip()
    if not sec:
        raise ValueError("缺少 sec_uid")
    with _subs_lock:
        data = _load_subs()
        settings = data["settings"]
        for item in data["items"]:
            if item.get("sec_uid") == sec:  # 重复添加=更新资料/开关
                if body.get("nickname"):
                    item["nickname"] = str(body["nickname"])
                if body.get("avatar"):
                    item["avatar"] = str(body["avatar"])
                if "auto_download" in body:
                    item["auto_download"] = bool(body["auto_download"])
                _save_subs(data)
                return {**_subs_payload(data), "message": "已更新订阅",
                        "item": _sub_public(item)}
        item = {"sec_uid": sec,
                "nickname": str(body.get("nickname") or ""),
                "avatar": str(body.get("avatar") or ""),
                "added_at": int(time.time()), "last_checked": 0,
                "last_aweme_id": "", "new_count": 0,
                "auto_download": bool(body["auto_download"])
                if "auto_download" in body
                else bool(settings.get("auto_download_default")),
                "live_status": "unknown"}
        data["items"].append(item)
        _save_subs(data)
    # 资料不全时 best-effort 补昵称/头像/直播状态（失败不影响订阅本身）
    if not item["nickname"] or not item["avatar"]:
        try:
            live, user = _live_status(sec, _cookie_or_anon())
            with _subs_lock:
                data = _load_subs()
                for it in data["items"]:
                    if it.get("sec_uid") == sec:
                        it["nickname"] = it["nickname"] or user.get("nickname") or ""
                        it["avatar"] = it["avatar"] or srv._first_url(
                            user.get("avatar_thumb")) or ""
                        if live:
                            it["live_status"] = live
                        item = it
                _save_subs(data)
        except Exception:
            pass
    return {**_subs_payload(_load_subs()), "message": "已订阅该作者",
            "item": _sub_public(item)}


def subs_remove(body):
    sec = str(body.get("sec_uid") or "").strip()
    if not sec:
        raise ValueError("缺少 sec_uid")
    with _subs_lock:
        data = _load_subs()
        before = len(data["items"])
        data["items"] = [x for x in data["items"] if x.get("sec_uid") != sec]
        _save_subs(data)
    return {**_subs_payload(data),
            "message": "已取消订阅" if len(data["items"]) < before
            else "该作者不在订阅列表里"}


def subs_settings(body):
    with _subs_lock:
        data = _load_subs()
        s = data["settings"]
        if body.get("sec_uid"):
            for it in data["items"]:
                if it.get("sec_uid") == body["sec_uid"] and "auto_download" in body:
                    it["auto_download"] = bool(body["auto_download"])
        if "interval_minutes" in body:
            try:
                s["interval_minutes"] = max(5, min(1440,
                                                   int(body["interval_minutes"])))
            except (TypeError, ValueError):
                raise ValueError("interval_minutes 需为数字（分钟，5-1440）")
        if "enabled" in body:
            s["enabled"] = bool(body["enabled"])
        if "auto_download_default" in body or "auto_download" in body:
            s["auto_download_default"] = bool(body.get("auto_download_default", body.get("auto_download")))
        _save_subs(data)
    return {**_subs_payload(data), "message": "订阅设置已保存"}


def subs_mark_read(body):
    """契约外补充：清掉 new_count 角标（可带 sec_uid 只清一个）。"""
    sec = str(body.get("sec_uid") or "").strip()
    with _subs_lock:
        data = _load_subs()
        for item in data["items"]:
            if not sec or item.get("sec_uid") == sec:
                item["new_count"] = 0
        _save_subs(data)
    return {**_subs_payload(data), "message": "已标记为已读"}


def subs_check_now():
    """检查每个订阅作者最新作品：复用 fetch_user_videos 首屏，
    与 last_aweme_id 比对得出新作；auto_download 的新作自动入下载队列。"""
    if not _subs_check_lock.acquire(blocking=False):
        raise ValueError("订阅检查正在进行中，稍后再试")
    try:
        cookie = _cookie_or_anon()
        with _subs_lock:
            data = _load_subs()
            snapshot = [dict(x) for x in data["items"]]
        new_items, errors, checked = [], [], 0
        downloaded = srv.downloaded_aweme_ids()
        updates = {}
        for item in snapshot:
            sec = item.get("sec_uid") or ""
            if not sec:
                continue
            try:
                # 绕过 user-videos 的 60 秒缓存，检查要拿最新一页
                with srv._cache_lock:
                    srv._resp_cache.pop(srv._ck("user-videos", sec, "0", 20), None)
                page = srv.fetch_user_videos(sec, cookie, "0", 20)
                videos = page["items"]
                checked += 1
                last = str(item.get("last_aweme_id") or "")
                if not last:
                    fresh = []  # 首次检查只建基线，避免把存量作品全算新作
                else:
                    fresh = []
                    for v in videos:
                        if str(v["aweme_id"]) == last:
                            break
                        fresh.append(v)
                live, _user = _live_status(sec, cookie)
                updates[sec] = {
                    "last_checked": int(time.time()),
                    "last_aweme_id": str(videos[0]["aweme_id"]) if videos else last,
                    "new_count": int(item.get("new_count") or 0) + len(fresh),
                }
                if live:
                    updates[sec]["live_status"] = live
                for v in fresh:
                    new_items.append({"sec_uid": sec,
                                      "nickname": item.get("nickname")
                                      or v.get("author") or "",
                                      "aweme_id": str(v["aweme_id"]),
                                      "desc": v.get("desc") or v.get("title") or "",
                                      "cover": v.get("cover") or ""})
                    if item.get("auto_download") \
                            and str(v["aweme_id"]) not in downloaded:
                        srv.enqueue_download(v, _cookie())
            except Exception as e:
                errors.append({"sec_uid": sec,
                               "nickname": item.get("nickname", ""),
                               "error": str(e)})
        with _subs_lock:
            data = _load_subs()
            for item in data["items"]:
                upd = updates.get(item.get("sec_uid"))
                if upd:
                    item.update(upd)
            data["settings"]["last_run_at"] = int(time.time())
            _save_subs(data)
        return {"success": True, "checked": checked,
                "new_items": new_items, "new_count": len(new_items),
                "errors": errors,
                "message": f"已检查 {checked} 位订阅作者，发现新作 {len(new_items)} 个"
                + (f"，{len(errors)} 位检查失败" if errors else ""),
                **{k: v for k, v in _subs_payload(data).items()
                   if k != "success"}}
    finally:
        _subs_check_lock.release()


def _subscription_loop():
    while True:
        time.sleep(30)
        try:
            data = _load_subs()
            s = data["settings"]
            if not s.get("enabled") or not data["items"]:
                continue
            interval = max(5, int(s.get("interval_minutes") or 60)) * 60
            if time.time() - float(s.get("last_run_at") or 0) >= interval:
                subs_check_now()
        except Exception:
            pass  # 后台检查失败静默，下个周期再试；手动检查会透传错误


_thread_started = False


def _start_subscription_thread():
    global _thread_started
    if _thread_started:
        return
    _thread_started = True
    threading.Thread(target=_subscription_loop, daemon=True,
                     name="doucang-subscriptions").start()


# ---------------------------------------------------------------- 本地媒体库
_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
_COVER_EXTS = (".jpg", ".jpeg", ".png", ".webp")


def _scan_library_files():
    """扫描下载目录的视频/图片文件，结合 library.json 元数据补作者/标题。
    同名封面图（与视频同 stem 的 jpg 等）不单独成条，只作 cover_path。"""
    meta = {}
    for rec in srv.get_library():
        for f in rec.get("files") or []:
            if f:
                meta[os.path.normpath(f)] = rec
    found = {}  # normpath -> Path
    for root in _download_roots():
        if not root.is_dir():
            continue
        for dirpath, _dirs, names in os.walk(root):
            for name in names:
                ext = os.path.splitext(name)[1].lower()
                if ext not in _VIDEO_EXTS and ext not in _IMAGE_EXTS:
                    continue
                p = Path(dirpath) / name
                found.setdefault(os.path.normpath(str(p)), p)
    video_stems = {(str(p.parent), p.stem) for p in found.values()
                   if p.suffix.lower() in _VIDEO_EXTS}
    items = []
    for p in found.values():
        ext = p.suffix.lower()
        if ext in _IMAGE_EXTS and (str(p.parent), p.stem) in video_stems:
            continue  # 是某个视频的同名封面
        try:
            st = p.stat()
        except OSError:
            continue
        rec = meta.get(os.path.normpath(str(p))) or {}
        m = re.search(r"_(\d{10,})(?:_\d+)?$", p.stem)
        parent_author = p.parent.name
        author = rec.get("author") or (
            parent_author if parent_author not in ("downloads", "") else "")
        cover_path = ""
        if ext in _VIDEO_EXTS:
            for ce in _COVER_EXTS:
                cand = p.with_suffix(ce)
                if cand.is_file():
                    cover_path = str(cand)
                    break
        elif ext in _IMAGE_EXTS:
            cover_path = str(p)
        items.append({
            "id": str(p), "mtime": int(st.st_mtime), "is_duplicate": False,
            "path": str(p), "name": p.name,
            "title": rec.get("title") or p.stem,
            "author": author,
            "date": int(rec.get("downloaded_at") or st.st_mtime),
            "size": st.st_size, "cover_path": cover_path,
            "ext": ext.lstrip("."),
            "aweme_id": str(rec.get("aweme_id") or (m.group(1) if m else "")),
            "cover": rec.get("cover") or ("/local-file?path=" + urllib.parse.quote(cover_path) if cover_path else ""),
            "media_type": "video" if ext in _VIDEO_EXTS else "image",
        })
    return items


def library_list(query):
    items = _scan_library_files()
    authors = sorted({x["author"] for x in items if x["author"]})
    q = ((query.get("query") or [""])[0] or "").strip().lower()
    author = ((query.get("author") or [""])[0] or "").strip()
    sort = ((query.get("sort") or ["date"])[0] or "date").lower()
    order = ((query.get("order") or [""])[0] or "").lower()
    if q:
        items = [x for x in items if q in x["title"].lower()
                 or q in x["name"].lower() or q in x["author"].lower()]
    if author:
        items = [x for x in items if x["author"] == author]
    reverse = order != "asc" if order else sort != "title"
    key = {"size": lambda x: x["size"], "title": lambda x: x["title"].lower(),
           "date": lambda x: x["date"]}.get(sort, lambda x: x["date"])
    items.sort(key=key, reverse=reverse)
    return {"success": True, "items": items, "total": len(items),
            "total_size": sum(x["size"] for x in items), "authors": authors}


def _sample_hash(path, size):
    """大文件去重指纹：大小 + 头尾各 64KB 采样哈希（小文件整读）。"""
    h = hashlib.md5()
    h.update(str(size).encode())
    chunk = 64 * 1024
    with open(path, "rb") as f:
        h.update(f.read(chunk))
        if size > chunk * 2:
            f.seek(size - chunk)
            h.update(f.read(chunk))
        elif size > chunk:
            h.update(f.read())
    return h.hexdigest()


def _duplicate_groups(items):
    by_size = {}
    for x in items:
        if x["size"] > 0:
            by_size.setdefault(x["size"], []).append(x)
    groups = []
    for size, same in by_size.items():
        if len(same) < 2:
            continue
        by_hash = {}
        for x in same:
            try:
                digest = _sample_hash(x["path"], size)
            except OSError:
                continue
            by_hash.setdefault(digest, []).append(x)
        for digest, dup in by_hash.items():
            if len(dup) > 1:
                dup.sort(key=lambda x: (x["date"], x["path"]))
                groups.append({"size": size, "hash": digest,
                               "paths": [x["path"] for x in dup]})
    groups.sort(key=lambda g: -g["size"] * (len(g["paths"]) - 1))
    return groups


def library_stats():
    items = _scan_library_files()
    by_author = {}
    for x in items:
        a = by_author.setdefault(x["author"] or "未知作者",
                                {"author": x["author"] or "未知作者",
                                 "count": 0, "size": 0})
        a["count"] += 1
        a["size"] += x["size"]
    dups = _duplicate_groups(items)
    authors_sorted = sorted(by_author.values(), key=lambda a: -a["size"])
    return {"success": True, "count": len(items), "total_count": len(items),
            "total_size": sum(x["size"] for x in items),
            "video_count": sum(1 for x in items if x["media_type"] == "video"),
            "image_count": sum(1 for x in items if x["media_type"] == "image"),
            "audio_count": 0,
            "duplicate_count": sum(len(g["paths"]) - 1 for g in dups),
            "duplicate_size": sum(g["size"] * (len(g["paths"]) - 1) for g in dups),
            "by_author": authors_sorted, "authors": authors_sorted,
            "duplicates": dups}


def _validate_in_download_dir(raw_path):
    target = Path(str(raw_path)).expanduser()
    try:
        target = target.resolve()
    except Exception:
        raise ValueError(f"路径无效：{raw_path}")
    for root in _download_roots():
        if target == root or str(target).startswith(str(root) + os.sep):
            return target
    raise ValueError(f"拒绝删除下载目录之外的文件：{raw_path}")


def _prune_library_records(deleted_paths):
    deleted = {os.path.normpath(p) for p in deleted_paths}
    with srv.lock:
        lib = srv.get_library()
        changed = False
        out = []
        for rec in lib:
            files = rec.get("files") or []
            kept = [f for f in files if os.path.normpath(f) not in deleted]
            if len(kept) != len(files):
                changed = True
                if not kept:
                    continue
                rec = dict(rec, files=kept)
            out.append(rec)
        if changed:
            srv.save_json(srv.LIB_FILE, out)


def library_delete(body):
    paths = body.get("paths") or ([body["path"]] if body.get("path") else [])
    if not paths:
        raise ValueError("缺少要删除的 paths")
    targets = [_validate_in_download_dir(p) for p in paths]  # 越界整批拒绝
    deleted, failed = [], []
    for t in targets:
        try:
            if t.is_file():
                t.unlink()
                deleted.append(str(t))
                # 同名封面一并删，避免留下孤儿封面图
                if t.suffix.lower() in _VIDEO_EXTS:
                    for ce in _COVER_EXTS:
                        cand = t.with_suffix(ce)
                        if cand.is_file():
                            cand.unlink()
                            deleted.append(str(cand))
            else:
                failed.append({"path": str(t), "error": "文件不存在"})
        except OSError as e:
            failed.append({"path": str(t), "error": str(e)})
    _prune_library_records(deleted)
    return {"success": True, "deleted": deleted, "failed": failed,
            "deleted_count": len(deleted),
            "message": f"已删除 {len(deleted)} 个文件"
            + (f"，{len(failed)} 个失败" if failed else "")}


def library_duplicates_clean(body):
    keep_first = body.get("keep_first", True)
    if not keep_first:
        raise ValueError("目前只支持 keep_first=true（每组保留最早一份）")
    groups = _duplicate_groups(_scan_library_files())
    deleted, freed = [], 0
    for g in groups:
        for raw in g["paths"][1:]:
            t = _validate_in_download_dir(raw)
            try:
                if t.is_file():
                    t.unlink()
                    deleted.append(str(t))
                    freed += g["size"]
            except OSError:
                pass
    _prune_library_records(deleted)
    return {"success": True, "deleted": deleted,
            "deleted_count": len(deleted), "freed_size": freed,
            "groups": len(groups),
            "message": f"已清理重复文件 {len(deleted)} 个，释放 {freed} 字节"}


# ---------------------------------------------------------------- 写操作
# 关系类写操作走 www-hj 域名（接口清单），需 a_bogus + secsdk websign +
# bd-ticket-guard 五头。ticket 材料来源（按优先级）：
#  1. Cookie 里的 dy_relation_signer（原版 WebView 注入 JS 捕获后写入，
#     可能是 JSON / URL 编码 JSON / base64 JSON，字段名做宽容匹配）；
#  2. Cookie 里的 bd_ticket_guard_client_data / ree_public_key 等直存字段；
#  3. 都没有则只带 a_bogus+websign+csrf 发请求，失败透传并提示补材料。
_write_lock = threading.Lock()
_last_write_at = [0.0]
_csrf_cache = {"token": "", "expire": 0.0}


def _decode_maybe_json(raw):
    if not raw or not isinstance(raw, str):
        return None
    candidates = [raw, urllib.parse.unquote(raw)]
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
        padded = cand + "=" * (-len(cand) % 4)
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                obj = json.loads(decoder(padded).decode("utf-8", "ignore"))
                if isinstance(obj, dict):
                    return obj
            except Exception:
                continue
    return None


def _ticket_material(cookie):
    """从 Cookie 提取 ticket-guard 材料，返回 (headers, has_material, note)。"""
    cookies = srv.parse_cookie(cookie)
    material = {}
    signer = _decode_maybe_json(cookies.get("dy_relation_signer", ""))
    if signer:
        material.update(signer)
        if isinstance(signer.get("headers"), dict):
            material.update(signer["headers"])
    for key in ("bd_ticket_guard_client_data", "bd-ticket-guard-client-data",
                "ree_public_key", "bd-ticket-guard-ree-public-key",
                "ts_sign", "ticket", "bd_ticket_guard_server_data"):
        if cookies.get(key):
            material.setdefault(key, urllib.parse.unquote(cookies[key]))

    def pick(*names):
        for n in names:
            v = material.get(n)
            if v:
                return str(v)
        return ""

    client_data = pick("bd_ticket_guard_client_data",
                       "bd-ticket-guard-client-data", "client_data",
                       "clientData")
    ree_key = pick("ree_public_key", "bd-ticket-guard-ree-public-key",
                   "reePublicKey", "public_key")
    ts_sign = pick("ts_sign", "tsSign")
    ticket = pick("ticket", "bd_ticket", "session_ticket")
    headers = {}
    if not client_data and ts_sign and ticket:
        # 材料齐备时按逆向证据组装 client-data：
        # base64(JSON{ts_sign, req_content:"ticket,path,timestamp",
        #             req_sign, timestamp})；req_sign 无私钥时用
        # sha256(ticket,path,timestamp) 占位形状，服务端可能仍拒绝，
        # 失败会透传——真正的 req_sign 需登录下发的 ree 私钥材料。
        headers["_ticket_for_sign"] = ticket
        headers["_ts_sign"] = ts_sign
    if client_data:
        headers["bd-ticket-guard-client-data"] = client_data
    if ree_key:
        headers["bd-ticket-guard-ree-public-key"] = ree_key
    if headers:
        headers.setdefault("bd-ticket-guard-version",
                           pick("version", "bd-ticket-guard-version") or "2")
        headers.setdefault("bd-ticket-guard-web-version",
                           pick("web_version",
                                "bd-ticket-guard-web-version") or "2")
        headers.setdefault("bd-ticket-guard-web-sign-type",
                           pick("web_sign_type",
                                "bd-ticket-guard-web-sign-type") or "1")
        iteration = pick("iteration_version",
                         "bd-ticket-guard-iteration-version")
        if iteration:
            headers["bd-ticket-guard-iteration-version"] = iteration
        server_data = pick("bd_ticket_guard_server_data", "server_data")
        if server_data:
            headers["bd-ticket-guard-server-data"] = server_data
    has = bool(client_data or ree_key or (ts_sign and ticket))
    return headers, has


def _csrf_token(cookie):
    """x-secsdk-csrf-token：向 abtest_config 探一次响应头，缓存 10 分钟。
    取不到返回空串，不阻断写操作（部分端点不强制）。"""
    if _csrf_cache["expire"] > time.time():
        return _csrf_cache["token"]
    try:
        req = urllib.request.Request(
            "https://www.douyin.com/service/2/abtest_config/"
            "?aid=6383&device_platform=webapp",
            headers={"User-Agent": srv.UA,
                     "Referer": "https://www.douyin.com/",
                     "Cookie": cookie})
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                token = r.headers.get("x-secsdk-csrf-token") or ""
        except urllib.error.HTTPError as e:
            token = e.headers.get("x-secsdk-csrf-token") or ""
        token = token.split(",")[-1].strip() if token else ""
        if token and token.upper() != "DOWNGRADE":
            _csrf_cache.update(token=token, expire=time.time() + 600)
            return token
    except Exception:
        pass
    _csrf_cache.update(token="", expire=time.time() + 120)  # 负缓存，别每次都探
    return ""


def _write_request(path, params, data, cookie, what, host="www-hj.douyin.com",
                   referer=None):
    """统一写操作通道：防风控最小间隔 + ticket-guard 头 + 失败透传。"""
    with _write_lock:
        wait = 1.0 - (time.time() - _last_write_at[0])
        if wait > 0:
            time.sleep(wait)
        _last_write_at[0] = time.time()
    headers, has_material = _ticket_material(cookie)
    ticket = headers.pop("_ticket_for_sign", "")
    ts_sign = headers.pop("_ts_sign", "")
    if ticket and ts_sign and "bd-ticket-guard-client-data" not in headers:
        ts = int(time.time())
        sign_src = f"{ticket},{path},{ts}"
        client = {"ts_sign": ts_sign, "req_content": "ticket,path,timestamp",
                  "req_sign": base64.b64encode(
                      hashlib.sha256(sign_src.encode()).digest()).decode(),
                  "timestamp": ts}
        headers["bd-ticket-guard-client-data"] = base64.b64encode(
            json.dumps(client).encode()).decode()
    csrf = _csrf_token(cookie)
    if csrf:
        headers["x-secsdk-csrf-token"] = csrf
    headers["Origin"] = "https://www.douyin.com"
    try:
        result = srv.api_request(path, params or {}, cookie, method="POST",
                                 data=data or {}, host=host, gated=True,
                                 extra_headers=headers,
                                 referer=referer or "https://www.douyin.com/")
    except Exception as e:
        hint = "" if has_material else (
            "（当前 Cookie 里没有 ticket-guard 签名材料 dy_relation_signer，"
            "写操作可能被风控拒绝；请在本机扫码登录后重试，仍失败把这句报错发回来）")
        raise ValueError(f"{what}失败：{e}{hint}")
    if isinstance(result, dict) and result.get("status_code") not in (0, None):
        msg = result.get("status_msg") or ""
        hint = "" if has_material else (
            "；当前 Cookie 缺 ticket-guard 签名材料（dy_relation_signer），"
            "这多半是被拒原因，请本机扫码登录后重试")
        raise ValueError(
            f"{what}被接口拒绝 status_code={result.get('status_code')} {msg}{hint}")
    return result


def action_like(body):
    cookie = _require_login("点赞")
    aweme_id = str(body.get("aweme_id") or "").strip()
    if not aweme_id:
        raise ValueError("缺少 aweme_id")
    like = bool(body.get("like", body.get("liked", True)))
    # body 形状证据：aweme_id & item_type=0 & type=1 点赞 / 0 取消
    result = _write_request(
        "/aweme/v1/web/commit/item/digg/", {},
        {"aweme_id": aweme_id, "item_type": "0", "type": "1" if like else "0"},
        cookie, "点赞" if like else "取消点赞")
    return {"success": True, "aweme_id": aweme_id, "liked": like,
            "message": "已点赞" if like else "已取消点赞",
            "status_code": result.get("status_code", 0)}


def action_collect(body):
    cookie = _require_login("收藏")
    aweme_id = str(body.get("aweme_id") or "").strip()
    if not aweme_id:
        raise ValueError("缺少 aweme_id")
    collect = bool(body.get("collect", body.get("collected", True)))
    # body 形状证据：aweme_id / action=1 收藏（0 取消）/ aweme_type
    result = _write_request(
        "/aweme/v1/web/aweme/collect/", {},
        {"aweme_id": aweme_id, "action": "1" if collect else "0",
         "aweme_type": str(body.get("aweme_type") or "0")},
        cookie, "收藏" if collect else "取消收藏")
    return {"success": True, "aweme_id": aweme_id, "collected": collect,
            "message": "已收藏" if collect else "已取消收藏",
            "status_code": result.get("status_code", 0)}


def action_follow(body):
    cookie = _require_login("关注")
    sec = str(body.get("sec_uid") or body.get("sec_user_id") or "").strip()
    if not sec:
        raise ValueError("缺少 sec_uid")
    follow = bool(body.get("follow", True))
    result = _write_request(
        "/aweme/v1/web/commit/follow/user/", {},
        {"sec_user_id": sec, "type": "1" if follow else "0",
         "action_type": "1" if follow else "0", "source": "channel_pc_web"},
        cookie, "关注" if follow else "取消关注",
        referer=f"https://www.douyin.com/user/{sec}")
    return {"success": True, "sec_uid": sec, "followed": follow,
            "message": "已关注" if follow else "已取消关注",
            "status_code": result.get("status_code", 0)}


def action_comment(body):
    cookie = _require_login("发评论")
    aweme_id = str(body.get("aweme_id") or "").strip()
    text = str(body.get("text") or "").strip()
    if not aweme_id:
        raise ValueError("缺少 aweme_id")
    if not text:
        raise ValueError("评论内容不能为空")
    if len(text) > 500:
        raise ValueError("评论太长（最多 500 字）")
    data = {"aweme_id": aweme_id, "text": text,
            "comment_send_celltime": str(int(time.time() * 1000)),
            "comment_video_celltime": "0"}
    reply_id = str(body.get("reply_id") or "").strip()
    if reply_id:
        data["reply_id"] = reply_id
        data["reply_to_reply_id"] = str(body.get("reply_to_reply_id")
                                        or reply_id)
    result = _write_request(
        "/aweme/v1/web/comment/publish",
        {"app_name": "aweme", "enter_from": "recommend",
         "previous_page": "recommend"},
        data, cookie, "发评论", host="www.douyin.com",
        referer=f"https://www.douyin.com/video/{aweme_id}")
    raw_comment = result.get("comment") or {}
    return {"success": True, "aweme_id": aweme_id,
            "comment": srv.comment_info(raw_comment) if raw_comment else None,
            "message": "评论已发布",
            "status_code": result.get("status_code", 0)}


# ---------------------------------------------------------------- 主页管理
def _upload_avatar(cookie, avatar_base64):
    """头像上传（multipart 形状）：base64 解码后 POST 到头像上传接口，
    从响应里宽容提取 avatar uri/id 供 profile/edit 引用。接口路径与字段
    未经本机实测，失败透传。"""
    raw = str(avatar_base64 or "")
    if "," in raw and raw[:30].lower().startswith("data:"):
        raw = raw.split(",", 1)[1]
    try:
        img = base64.b64decode(raw, validate=False)
    except Exception:
        raise ValueError("avatar_base64 不是有效的 base64 图片数据")
    if len(img) < 100:
        raise ValueError("头像图片太小或为空")
    if len(img) > 5 * 1024 * 1024:
        raise ValueError("头像图片不能超过 5MB")
    ext = "png" if img[:8] == b"\x89PNG\r\n\x1a\n" else "jpg"
    boundary = "----DouCangBoundary" + hashlib.md5(
        str(time.time()).encode()).hexdigest()[:16]
    body = (f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; '
            f'filename="avatar.{ext}"\r\n'
            f"Content-Type: image/{'png' if ext == 'png' else 'jpeg'}\r\n\r\n"
            ).encode() + img + f"\r\n--{boundary}--\r\n".encode()
    result = srv.api_request(
        "/aweme/v1/web/user/avatar/upload/", {}, cookie, method="POST",
        raw_body=body, host="www.douyin.com", gated=True,
        extra_headers={"Content-Type":
                       f"multipart/form-data; boundary={boundary}",
                       "Origin": "https://www.douyin.com"},
        referer="https://www.douyin.com/user/self")
    if isinstance(result, dict) and result.get("status_code") not in (0, None):
        raise ValueError(f"头像上传被拒绝 status_code={result.get('status_code')} "
                         f"{result.get('status_msg') or ''}")
    for node in _walk(result):
        for key in ("avatar_uri", "uri", "avatar_id", "id", "url"):
            v = node.get(key)
            if isinstance(v, str) and v and ("avatar" in key or "/" in v):
                return v
    raise ValueError("头像上传接口未返回 avatar uri，响应形状待本机核对")


def profile_edit(body):
    cookie = _require_login("编辑资料")
    data = {}
    if body.get("nickname") is not None:
        nickname = str(body["nickname"]).strip()
        if not nickname or len(nickname) > 30:
            raise ValueError("昵称需为 1-30 个字符")
        data["nickname"] = nickname
    if body.get("signature") is not None:
        signature = str(body["signature"])
        if len(signature) > 100:
            raise ValueError("简介最多 100 个字符")
        data["signature"] = signature
    if body.get("avatar_base64"):
        data["avatar_uri"] = _upload_avatar(cookie, body["avatar_base64"])
    if not data:
        raise ValueError("没有要修改的资料（nickname/signature/avatar_base64）")
    # 主路径 profile/edit；404 时退 profile/update（形状待本机验证）
    last_err = None
    for path in ("/aweme/v1/web/user/profile/edit/",
                 "/aweme/v1/web/user/profile/update/"):
        try:
            result = _write_request(path, {}, data, cookie, "编辑资料",
                                    host="www.douyin.com",
                                    referer="https://www.douyin.com/user/self")
            break
        except ValueError as e:
            last_err = e
            if "HTTP 404" not in str(e):
                raise
    else:
        raise last_err
    return {"success": True, "message": "资料已更新",
            "nickname": data.get("nickname"), "signature": data.get("signature"),
            "status_code": result.get("status_code", 0)}


_WORK_ACTIONS = {
    # action -> (path, body 模板)；端点形状未经本机实测，失败透传
    "pin": ("/aweme/v1/web/aweme/top/", {"top": "1"}),
    "unpin": ("/aweme/v1/web/aweme/top/", {"top": "0"}),
    "private": ("/aweme/v1/web/aweme/visibility/", {"visibility": "2"}),
    "public": ("/aweme/v1/web/aweme/visibility/", {"visibility": "1"}),
    "delete": ("/aweme/v1/web/aweme/delete/", {}),
}
_WORK_ACTION_NAMES = {"pin": "置顶", "unpin": "取消置顶", "private": "设为私密",
                      "public": "设为公开", "delete": "删除作品"}


def profile_work_action(body):
    cookie = _require_login("作品管理")
    aweme_id = str(body.get("aweme_id") or "").strip()
    action = str(body.get("action") or "").strip()
    if not aweme_id:
        raise ValueError("缺少 aweme_id")
    if action not in _WORK_ACTIONS:
        raise ValueError("action 需为 pin|unpin|private|public|delete")
    path, extra = _WORK_ACTIONS[action]
    result = _write_request(path, {}, {"aweme_id": aweme_id, **extra},
                            cookie, _WORK_ACTION_NAMES[action],
                            host="www.douyin.com",
                            referer="https://www.douyin.com/user/self")
    return {"success": True, "aweme_id": aweme_id, "action": action,
            "message": f"已{_WORK_ACTION_NAMES[action]}",
            "status_code": result.get("status_code", 0)}


def _user_list(kind, query):
    cookie = _require_login("关注/粉丝列表")
    sec = _self_sec_uid(cookie)
    # 分页对照 DouYin_Spider：offset 恒 0，靠 max_time 游标翻页，
    # 首屏 source_type=2、翻页=1，is_top 仅关注列表带；走主站域名。
    max_time = str((query.get("cursor") or ["0"])[0] or "0")
    if not max_time.lstrip("-").isdigit():
        max_time = "0"
    count = 20
    path = ("/aweme/v1/web/user/following/list/" if kind == "following"
            else "/aweme/v1/web/user/follower/list/")
    params = {"user_id": _self_uid(cookie), "sec_user_id": sec,
              "offset": "0", "min_time": "0", "max_time": max_time,
              "count": str(count),
              "source_type": "2" if max_time == "0" else "1",
              "gps_access": "0", "address_book_access": "0"}
    if kind == "following":
        params["is_top"] = "1"
    data = srv.api_get(path, params, cookie,
                       referer=f"https://www.douyin.com/user/{sec}")
    srv._check_status(data, "关注列表" if kind == "following" else "粉丝列表")
    raw_list = (data.get("followings") or data.get("followers")
                or data.get("users") or data.get("user_list") or [])
    items = []
    for raw in raw_list:
        if not isinstance(raw, dict):
            continue
        info = srv.user_info(raw)
        items.append({"sec_uid": info.get("sec_uid") or "",
                      "nickname": info.get("nickname") or "",
                      # 好友备注优先显示（v1.4.0）：display_name 含备注
                      "remark_name": info.get("remark_name") or "",
                      "remark": info.get("remark_name") or "",
                      "display_name": info.get("display_name")
                      or info.get("nickname") or "",
                      "avatar": info.get("avatar_thumb") or "",
                      "signature": info.get("signature") or "",
                      "unique_id": info.get("unique_id") or "",
                      "follower_count": info.get("follower_count") or 0,
                      "following_count": info.get("following_count") or 0,
                      "is_follow": bool(info.get("is_follow")),
                      "follow_status": info.get("follow_status") or 0})
    has_more = bool(data.get("has_more")) and bool(items)
    next_cursor = str(data.get("max_time") or max_time)
    if has_more and next_cursor == max_time:
        has_more = False  # 游标不前进则停，避免死循环翻页
    return {"success": True, "items": items, "notices": items,
            "unread_count": 0,
            "has_more": has_more, **_cursor_pair(next_cursor)}

def profile_overview():
    cookie = _require_login("主页概览")
    try:
        data = srv.api_get("/aweme/v1/web/user/profile/self/", {}, cookie)
    except Exception as e:
        # 透传具体子接口名，前端只在概览区域内提示+重试
        raise ValueError("主页数据概览加载失败"
                         f"（/aweme/v1/web/user/profile/self/）：{e}") from e
    srv._check_status(data, "主页数据概览")
    user = data.get("user") or {}
    if not user.get("sec_uid"):
        raise ValueError("主页数据概览加载失败"
                         "（/aweme/v1/web/user/profile/self/）："
                         "没拿到账号信息，Cookie 可能已失效，请重新扫码登录")
    # 热门作品：拉自己最近最多 3 页作品按点赞数排序取前 5。
    # 作品子接口失败（如 HTTP 444）不拖垮概览：统计照常返回，
    # works_error 透传具体子接口名，前端在排行区域内提示+重试。
    works, cursor, works_error, works_stale = [], "0", "", False
    for _ in range(3):
        try:
            try:
                page = srv.fetch_user_videos(user["sec_uid"], cookie, cursor, 20, prefer_webview=True)  # v1.4.10 同源绕444
            except TypeError:
                page = srv.fetch_user_videos(user["sec_uid"], cookie, cursor, 20)
        except Exception as e:
            works_error = str(e)
            break
        if page.get("stale"):
            works_stale = True
            works_error = ("作品接口暂时被风控（HTTP 444），"
                           "已显示上次成功加载的排行，稍后刷新")
        works.extend(page["items"])
        if not page["has_more"] or not page["items"]:
            break
        cursor = page["cursor"]
    # v1.4.6 作品数统一公开口径：self 的 aweme_count 含私密(72)，
    # 顶部 profile/other 是公开数(21)，概览改用公开数，失败才回退
    public_count = 0
    try:
        detail = srv.fetch_user_detail(user["sec_uid"], cookie)
        public_count = int((detail.get("user") or detail).get("aweme_count") or 0)
    except Exception:
        pass
    works.sort(key=lambda v: (v.get("statistics") or {}).get("digg_count") or 0,
               reverse=True)
    top = [{"aweme_id": str(v["aweme_id"]),
            "desc": v.get("desc") or v.get("title") or "",
            "cover": v.get("cover") or "",
            # 格式分类与全列表接口统一（v1.4.0）
            "media_kind": v.get("media_kind") or "video",
            "images": v.get("images") or [],
            "image_count": v.get("image_count")
            or len(v.get("images") or []),
            "live_photo_urls": v.get("live_photo_urls") or [],
            "has_live_photo": bool(v.get("has_live_photo")),
            "bgm_url": v.get("bgm_url") or "",
            "digg_count": (v.get("statistics") or {}).get("digg_count") or 0,
            "play_count": (v.get("statistics") or {}).get("play_count") or 0}
           for v in works[:5]]
    return {"success": True,
            "nickname": user.get("nickname") or "",
            "avatar": srv._first_url(user.get("avatar_thumb")),
            "sec_uid": user.get("sec_uid") or "",
            "like_count": user.get("total_favorited") or 0,
            "following_count": user.get("following_count") or 0,
            "follower_count": user.get("follower_count") or 0,
            "work_count": public_count or user.get("aweme_count") or 0,
            "stats": {"total_favorited": user.get("total_favorited") or 0,
                      "following_count": user.get("following_count") or 0,
                      "follower_count": user.get("follower_count") or 0,
                      "aweme_count": public_count or user.get("aweme_count") or 0,
                      "favoriting_count": user.get("favoriting_count") or 0},
            "top_works": top, "top_videos": top, "ranking": top,
            "works_error": works_error, "works_stale": works_stale}


# ---------------------------------------------------------------- 通知 / 私信
# notice_list_v2 条目真实结构（协议事实，多方实测交叉确认）：
#   {nid/nid_str, type: int, create_time, has_read, <业务块>: {...}}
#   type: 1 点赞作品 / 41 赞评论 / 31 评论·回复 / 33 关注 / 45 @我。
#   业务块按类型命名且多套一层：评论在 comment.comment{cid,text,aweme_id,
#   user{nickname,uid,sec_uid,avatar_thumb{url_list}}}，点赞/关注在
#   digg/follow 块内的 user/users + aweme{desc,video{cover{url_list}}}。
# 旧解析只看 raw.user / (comment).user / raw.aweme.cover，全部落空 →
# 前端只能显示「抖音用户」占位、无头像/评论/封面。且旧返回没有
# unread_count，前端角标恒 0。下面做防御式多层提取（显式路径优先，
# 再限深 BFS 兜底；跳过 aweme.author=自己、reply_to=被回复者，避免误认）。
_NOTICE_KIND_BY_CODE = {1: "like", 41: "comment_like", 31: "comment",
                        33: "follow", 45: "mention", 2: "collect",
                        3: "follow", 7: "follow", 8: "comment", 9: "like"}
_NOTICE_KIND_BY_BLOCK = (("digg", "like"), ("like", "like"),
                         ("comment", "comment"), ("reply", "comment"),
                         ("follow", "follow"), ("mention", "mention"),
                         ("at", "mention"), ("collect", "collect"),
                         ("share", "share"))
_NOTICE_ACTION = {"like": "赞了你的作品", "comment_like": "赞了你的评论",
                  "comment": "评论了你的作品", "follow": "关注了你",
                  "mention": "提到了你", "collect": "收藏了你的作品",
                  "share": "分享了你的作品", "other": "通知"}
_NOTICE_SKIP_KEYS = {"author", "reply_to_user", "reply_user", "to_user",
                     "owner", "self_user"}


def _n_dict(v):
    return v if isinstance(v, dict) else {}


def _n_str(v):
    return v.strip() if isinstance(v, str) else (str(v) if v not in (None, "") else "")


def _n_url(v):
    """avatar_thumb/cover 等 {url_list:[...]} 或纯字符串 → 首个 URL。"""
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        for x in v:
            u = _n_url(x)
            if u:
                return u
        return ""
    if isinstance(v, dict):
        for k in ("url_list", "url", "uri", "main_url"):
            u = _n_url(v.get(k))
            if u:
                return u
    # srv._first_url 只认 {url_list}，与上面等价；保留兜底防形状漂移
    try:
        return srv._first_url(v) or ""
    except Exception:
        return ""


def _n_walk(obj, depth=0):
    """限深 BFS 产出 (key, dict)，跳过作者/被回复者子树。"""
    if depth > 5 or not isinstance(obj, dict):
        return
    for k, v in obj.items():
        if k in _NOTICE_SKIP_KEYS:
            continue
        if isinstance(v, dict):
            yield k, v
            yield from _n_walk(v, depth + 1)
        elif isinstance(v, list):
            for x in v:
                if isinstance(x, dict):
                    yield k, x
                    yield from _n_walk(x, depth + 1)


def _n_is_user(d):
    return bool(d.get("nickname")) and bool(
        d.get("sec_uid") or d.get("uid") or d.get("avatar_thumb")
        or d.get("avatar_medium") or d.get("unique_id"))


def _n_user_view(d):
    avatar = (_n_url(d.get("avatar_thumb")) or _n_url(d.get("avatar_medium"))
              or _n_url(d.get("avatar_larger")) or _n_url(d.get("avatar")))
    return {"uid": _n_str(d.get("uid")), "sec_uid": _n_str(d.get("sec_uid")),
            "nickname": _n_str(d.get("nickname")), "avatar": avatar,
            "unique_id": _n_str(d.get("unique_id")),
            "follow_status": d.get("follow_status") or 0,
            "follower_status": d.get("follower_status") or 0}


def _notice_kind_code(raw):
    code = raw.get("type", raw.get("notice_type"))
    if isinstance(code, str) and code.strip().isdigit():
        code = int(code.strip())
    if isinstance(code, int) and not isinstance(code, bool):
        kind = _NOTICE_KIND_BY_CODE.get(code)
        if kind:
            return kind, code
    if isinstance(code, str):
        low = code.lower()
        for key, kind in _NOTICE_KIND_BY_BLOCK + (("comment_like", "comment_like"),):
            if key in low:
                return kind, 0
    for key, kind in _NOTICE_KIND_BY_BLOCK:
        if isinstance(raw.get(key), dict) and raw[key]:
            return kind, code if isinstance(code, int) else 0
    return "other", code if isinstance(code, int) else 0


def _notice_type(raw):
    return _notice_kind_code(raw)[0]


def _notice_unread(raw, block):
    """返回 True/False；条目无任何已读字段时返回 None（由总数推断）。"""
    for src in (raw, block):
        for k in ("has_read", "is_read", "read", "hasRead"):
            if k in src and src[k] is not None:
                return not bool(src[k])
        for k in ("unread", "is_unread", "has_unread"):
            if k in src and src[k] is not None:
                return bool(src[k])
        if isinstance(src.get("unread_count"), (int, float)):
            return src["unread_count"] > 0
        if isinstance(src.get("read_status"), (int, float)):
            return src["read_status"] == 0
    return None


def parse_notice_item(raw):
    """单条 notice_list_v2 → 统一字段（新旧前端字段并存）。"""
    raw = _n_dict(raw)
    kind, code = _notice_kind_code(raw)
    block = {}
    for key, _k in _NOTICE_KIND_BY_BLOCK:
        if isinstance(raw.get(key), dict) and raw[key]:
            block = raw[key]
            break
    # 评论对象：comment.comment 优先，其次任意 {cid,text} 形状
    comment_raw = {}
    for cand in (_n_dict(block.get("comment")), _n_dict(raw.get("comment"))):
        if cand.get("cid") or cand.get("text"):
            comment_raw = cand
            break
    if not comment_raw:
        for _k, d in _n_walk(raw):
            if d.get("cid") and isinstance(d.get("text"), str):
                comment_raw = d
                break
    # 触发用户：显式路径 → users 列表 → BFS 首个 user 形状
    users, seen = [], set()

    def add_user(d, explicit=False):
        # 显式路径的用户只有昵称也认；BFS 兜底要求更强形状防误认
        if isinstance(d, dict) and (_n_is_user(d)
                                    or (explicit and d.get("nickname"))):
            v = _n_user_view(d)
            key = v["sec_uid"] or v["uid"] or v["nickname"]
            if key not in seen:
                seen.add(key)
                users.append(v)

    # 赞评论(41)的 comment.user 是自己，触发者在 digg.users，顺序不能反
    for lst in (block.get("users"), raw.get("users"),
                _n_dict(block.get("digg")).get("users")):
        for u in lst if isinstance(lst, list) else []:
            add_user(_n_dict(u), explicit=True)
    cands = [block.get("user"), block.get("from_user"), block.get("actor"),
             raw.get("user"), raw.get("from_user"), raw.get("actor")]
    if kind in ("comment", "mention"):
        cands.insert(0, comment_raw.get("user"))
    for cand in cands:
        add_user(_n_dict(cand), explicit=True)
    if not users:
        for k, d in _n_walk(raw):
            if k in ("user", "from_user", "actor", "users"):
                add_user(d)
            if users:
                break
    actor = users[0] if users else {"uid": "", "sec_uid": "", "nickname": "",
                                    "avatar": "", "unique_id": "",
                                    "follow_status": 0, "follower_status": 0}
    # 相关作品：显式 aweme → BFS {aweme_id, desc/video} → comment.aweme_id
    aweme_raw = {}
    for cand in (block.get("aweme"), raw.get("aweme"),
                 _n_dict(block.get("comment")).get("aweme"),
                 comment_raw.get("aweme")):
        if isinstance(cand, dict) and (cand.get("aweme_id") or cand.get("desc")):
            aweme_raw = cand
            break
    if not aweme_raw:
        for k, d in _n_walk(raw):
            if k == "aweme" and (d.get("aweme_id") or d.get("desc")):
                aweme_raw = d
                break
    video = _n_dict(aweme_raw.get("video"))
    cover = (_n_url(aweme_raw.get("cover")) or _n_url(video.get("cover"))
             or _n_url(video.get("origin_cover"))
             or _n_url(video.get("dynamic_cover"))
             or _n_url(aweme_raw.get("cover_url"))
             or _n_url(_n_dict(aweme_raw.get("images")).get("url_list"))
             or _n_url((aweme_raw.get("images") or [None])[0]
                       if isinstance(aweme_raw.get("images"), list) else None)
             or _n_url(raw.get("cover")) or _n_url(block.get("cover")))
    aweme_id = _n_str(aweme_raw.get("aweme_id") or comment_raw.get("aweme_id")
                      or raw.get("aweme_id") or block.get("aweme_id")
                      or raw.get("item_id"))
    aweme_title = _n_str(aweme_raw.get("desc") or aweme_raw.get("title"))
    content_text = _n_str(comment_raw.get("text") or comment_raw.get("content"))
    is_reply = bool(comment_raw.get("reply_comment")
                    or comment_raw.get("reply_to_user")
                    or comment_raw.get("is_sub"))
    action = _NOTICE_ACTION.get(kind, "通知")
    if kind == "comment" and is_reply:
        action = "回复了你的评论"
    label_text = _n_str(raw.get("label_text") or block.get("label_text"))
    content = content_text or aweme_title or _n_str(
        raw.get("content") if isinstance(raw.get("content"), str) else "")
    ts = raw.get("create_time") or block.get("create_time") \
        or comment_raw.get("create_time") or raw.get("timestamp") or 0
    try:
        ts = int(float(ts))
    except (TypeError, ValueError):
        ts = 0
    if ts > 10_000_000_000:  # 毫秒 → 秒
        ts //= 1000
    unread = _notice_unread(raw, block)
    merge_count = raw.get("merge_count") or block.get("merge_count") \
        or len(users) or 1
    comment_view = None
    if comment_raw:
        cu = _n_user_view(_n_dict(comment_raw.get("user"))) \
            if _n_is_user(_n_dict(comment_raw.get("user"))) else actor
        reply_to = _n_dict(comment_raw.get("reply_to_user"))
        comment_view = {
            "cid": _n_str(comment_raw.get("cid") or comment_raw.get("id")),
            "root_cid": _n_str(comment_raw.get("root_cid")),
            "is_sub": bool(comment_raw.get("is_sub") or is_reply),
            "text": content_text,
            "digg_count": comment_raw.get("digg_count") or 0,
            "create_time": comment_raw.get("create_time") or ts,
            "user": cu,
            "reply_to_user": _n_user_view(reply_to) if _n_is_user(reply_to) else None,
            "reply_to_text": _n_str(
                _n_dict(comment_raw.get("reply_comment")).get("text")
                or comment_raw.get("reply_to_text")),
        }
    return {
        "id": _n_str(raw.get("nid_str") or raw.get("nid") or raw.get("id")
                     or raw.get("notice_id")),
        "type": kind, "type_code": code, "notice_type": code or kind,
        "type_label": action, "action_text": action, "label_text": label_text,
        "actor_name": actor["nickname"], "actor_avatar": actor["avatar"],
        "actor_sec_uid": actor["sec_uid"], "actor_uid": actor["uid"],
        "actor": actor, "users": users, "merge_count": merge_count,
        "content_text": content_text, "comment_text": content_text,
        "content": content, "text": content,
        "aweme_id": aweme_id, "aweme_title": aweme_title,
        "aweme_cover": cover, "cover": cover,
        "aweme": {"aweme_id": aweme_id, "desc": aweme_title,
                  "title": aweme_title, "cover": cover} if aweme_id or cover else None,
        "comment": comment_view, "is_reply": is_reply,
        "unread": bool(unread), "has_read": not bool(unread),
        "_unread_known": unread is not None,
        "create_time": ts, "created_at": ts,
    }


def _notice_total_unread(data, items):
    """顶层未读总数优先；无则数本页未读。条目无已读字段但有总数时，
    按列表新→旧把前 N 条标未读（未读必然是最新的那批）。"""
    total = None
    for k in ("unread_count", "unread_notice_count", "notice_unread_count",
              "unread", "count_unread"):
        v = data.get(k) if isinstance(data, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            total = int(v)
            break
    if total is None:
        total = sum(1 for it in items if it["unread"])
    elif total > 0 and items and not any(it["_unread_known"] for it in items):
        for it in items[:total]:
            it["unread"], it["has_read"] = True, False
    for it in items:
        it.pop("_unread_known", None)
    return max(0, total)


def notices_list(query):
    cookie = _require_login("通知列表")
    # 参数形状对照成熟项目 cv-cat/DouYin_Spider 的通知实现（协议事实）：
    # notice_group 必须为合法分组（960 综合/700 全部/401 粉丝/601 @我/
    # 2 评论/3 点赞），传 0 服务端直接 status_code=5 参数不合法；
    # is_new_notice/is_mark_read 必带（is_mark_read=1 打开即标已读，
    # 未读状态以本次响应为准回传前端角标）。翻页用响应 min_time/max_time
    # 成对回传，cursor 编码为 "min_time:max_time" 对前端保持不透明。
    cursor = str((query.get("cursor") or ["0"])[0] or "0")
    min_time, _, max_time = cursor.partition(":")
    params = {"count": "20", "notice_group": "960",
              "is_new_notice": "1", "is_mark_read": "1",
              "min_time": min_time or "0", "max_time": max_time or "0"}
    try:
        data = srv.api_get("/aweme/v1/web/notice/", params, cookie,
                           referer="https://www.douyin.com/?recommend=1")
    except Exception as e:
        raise ValueError(f"通知接口获取失败：{e}（notice 接口可能需要完整登录态，"
                         "请本机扫码登录后重试）")
    if isinstance(data, dict) and data.get("status_code") not in (0, None):
        raise ValueError(f"通知接口被拒绝 status_code={data.get('status_code')} "
                         f"{data.get('status_msg') or ''}（请确认已扫码登录）")
    data = data if isinstance(data, dict) else {}
    raw_list = (data.get("notice_list_v2") or data.get("notice_list")
                or data.get("notices") or [])
    items = [parse_notice_item(r) for r in raw_list if isinstance(r, dict)]
    unread_count = _notice_total_unread(data, items)
    has_more = bool(data.get("has_more")) and bool(items)
    next_cursor = f"{data.get('min_time') or 0}:{data.get('max_time') or 0}"
    return {"success": True, "items": items, "notices": items,
            "count": len(items), "unread_count": unread_count,
            "has_more": has_more, **_cursor_pair(next_cursor)}


def _messages_unavailable(what, detail=""):
    raise ValueError(
        f"{what}暂时拿不到：抖音私信走 imapi.douyin.com 的 IM 协议"
        "（需 IM token + protobuf/WebSocket 长连接），网页版没有公开的只读"
        "HTTP 接口，后端直连会被拒。已预留接口形状，待本机登录态下验证"
        "IM token 路线后再接通。" + (f"（本次尝试结果：{detail}）" if detail else ""))


def messages_conversations():
    cookie = _require_login("私信列表")
    # 先试网页侧可能的只读端点，拿不到再明确报错（不假装空列表）
    try:
        data = srv.api_get("/aweme/v1/web/im/conversation/list/",
                           {"count": "20"}, cookie,
                           referer="https://www.douyin.com/")
        if isinstance(data, dict) and data.get("status_code") in (0, None):
            raw_list = (data.get("conversations") or data.get("conversation_list")
                        or [])
            items = [{"conversation_id": str(c.get("conversation_id")
                                             or c.get("id") or ""),
                      "nickname": (c.get("user") or {}).get("nickname") or "",
                      "avatar": srv._first_url(
                          (c.get("user") or {}).get("avatar_thumb")),
                      "last_message": c.get("last_message") or "",
                      "unread_count": c.get("unread_count") or 0,
                      "update_time": c.get("update_time") or 0}
                     for c in raw_list if isinstance(c, dict)]
            return {"success": True, "items": items, "has_more": False,
                    **_cursor_pair("0")}
        detail = f"status_code={data.get('status_code')} {data.get('status_msg') or ''}"
    except Exception as e:
        detail = str(e)
    _messages_unavailable("私信会话列表", detail)


def messages_history(query):
    _require_login("私信记录")
    conv = (query.get("conversation_id") or [""])[0]
    if not conv:
        raise ValueError("缺少 conversation_id")
    _messages_unavailable("私信记录")


# ---------------------------------------------------------------- 搜索增强
# 参数对照 DouYin_Spider 搜索实现核对的协议事实自写（无许可证，不抄代码）：
# - 视频频道走 /aweme/v1/web/search/item/ + aweme_video_web，
#   不是 general/search/single（旧版拿综合接口查视频频道，
#   status_code=0 但返回 0 条，自检还误判通过）；
# - 综合频道 general/search/single 只认 aweme_general，筛选走
#   filter_selected JSON，版本 190600/19.6.0；
# - list_type=single（multi 静默空结果）、from_group_id/pc_search_top_1_params
#   浏览器都发、need_filter_settings 首屏 1 翻页 0；
# - uifid（UIFID_TEMP/UIFID Cookie，参数+请求头）与 verifyFp/fp
#   （s_v_web_id）缺了会静默空结果。webid 本地 Cookie 里没有，不编造。
def _search_identity(cookie):
    cookies = srv.parse_cookie(cookie) if hasattr(srv, "parse_cookie") else {}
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
    """搜索为空的真实原因：status_code/msg、search_nil_type、容器条数。"""
    if hasattr(srv, "_search_nil_detail"):
        return srv._search_nil_detail(data)
    if not isinstance(data, dict):
        return f"响应不是对象（{type(data).__name__}）"
    parts = [f"status_code={data.get('status_code')}"]
    if str(data.get("status_msg") or "").strip():
        parts.append(str(data["status_msg"]).strip())
    nil = data.get("search_nil_info")
    if isinstance(nil, dict) and nil:
        nil_type = (nil.get("search_nil_type") or nil.get("nil_type")
                    or nil.get("type") or "")
        if nil_type:
            parts.append(f"search_nil_type={nil_type}")
    for key in ("data", "aweme_list", "user_list"):
        v = data.get(key)
        if isinstance(v, (list, dict)):
            parts.append(f"{key}={len(v)}条")
    if "has_more" in data:
        parts.append(f"has_more={data.get('has_more')}")
    return "，".join(parts)


def _search_params(keyword, channel, offset, cookie):
    """按频道组装 (path, params, headers, count)。
    aweme_video_web -> search/item；aweme_general -> general/search/single；
    其余频道（话题/音乐等无成熟对照）沿用 general/search/single，
    只修正已确认的通用字段（list_type/from_group_id/身份参数）。"""
    offset = int(offset or 0)
    identity, headers = _search_identity(cookie)
    need_filter = "1" if offset == 0 else "0"
    if channel == "aweme_video_web":
        params = {"keyword": keyword, "search_channel": channel,
                  "enable_history": "1", "sort_type": "0",
                  "publish_time": "0", "filter_duration": "",
                  "search_range": "0", "search_source": "normal_search",
                  "query_correct_type": "1", "is_filter_search": "1",
                  "from_group_id": "", "offset": str(offset), "count": "16",
                  "need_filter_settings": need_filter,
                  "list_type": "single", "pc_search_top_1_params": "",
                  "version_code": "170400", "version_name": "17.4.0",
                  "round_trip_time": "50"}
        params.update(identity)
        return "/aweme/v1/web/search/item/", params, headers, 16
    if channel == "aweme_general":
        params = {"keyword": keyword, "search_channel": channel,
                  "enable_history": "1",
                  "filter_selected": ('{"sort_type":"0","publish_time":"0",'
                                      '"filter_duration":"","search_range":"",'
                                      '"content_type":""}'),
                  "search_source": "tab_search", "query_correct_type": "1",
                  "is_filter_search": "0", "from_group_id": "",
                  "disable_rs": "0", "offset": str(offset), "count": "15",
                  "need_filter_settings": need_filter,
                  "list_type": "single",
                  "pc_search_top_1_params": '{"enable_ai_search_top_1":1}',
                  "search_id": "", "version_code": "190600",
                  "version_name": "19.6.0", "round_trip_time": "0"}
        params.update(identity)
        return ("/aweme/v1/web/general/search/single/", params, headers, 15)
    params = {"keyword": keyword, "search_channel": channel,
              "search_source": "tab_search", "query_correct_type": "1",
              "is_filter_search": "0", "from_group_id": "",
              "disable_rs": "0", "offset": str(offset), "count": "20",
              "need_filter_settings": need_filter, "list_type": "single",
              "pc_search_top_1_params": '{"enable_ai_search_top_1":1}',
              "sort_type": "0", "publish_time": "0", "search_id": "",
              "version_code": "170400", "version_name": "17.4.0"}
    params.update(identity)
    return "/aweme/v1/web/general/search/single/", params, headers, 20


def _webview_fallback(path, params, cookie, keyword):
    fn = getattr(srv, "webview_search", None)
    if fn is None:
        return None
    base = srv._base_params(cookie) if hasattr(srv, "_base_params") else {}
    data = fn(path, {**base, **params}, keyword)
    if isinstance(data, dict) and not any(
            k in _search_nil_detail(data).lower()
            for k in ("antispam", "verify_check", "captcha")):
        clear = getattr(srv, "clear_search_verify_cooldown", None)
        if clear:
            clear()
        return data
    return None


def _search_single(keyword, channel, offset, cookie, referer_type="general"):
    import uuid as _uuid
    referer = ("https://www.douyin.com/search/"
               + urllib.parse.quote(keyword)
               + f"?aid={_uuid.uuid4()}&type={referer_type}")
    path, params, headers, _count = _search_params(
        keyword, channel, offset, cookie)
    # v1.4.4 桌面优先同源（后端必被 verify/2483 时不再先撞墙）；
    # 同源失败原因记在 srv.webview_diag_text，报错时透传
    _wv_tried = False
    if getattr(srv, "webview_available", lambda: False)():
        _wv_tried = True
        wv = _webview_fallback(path, params, cookie, keyword)
        if wv is not None:
            return wv
    gate = getattr(srv, "search_gate", None)
    try:
        if gate:
            gate(keyword, referer_type)
    except ValueError as e:
        # 冷却期：桌面版走 WebView 同源 fetch 通道（同一次搜索只试一次，
        # v1.4.5：此前桌面优先+冷却+verify 三处重复调，79 秒才失败）
        wv = None if _wv_tried else _webview_fallback(
            path, params, cookie, keyword)
        if wv is not None:
            return wv
        raise
    data = srv.api_get(path, params, cookie, referer=referer,
                       extra_headers=headers or None)
    # verify_check 空结果：WebView 同源 fetch 再试一次（页面 secsdk
    # 动态签名），成功就不用让用户开验证窗口反复验证
    if isinstance(data, dict) and any(
            k in _search_nil_detail(data).lower()
            for k in ("antispam", "verify_check", "captcha")):
        wv = None if _wv_tried else _webview_fallback(
            path, params, cookie, keyword)
        if wv is not None:
            return wv
    if isinstance(data, dict) and data.get("status_code") not in (0, None):
        msg = data.get("status_msg") or ""
        if data.get("status_code") == 2483 or "登录" in msg:
            raise ValueError("搜索需要登录：请先在设置里扫码登录抖音账号再搜索"
                             f"（{_search_nil_detail(data)}）")
        raise ValueError(f"搜索接口 {_search_nil_detail(data)}"
                         "（多半被风控，稍后再试）")
    return data


def _raise_if_verify(data, keyword, referer_type):
    """响应是 verify_check 时标记冷却并抛结构化 need_verify（v1.3.4），
    调用方不再换频道重试加重风控。"""
    detail = _search_nil_detail(data)
    low = detail.lower()
    if any(k in low for k in ("antispam", "verify_check", "captcha")):
        mark = getattr(srv, "mark_search_verify", None)
        if mark:
            mark()
        exc = getattr(srv, "SearchVerifyRequired", ValueError)
        raise exc("搜索被抖音人机验证拦下（verify_check）："
                  f"接口返回 0 条（{detail}）。"
                  "点「打开验证窗口」完成一次验证后会自动重试",
                  keyword, referer_type)


def _search_with_fallback(keyword, channels, offset, cookie, referer_type):
    errors = []
    for channel in channels:
        try:
            data = _search_single(keyword, channel, offset, cookie,
                                  referer_type)
            _raise_if_verify(data, keyword, referer_type)
            return data
        except ValueError as e:
            if getattr(e, "need_verify", False) or "需要登录" in str(e):
                raise
            errors.append(f"{channel}: {e}")
    raise ValueError("搜索失败（" + "；".join(errors) + "）")


def _extract_search_awemes(data):
    """提取搜索作品原始对象，兼容 DouYin_Spider 形态：
    - search/item 与 general：data:[{aweme_info:{aweme_id,video,...}}, ...]
      （混排用户/话题卡片，没有 aweme_info 的跳过）
    - data:[{aweme_id,video,...}] 直挂、aweme_list:[...]、
      data:{aweme_list:[...]} 变体
    先结构化提取，提不到再全树兜底。"""
    out, seen = [], set()
    def add(node):
        if isinstance(node, dict) and node.get("aweme_id") \
                and isinstance(node.get("video"), dict):
            aid = str(node["aweme_id"])
            if aid not in seen:
                seen.add(aid)
                out.append(node)
    def add_list(v):
        if isinstance(v, list):
            for item in v:
                if isinstance(item, dict):
                    add(item.get("aweme_info") or item)
    if isinstance(data, dict):
        add_list(data.get("aweme_list"))
        inner = data.get("data")
        if isinstance(inner, list):
            add_list(inner)
        elif isinstance(inner, dict):
            add_list(inner.get("aweme_list"))
            add_list(inner.get("list"))
    if out:
        return out
    for node in _walk(data):
        if isinstance(node.get("aweme_info"), dict):
            add(node["aweme_info"])
        else:
            add(node)
    return out


def search_videos(query):
    keyword = ((query.get("keyword") or [""])[0] or "").strip()
    if not keyword:
        raise ValueError("请输入搜索关键词")
    try:
        offset = max(0, int((query.get("cursor") or ["0"])[0]))
    except (TypeError, ValueError):
        offset = 0
    cookie = _cookie_or_anon()
    errors = []
    # 主：视频频道 search/item；兜底：综合频道 general（aweme_info 混排）
    for channel in ("aweme_video_web", "aweme_general"):
        try:
            data = _search_single(keyword, channel, offset, cookie, "video")
            if offset == 0:
                _raise_if_verify(data, keyword, "video")
        except ValueError as e:
            if getattr(e, "need_verify", False) or "需要登录" in str(e):
                raise
            errors.append(f"{channel}: {e}")
            continue
        videos = []
        # 组装层过滤广告/直播/空壳条目，不动搜索请求与解析核心
        for node in srv.filter_valid_awemes(_extract_search_awemes(data)):
            try:
                videos.append(srv.video_info(srv.summarize(node)))
            except Exception:
                continue
        if videos:
            _path, _params, _headers, count = _search_params(
                keyword, channel, offset, cookie)
            has_more = bool(data.get("has_more"))
            next_cursor = str(offset + count if has_more else offset)
            return {"success": True, "items": videos, "videos": videos,
                    "count": len(videos), "has_more": has_more,
                    **_cursor_pair(next_cursor)}
        errors.append(f"{channel} 返回 0 条视频"
                      f"（{_search_nil_detail(data)}）")
    if offset > 0:
        # 翻页到末尾返回空是正常结束，不报错
        return {"success": True, "items": [], "videos": [], "count": 0,
                "has_more": False, **_cursor_pair(str(offset))}
    joined = "；".join(errors)
    low = joined.lower()
    if any(k in low for k in ("antispam", "verify_check", "captcha",
                              "风控", "人机", "验证码")):
        mark = getattr(srv, "mark_search_verify", None)
        if mark:
            mark()
        exc = getattr(srv, "SearchVerifyRequired", ValueError)
        raise exc(f"搜索被抖音人机验证拦下（verify_check：{joined}）。"
                  "点「打开验证窗口」完成一次验证后会自动重试",
                  keyword, "video")
    diag = srv.webview_diag_text() if hasattr(srv, "webview_diag_text") else ""
    raise ValueError(f"未搜到相关视频（{joined}；{diag}）。"
                     "关键词没问题的话多半是接口参数/解析失效，"
                     "复制自检报告发给维护者")


def search_topics(query):
    keyword = ((query.get("keyword") or [""])[0] or "").strip()
    if not keyword:
        raise ValueError("请输入搜索关键词")
    data = _search_with_fallback(
        keyword, ["aweme_topic_web", "aweme_challenge_web", "aweme_general"],
        0, _cookie_or_anon(), "topic")
    items, seen = [], set()
    for node in _walk(data.get("data") or data):
        title = node.get("cha_name") or node.get("challenge_name") \
            or node.get("topic_name")
        cid = node.get("cid") or node.get("challenge_id") or node.get("topic_id")
        if not title or not cid or str(cid) in seen:
            continue
        # 排除作品 text_extra 里的顺带话题（没有播放量字段的不要）
        view = (node.get("view_count") or node.get("count")
                or node.get("user_count") or node.get("play_count"))
        if view is None and "cha_name" not in node:
            continue
        seen.add(str(cid))
        items.append({"id": str(cid), "title": str(title), "name": str(title),
                      "desc": node.get("desc") or "",
                      "video_count": int(node.get("user_count") or 0),
                      "cover": srv._first_url(node.get("cover")) or "",
                      "view_count": int(view or 0)})
    return {"success": True, "items": items, "count": len(items)}


def search_music(query):
    keyword = ((query.get("keyword") or [""])[0] or "").strip()
    if not keyword:
        raise ValueError("请输入搜索关键词")
    data = _search_with_fallback(
        keyword, ["aweme_music_web", "aweme_general"], 0,
        _cookie_or_anon(), "music")
    items, seen = [], set()
    for node in _walk(data.get("data") or data):
        mid = node.get("music_id") or node.get("id_str")
        title = node.get("title")
        if not mid or not title or str(mid) in seen:
            continue
        if not (node.get("author") or node.get("owner_nickname")
                or node.get("cover_medium") or node.get("cover_large")):
            continue  # 排除非音乐卡片的 id/title
        seen.add(str(mid))
        cover = (srv._first_url(node.get("cover_medium"))
                 or srv._first_url(node.get("cover_large"))
                 or srv._first_url(node.get("cover_thumb"))
                 or srv._first_url(node.get("cover")))
        duration = node.get("duration") or 0
        if isinstance(duration, (int, float)) and duration > 3600:
            duration = duration // 1000
        items.append({"id": str(mid), "title": str(title),
                      "author": node.get("author")
                      or node.get("owner_nickname") or "",
                      "cover": cover, "duration": int(duration or 0),
                      "play_url": srv._first_url(node.get("play_url")) or "",
                      "use_count": int(node.get("user_count") or node.get("use_count") or 0)})
    return {"success": True, "items": items, "count": len(items)}


_FEED_BUDGET_SECONDS = 8.0   # 首屏扫描预算，超时先出已扫到的
_FEED_FIRST_BATCH = 16       # 好友优先的第一批作者数
_feed_refreshing = set()
_feed_refresh_lock = threading.Lock()


def _all_user_secs(kind, cap=500, deadline=None):
    """拉全关注/粉丝 sec_uid（上限 cap），10 分钟缓存。
    v1.4.5：deadline 内翻不完就先返回已拉部分（不缓存为全量），
    名单串行翻页此前不在首屏预算内，是 43 秒的主因。"""
    try:
        sec = _self_sec_uid(_require_login("关注动态"))
    except Exception:
        sec = ""
    cache_key = srv._ck("user-secs", kind, sec, cap)
    hit = srv._cache_get(cache_key)
    if hit is not None:
        return hit
    import time as _time
    items, fcursor, complete = [], "0", True
    while len(items) < cap:
        if deadline and items and _time.monotonic() > deadline:
            complete = False
            break
        page = _user_list(kind, {"cursor": [fcursor]})
        items.extend(page["items"])
        if not page["has_more"] or not page["items"]:
            break
        fcursor = str(page["cursor_str"])
    result = (items[:cap], {u["sec_uid"] for u in items if u.get("sec_uid")})
    if not complete:
        return result  # 部分名单不进 10 分钟缓存，后台全量会补
    return srv._cache_put(cache_key, result, 600)


def following_feed(query):
    """关注动态流（v1.4.4 提速重做，Gao 实测 36.7 秒）：
    关注/粉丝名单 10 分钟缓存且并行拉；好友优先分批扫描，首屏
    预算 8 秒超时先出已扫结果、剩余后台补全进缓存；有缓存直接
    先出（refresh 也先出旧缓存+后台刷新），不再白屏等全量。"""
    cookie = _require_login("关注动态")
    sec = _self_sec_uid(cookie)
    scope = ((query.get("scope") or ["all"])[0] or "all").strip()
    if scope not in ("all", "friends"):
        scope = "all"
    refresh = ((query.get("refresh") or ["0"])[0] or "0") in ("1", "true")
    try:
        offset = max(0, int((query.get("cursor") or ["0"])[0]))
    except (TypeError, ValueError):
        offset = 0
    cache_key = srv._ck("following-feed", sec, scope)
    cached = srv._cache_get(cache_key)
    if cached is not None:
        merged, meta = cached
        if refresh:
            _feed_background_refresh(cache_key, cookie, scope)
            meta = {**meta, "refreshing": True}
        return _feed_page(merged, meta, offset)

    import time as _time
    _t0 = _time.monotonic()
    _deadline = _t0 + _FEED_BUDGET_SECONDS
    _list_deadline = _t0 + min(3.0, _FEED_BUDGET_SECONDS * 0.5)
    with ThreadPoolExecutor(max_workers=2) as ex:
        f_following = ex.submit(_all_user_secs, "following",
                                deadline=_list_deadline)
        f_follower = ex.submit(_all_user_secs, "follower",
                               deadline=_list_deadline)
        # v1.4.6 硬超时：result() 无上限曾让名单翻页拖到 45 秒，
        # 预算形同虚设。超时先用已缓存/空名单降级，不无限等。
        try:
            followings, following_secs = f_following.result(
                timeout=max(0.5, _list_deadline - _time.monotonic()) + 1.0)  # +1s 等部分名单返回
        except Exception:
            followings, following_secs = [], set()
        try:
            _followers, follower_secs = f_follower.result(timeout=0.5)
        except Exception:
            follower_secs = set()
    if not following_secs:
        raise ValueError("关注列表为空，先关注几位作者再看动态")
    friend_secs = following_secs & follower_secs
    for u in followings:
        if u.get("follow_status") == 2 and u.get("sec_uid"):
            friend_secs.add(u["sec_uid"])
    ordered = sorted(followings,
                     key=lambda u: 0 if u.get("sec_uid") in friend_secs else 1)
    if scope == "friends":
        ordered = [u for u in ordered if u.get("sec_uid") in friend_secs]
        if not ordered:
            raise ValueError("暂无互关好友，或粉丝列表没拉全，稍后刷新再试")
    secs = [u["sec_uid"] for u in ordered if u.get("sec_uid")][:200]
    meta = {"following_total": len(following_secs),
            "friend_count": len(friend_secs), "scope": scope}
    first = secs[:_FEED_FIRST_BATCH]
    _remain = max(1.0, _deadline - _time.monotonic())
    merged = _scan_authors(first, cookie, friend_secs, budget=_remain)
    meta["authors_scanned"] = len(first)
    meta["partial"] = len(secs) > len(first)
    srv._cache_put(cache_key, (merged, meta), 600)
    if len(secs) > len(first) or len(following_secs) >= 100:
        # 后台拉全名单+全量扫描补缓存（首屏可能只用了部分名单）
        _feed_background_full(cache_key, cookie, scope, meta)
    return _feed_page(merged, meta, offset)


def _scan_authors(secs, cookie, friend_secs, budget=None):
    """并发扫作者最新作品；budget 内未完成的放弃等待（后台补）。"""
    import time as _time
    merged, seen = [], set()

    def _latest(s):
        try:
            items = srv.fetch_user_videos(s, cookie, "0", 10)["items"]
        except Exception:
            return []
        items = sorted(items, key=lambda v: v.get("create_time") or 0,
                       reverse=True)[:5]
        for v in items:
            v["is_friend"] = s in friend_secs
        return items

    from concurrent.futures import wait as _wait
    ex = ThreadPoolExecutor(max_workers=12)
    futures = [ex.submit(_latest, s) for s in secs]
    # v1.4.5：等完成的、到点就走。此前按提交顺序逐个等，
    # 超时后每个未完成作者还再等 0.1 秒，预算形同虚设。
    done, _pending = _wait(futures, timeout=budget)
    for fut in done:
        try:
            videos = fut.result()
        except Exception:
            continue
        for v in videos:
            if str(v["aweme_id"]) not in seen:
                seen.add(str(v["aweme_id"]))
                merged.append(v)
    ex.shutdown(wait=False, cancel_futures=True)
    merged.sort(key=lambda v: v.get("create_time") or 0, reverse=True)
    return merged


def _feed_background_scan(cache_key, secs, cookie, friend_secs, meta):
    def run():
        try:
            merged = _scan_authors(secs, cookie, friend_secs)
            full_meta = {**meta, "authors_scanned": len(secs),
                         "partial": False}
            srv._cache_put(cache_key, (merged, full_meta), 600)
        except Exception:
            pass
    threading.Thread(target=run, daemon=True).start()


def _feed_background_full(cache_key, cookie, scope, meta):
    """后台拉全名单（无 deadline）+ 全量扫描，补进缓存。"""
    def run():
        try:
            with ThreadPoolExecutor(max_workers=2) as ex:
                followings, following_secs = ex.submit(
                    _all_user_secs, "following").result()
                try:
                    _f, follower_secs = ex.submit(
                        _all_user_secs, "follower").result()
                except Exception:
                    follower_secs = set()
            friend_secs = following_secs & follower_secs
            for u in followings:
                if u.get("follow_status") == 2 and u.get("sec_uid"):
                    friend_secs.add(u["sec_uid"])
            ordered = sorted(
                followings,
                key=lambda u: 0 if u.get("sec_uid") in friend_secs else 1)
            if scope == "friends":
                ordered = [u for u in ordered
                           if u.get("sec_uid") in friend_secs]
            secs = [u["sec_uid"] for u in ordered if u.get("sec_uid")][:200]
            merged = _scan_authors(secs, cookie, friend_secs)
            full_meta = {**meta, "following_total": len(following_secs),
                         "friend_count": len(friend_secs),
                         "authors_scanned": len(secs), "partial": False}
            srv._cache_put(cache_key, (merged, full_meta), 600)
        except Exception:
            pass
    threading.Thread(target=run, daemon=True).start()


def _feed_background_refresh(cache_key, cookie, scope):
    with _feed_refresh_lock:
        if cache_key in _feed_refreshing:
            return
        _feed_refreshing.add(cache_key)

    def run():
        try:
            # 名单缓存也失效重拉，作品缓存 60 秒自然过期
            for kind in ("following", "follower"):
                srv._cache_put(srv._ck("user-secs", kind,
                                       _self_sec_uid(cookie), 500),
                               None, 0)
            srv._cache_put(cache_key, None, 0)
            following_feed({"scope": [scope], "cursor": ["0"]})
        except Exception:
            pass
        finally:
            with _feed_refresh_lock:
                _feed_refreshing.discard(cache_key)
    threading.Thread(target=run, daemon=True).start()


def _feed_page(merged, meta, offset):
    merged = srv.filter_valid_items(list(merged))
    page_items = merged[offset:offset + 20]
    videos = []
    for v in page_items:
        info = srv.video_info(v)
        info["is_friend"] = bool(v.get("is_friend"))
        videos.append(info)
    has_more = offset + 20 < len(merged)
    return {"success": True, "items": videos, "videos": videos,
            "count": len(videos), "has_more": has_more,
            "source": "aggregate:following+user-videos", **meta,
            **_cursor_pair(str(offset + 20 if has_more else offset))}


# ---------------------------------------------------------------- 收藏夹
def _collection_info(raw):
    cover = raw.get("cover") or raw.get("collects_cover") or {}
    return {"id": str(raw.get("collects_id") or raw.get("id") or ""),
            "name": raw.get("collects_name") or raw.get("name") or "",
            "count": raw.get("collects_count") or raw.get("video_count")
            or raw.get("count") or 0,
            "secret": bool(raw.get("secret") or raw.get("is_private")),
            "desc": raw.get("desc") or raw.get("description") or "",
            "is_default": bool(raw.get("is_default")),
            "videos": [],
            "cover": srv._first_url(cover) if isinstance(cover, dict)
            else (cover or "")}


def collections_list():
    cookie = _require_login("收藏夹列表")
    # count 对照 DouYin_Spider 为 20，靠 cursor 翻页拉全（上限 10 页）
    raw_list, ccursor = [], "0"
    for _ in range(10):
        data = srv.api_get("/aweme/v1/web/collects/list/",
                           {"cursor": ccursor, "count": "20"}, cookie,
                           referer="https://www.douyin.com/?recommend=1")
        srv._check_status(data, "收藏夹列表")
        page = (data.get("collects_list") or data.get("collects")
                or data.get("list") or [])
        raw_list.extend(page)
        if not data.get("has_more") or not page:
            break
        ccursor = str(data.get("cursor") or "0")
    items = [_collection_info(c) for c in raw_list if isinstance(c, dict)]
    items = [c for c in items if c["id"]]
    return {"success": True, "items": items, "count": len(items)}


def collections_create(body):
    cookie = _require_login("新建收藏夹")
    name = str(body.get("name") or "").strip()
    if not name:
        raise ValueError("收藏夹名称不能为空")
    # 形状证据：collects/maintain/ body action=1 / collects_name / secret
    result = _write_request(
        "/aweme/v1/web/collects/maintain/", {},
        {"action": "1", "collects_name": name,
         "secret": "1" if body.get("secret") else "0"},
        cookie, "新建收藏夹", host="www.douyin.com",
        referer="https://www.douyin.com/user/self?showTab=favorite_collection")
    created = {}
    for node in _walk(result):
        if node.get("collects_id"):
            created = _collection_info(node)
            break
    return {"success": True, "message": f"收藏夹「{name}」已创建",
            "item": created or {"id": "", "name": name, "count": 0,
                                "secret": bool(body.get("secret")),
                                "cover": ""},
            "status_code": result.get("status_code", 0)}


def collections_rename(body):
    cookie = _require_login("重命名收藏夹")
    cid = str(body.get("id") or body.get("collects_id") or "").strip()
    name = str(body.get("name") or "").strip()
    if not cid or not name:
        raise ValueError("缺少收藏夹 id 或新名称")
    result = _write_request(
        "/aweme/v1/web/collects/maintain/", {},
        {"action": "2", "collects_id": cid, "collects_name": name},
        cookie, "重命名收藏夹", host="www.douyin.com",
        referer="https://www.douyin.com/user/self?showTab=favorite_collection")
    return {"success": True, "id": cid, "name": name,
            "message": "收藏夹已重命名",
            "status_code": result.get("status_code", 0)}


def collections_move(body):
    cookie = _require_login("移动收藏")
    aweme_id = str(body.get("aweme_id") or "").strip()
    cid = str(body.get("collection_id") or body.get("collects_id")
              or "").strip()
    action = str(body.get("action") or "add").strip()
    if not aweme_id or not cid:
        raise ValueError("缺少 aweme_id 或 collection_id")
    if action not in ("add", "remove"):
        raise ValueError("action 需为 add|remove")
    # 入夹形状证据：collects/video/move/ 参数全在 query、body 为空；
    # 移出用 from_collects_id（形状待本机验证）
    # 对照 DouYin_Spider：入夹带 move_collects_list+to_collects_id，
    # 移出只带 from_collects_id（不带 to_collects_id=0），均带 collects_name
    params = {"item_ids": aweme_id, "item_type": "2",
              "collects_name": str(body.get("name") or
                                   body.get("collects_name") or "")}
    if action == "add":
        params["move_collects_list"] = cid
        params["to_collects_id"] = cid
        params["update_collects_sort"] = "true"
    else:
        params["from_collects_id"] = cid
    result = _write_request(
        "/aweme/v1/web/collects/video/move/", params, {}, cookie,
        "加入收藏夹" if action == "add" else "移出收藏夹",
        host="www.douyin.com",
        referer="https://www.douyin.com/user/self?showTab=favorite_collection")
    return {"success": True, "aweme_id": aweme_id, "collection_id": cid,
            "action": action,
            "message": "已加入收藏夹" if action == "add" else "已移出收藏夹",
            "status_code": result.get("status_code", 0)}


def collections_download(body):
    cookie = _require_login("收藏夹批量下载")
    cid = str(body.get("id") or body.get("collects_id") or "").strip()
    if not cid:
        raise ValueError("缺少收藏夹 id")
    items, cursor = [], "0"
    while len(items) < 500:
        data = srv.api_get("/aweme/v1/web/collects/video/list/",
                           {"collects_id": cid, "cursor": cursor,
                            "count": "20"}, cookie,
                           referer="https://www.douyin.com/user/self"
                                   "?showTab=favorite_collection")
        srv._check_status(data, "收藏夹作品")
        raw_page = data.get("aweme_list") or []
        page = srv.summarize_list(raw_page)
        items.extend(page)
        if not data.get("has_more") or not raw_page:
            break
        cursor = str(data.get("cursor") or "0")
    if not items:
        raise ValueError("该收藏夹没有可下载的作品，或接口被风控")
    downloaded = srv.downloaded_aweme_ids()
    queued = [it for it in items if str(it["aweme_id"]) not in downloaded]
    for item in queued:
        srv.enqueue_download(item, cookie)
    return {"success": True, "id": cid, "total": len(items),
            "queued": len(queued), "skipped": len(items) - len(queued),
            "message": f"已加入下载队列 {len(queued)} 个作品"
            + (f"，跳过已下载 {len(items) - len(queued)} 个"
               if len(items) > len(queued) else "")}


# ---------------------------------------------------------------- 评论工具
def _all_comments_raw(aweme_id, cookie, include_replies=True,
                      max_pages=25, max_total=3000, time_budget=50):
    """翻页拉一级评论（+子评论），返回 ([(raw, parent_cid)], truncated)。
    一级评论按 cursor 串行翻页（每页 50 条、最多 25 页）；子评论补拉
    并发进行。整体有 time_budget 秒预算：大评论区到时先返回已拿到的
    部分并标记 truncated，避免前端等到超时。"""
    deadline = time.time() + time_budget
    truncated = False
    parents, seen = [], set()
    cursor, pages = "0", 0
    while pages < max_pages and len(parents) < max_total:
        if time.time() > deadline:
            truncated = True
            break
        data = srv._comments_page_raw(aweme_id, cookie, cursor, 50)
        comments = data.get("comments") or []
        pages += 1
        for c in comments:
            if not isinstance(c, dict):
                continue
            cid = str(c.get("cid") or "")
            if cid and cid not in seen:
                seen.add(cid)
                parents.append(c)
        if not data.get("has_more") or not comments:
            break
        cursor = str(data.get("cursor") or "0")
    if not include_replies:
        return [(c, "") for c in parents], truncated

    def _replies_of(c):
        cid = str(c.get("cid") or "")
        subs = [x for x in (c.get("reply_comment") or [])
                if isinstance(x, dict)]
        if (c.get("reply_comment_total") or 0) > len(subs) and cid:
            rcursor, rpages = "0", 0
            while rpages < 3:
                try:
                    rdata = srv._replies_page_raw(aweme_id, cid, cookie,
                                                  rcursor, 50)
                except Exception:
                    break
                rcomments = [x for x in (rdata.get("comments") or [])
                             if isinstance(x, dict)]
                subs.extend(rcomments)
                rpages += 1
                if not rdata.get("has_more") or not rcomments:
                    break
                rcursor = str(rdata.get("cursor") or "0")
        return cid, subs

    reply_map = {}
    remaining = deadline - time.time()
    if remaining > 1:
        from concurrent.futures import as_completed
        ex = ThreadPoolExecutor(max_workers=6)
        futures = {ex.submit(_replies_of, c): c for c in parents}
        try:
            for fut in as_completed(futures, timeout=remaining):
                try:
                    cid, subs = fut.result()
                    reply_map[cid] = subs
                except Exception:
                    pass
        except Exception:
            truncated = True
        ex.shutdown(wait=False)
    else:
        truncated = True
    out = []
    for c in parents:
        cid = str(c.get("cid") or "")
        out.append((c, ""))
        subs = reply_map.get(cid)
        if subs is None:  # 子评论补拉超时：至少保留接口内嵌的子评论
            subs = [x for x in (c.get("reply_comment") or [])
                    if isinstance(x, dict)]
        for sub in subs:
            scid = str(sub.get("cid") or "")
            if scid and scid not in seen:
                seen.add(scid)
                out.append((sub, cid))
            if len(out) >= max_total:
                return out, True
    return out, truncated


def comments_export(body):
    aweme_id = str(body.get("aweme_id") or "").strip()
    if not aweme_id:
        raise ValueError("缺少 aweme_id")
    include_replies = body.get("include_replies", True)
    cookie = _cookie_or_anon()
    rows, truncated = _all_comments_raw(aweme_id, cookie, bool(include_replies))
    out_dir = _download_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"comments_{aweme_id}_{int(time.time())}.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["cid", "parent_cid", "user", "sec_uid", "text",
                         "digg_count", "create_time", "ip_label",
                         "reply_to_user"])
        for raw, parent_cid in rows:
            info = srv.comment_info(raw)
            writer.writerow([info["cid"], parent_cid,
                             info["user"]["nickname"],
                             info["user"]["sec_uid"], info["text"],
                             info["digg_count"], info["create_time"],
                             info["ip_label"], info["reply_to_user_name"]])
    return {"success": True, "path": str(path), "count": len(rows),
            "truncated": truncated,
            "message": f"已导出 {len(rows)} 条评论到 {path}"
            + ("（评论区较大，已按时间预算截断，可再导出一次补齐）"
               if truncated else "")}


def _comment_image_urls(raw):
    """从评论原始对象提取图片原图地址：每个图片对象只取一个地址
    （origin_url > download_url > large_url > url_list 首个），
    并按 URL 路径去重（同一图多个 CDN 域名只留一份）；
    排除头像/表情/封面小图字段。"""
    urls, seen_paths = [], set()

    def add(u):
        if not (isinstance(u, str) and u.startswith("http")):
            return
        u = srv.no_watermark(u)
        key = urllib.parse.urlparse(u).path
        if key not in seen_paths:
            seen_paths.add(key)
            urls.append(u)

    def first_of(node):
        if isinstance(node, dict):
            for key in ("origin_url", "download_url", "large_url",
                        "url_list", "url"):
                v = node.get(key)
                if isinstance(v, dict) and v.get("url_list"):
                    return v["url_list"][0]
                if isinstance(v, list) and v and isinstance(v[0], str):
                    return v[0]
                if isinstance(v, str) and v.startswith("http"):
                    return v
        return ""

    def visit(node):
        if isinstance(node, dict):
            for k, v in node.items():
                low = k.lower()
                if any(x in low for x in ("avatar", "sticker", "emoji",
                                          "cover")):
                    continue
                if low in ("image_list", "images", "photo_list") \
                        and isinstance(v, list):
                    for entry in v:
                        add(first_of(entry))
                    continue
                if low == "image" and isinstance(v, dict):
                    add(first_of(v))
                    continue
                visit(v)
        elif isinstance(node, list):
            for v in node:
                visit(v)
    visit(raw)
    return urls


def comments_images_download(body):
    aweme_id = str(body.get("aweme_id") or "").strip()
    if not aweme_id:
        raise ValueError("缺少 aweme_id")
    cookie = _cookie_or_anon()
    rows, truncated = _all_comments_raw(aweme_id, cookie, include_replies=True)
    found = []
    for raw, _parent in rows:
        for url in _comment_image_urls(raw):
            if url not in found:
                found.append(url)
    out_dir = _download_dir() / srv.safe_name(f"评论图片_{aweme_id}", 80)
    out_dir.mkdir(parents=True, exist_ok=True)
    def _one(pair):
        i, url = pair
        m = re.search(r"\.(jpg|jpeg|png|webp|gif)(?:\?|$)", url, re.I)
        ext = (m.group(1).lower() if m else "jpg")
        fp = out_dir / f"{i:03d}.{ext}"
        if fp.exists() and fp.stat().st_size > 0:
            return True
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": srv.UA,
                              "Referer": "https://www.douyin.com/"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read()
            if len(data) < 100:
                return False
            fp.write_bytes(data)
            return True
        except Exception:
            return False
    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(_one, enumerate(found, 1)))
    downloaded = sum(1 for ok in results if ok)
    failed = len(results) - downloaded
    return {"success": True, "count": downloaded, "found": len(found),
            "failed": failed, "dir": str(out_dir), "truncated": truncated,
            "message": f"评论图片共 {len(found)} 张，已下载 {downloaded} 张"
            + (f"，失败 {failed} 张" if failed else "")
            + f"，保存在 {out_dir}"}


def comments_hot(query):
    aweme_id = ((query.get("aweme_id") or [""])[0] or "").strip()
    if not aweme_id:
        raise ValueError("缺少 aweme_id")
    cookie = _cookie_or_anon()
    comments, cursor = [], "0"
    for _ in range(3):  # 前 3 页里排热评，够覆盖热评区
        page = srv.fetch_comments(aweme_id, cookie, cursor, 20)
        comments.extend(page["comments"])
        if not page["has_more"] or not page["comments"]:
            break
        cursor = page["cursor"]
    seen, uniq = set(), []
    for c in comments:
        if c["cid"] not in seen:
            seen.add(c["cid"])
            uniq.append(c)
    uniq.sort(key=lambda c: c.get("digg_count") or 0, reverse=True)
    top = uniq[:20]
    return {"success": True, "items": top, "comments": top,
            "count": len(top), "total_scanned": len(uniq)}


# ---------------------------------------------------------------- 路由分发
_GET_ROUTES = {
    "/api/app/subscriptions": lambda q: _subs_payload(_load_subs()),
    "/api/app/library": library_list,
    "/api/app/library/stats": lambda q: library_stats(),
    "/api/app/profile/following": lambda q: _user_list("following", q),
    "/api/app/profile/followers": lambda q: _user_list("followers", q),
    "/api/app/profile/overview": lambda q: profile_overview(),
    "/api/app/notices": notices_list,
    "/api/app/messages/conversations": lambda q: messages_conversations(),
    "/api/app/messages/history": messages_history,
    "/api/app/search-videos": search_videos,
    "/api/app/search-topics": search_topics,
    "/api/app/search-music": search_music,
    "/api/app/following-feed": following_feed,
    "/api/app/collections": lambda q: collections_list(),
    "/api/app/comments/hot": comments_hot,
}

_POST_ROUTES = {
    "/api/app/subscriptions/add": subs_add,
    "/api/app/subscriptions/remove": subs_remove,
    "/api/app/subscriptions/settings": subs_settings,
    "/api/app/subscriptions/check-now": lambda b: subs_check_now(),
    "/api/app/subscriptions/mark-read": subs_mark_read,
    "/api/app/library/delete": library_delete,
    "/api/app/library/duplicates/clean": library_duplicates_clean,
    "/api/app/action/like": action_like,
    "/api/app/action/collect": action_collect,
    "/api/app/action/follow": action_follow,
    "/api/app/action/comment": action_comment,
    "/api/app/profile/edit": profile_edit,
    "/api/app/profile/work-action": profile_work_action,
    "/api/app/collections/create": collections_create,
    "/api/app/collections/rename": collections_rename,
    "/api/app/collections/move": collections_move,
    "/api/app/collections/download": collections_download,
    "/api/app/comments/export": comments_export,
    "/api/app/comments/images-download": comments_images_download,
}


def handle_get(path, query):
    handler = _GET_ROUTES.get(path)
    return handler(query) if handler else None


def handle_post(path, body):
    handler = _POST_ROUTES.get(path)
    return handler(body or {}) if handler else None
