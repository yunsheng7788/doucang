"""抖藏 v1.3.0 私信媒体后端测试：单元为主 + 隔离副本集成。

运行：python3 tests_v130.py
构造 protobuf 响应字节验证解析/分类/media 提取、envelope 字段、
媒体保存命名去重、SILK 魔数与无 pilk 时保存原始+note、匿名登录错误、
导出 job 形状、WebSocket 帧与 PushFrame 解析。
输出逐项 PASS/FAIL，退出码非 0 表示有失败。
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))
import dm_v130 as dm

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name +
          (f" | {detail}" if detail else ""))


# ---- 测试自带最小 protobuf 编码器（与被测实现独立，避免同错抵消）----
def varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def fv(no, v):
    return varint((no << 3) | 0) + varint(v)


def fb(no, data):
    if isinstance(data, str):
        data = data.encode()
    return varint((no << 3) | 2) + varint(len(data)) + data


def msg_bytes(mid, mtype, content, sender="1001", sec="SEC_PEER",
              ts=1735689600000, index=10, conv="0:1:1001:2002"):
    return (fb(1, conv) + fv(2, 1) + fv(3, mid) + fv(4, index) +
            fv(5, 777) + fv(6, mtype) + fv(7, int(sender)) +
            fb(8, json.dumps(content, ensure_ascii=False)) +
            fv(10, ts) + fb(14, sec))


def parse_one(raw, self_uid="2002", self_sec="SEC_ME"):
    return dm.parse_message(dm.pb_parse(raw), self_uid, self_sec)


# ---- 本地媒体 HTTP 服务 ----
MEDIA = {
    "/img.jpg": (b"\xff\xd8\xff\xe0" + b"j" * 4000, "image/jpeg"),
    "/vid.mp4": (b"\x00\x00\x00\x18ftypmp42" + b"v" * 9000, "video/mp4"),
    "/voice.silk": (b"#!SILK_V3" + b"s" * 2000, "application/octet-stream"),
    "/voice.mp3": (b"ID3\x03\x00" + b"m" * 3000, "audio/mpeg"),
    "/noext": (b"\x89PNG\r\n\x1a\n" + b"p" * 1000, "image/png"),
}


class MediaHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        item = MEDIA.get(self.path)
        if not item:
            self.send_response(404)
            self.end_headers()
            return
        body, ctype = item
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def fake_init(tmp, cookie="", api_request=None):
    def parse_cookie(c):
        out = {}
        for part in (c or "").split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                out[k.strip()] = v.strip()
        return out
    dm.init({
        "get_config": lambda: {"download_dir": str(tmp / "downloads"),
                               "cookie": cookie, "sec_uid": "SEC_ME"},
        "current_cookie": lambda cfg=None: cookie,
        "current_sec_uid": lambda cfg=None: "SEC_ME",
        "parse_cookie": parse_cookie,
        "DL_DIR": tmp / "downloads",
        "UA": "Mozilla/5.0 Chrome/139.0.0.0 Safari/537.36",
        "safe_name": lambda s, limit=60: __import__("re").sub(
            r'[\\/:*?"<>|\r\n]+', "_", str(s or "")).strip()[:limit] or "video",
        "api_get": lambda *a, **k: {"user": {"uid": "2002",
                                             "sec_uid": "SEC_ME"}},
        "api_request": api_request or (lambda *a, **k: {"data": []}),
    })


def main():
    tmp = Path(tempfile.mkdtemp(prefix="doucang-dm-test-"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), MediaHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    # ---------- 消息分类与 media 提取 ----------
    m = parse_one(msg_bytes(1, 7, {"text": "你好"}))
    check("文本消息分类", m["kind"] == "text" and m["text"] == "你好")
    m = parse_one(msg_bytes(2, 27, {"resource_url": {
        "origin_url_list": ["https://x/origin.jpg"],
        "url_list": ["https://x/thumb.jpg"]}, "width": 1080, "height": 1920}))
    check("图片取原图优先+宽高", m["kind"] == "image"
          and m["media"]["url"] == "https://x/origin.jpg"
          and m["media"]["width"] == 1080 and m["media"]["height"] == 1920)
    m = parse_one(msg_bytes(3, 30, {"resource_url": {
        "url_list": ["https://x/v.mp4"]},
        "cover": {"url_list": ["https://x/c.jpg"]}, "duration": 15000}))
    check("视频 media+封面+时长", m["kind"] == "video"
          and m["media"]["url"] == "https://x/v.mp4"
          and m["media"]["cover"] == "https://x/c.jpg"
          and m["media"]["duration_ms"] == 15000)
    m = parse_one(msg_bytes(4, 30, {"video": {"play_addr": {
        "url_list": ["https://x/v2.mp4"]}},
        "cover_url": {"url_list": ["https://x/c2.jpg"]}}))
    check("视频防御式形态(play_addr)", m["media"]["url"] == "https://x/v2.mp4"
          and m["media"]["cover"] == "https://x/c2.jpg")
    m = parse_one(msg_bytes(5, 17, {"resource_url": {
        "url_list": ["https://x/a.silk"]}, "duration": 3}))
    check("语音 media+秒时长转ms", m["kind"] == "voice"
          and m["media"]["url"] == "https://x/a.silk"
          and m["media"]["duration_ms"] == 3000)
    m = parse_one(msg_bytes(6, 109, {"resource_url": {
        "url_list": ["https://x/e.silk"]}}))
    check("加密语音归 voice", m["kind"] == "voice" and "加密" in m["text"])
    m = parse_one(msg_bytes(7, 5, {"url": {"url_list": ["https://x/e.gif"]}}))
    check("大表情 media", m["kind"] == "emoji"
          and m["media"]["url"] == "https://x/e.gif")
    m = parse_one(msg_bytes(8, 8, {"itemId": "7123456789012345678",
                                   "title": "分享的视频",
                                   "cover": {"url_list": ["https://x/s.jpg"]}}))
    check("分享视频 aweme_id/url/封面", m["kind"] == "share"
          and m["aweme_id"] == "7123456789012345678"
          and m["aweme_url"].endswith("/video/7123456789012345678")
          and m["media"]["cover"] == "https://x/s.jpg")
    m = parse_one(msg_bytes(9, 6, {"resource_url": {
        "url_list": ["https://x/f.pdf"]}, "file_name": "报告.pdf",
        "file_size": 12345}))
    check("文件 media+文件名大小", m["kind"] == "file"
          and m["media"]["file_name"] == "报告.pdf"
          and m["media"]["size"] == 12345)
    m = parse_one(msg_bytes(10, 105, {"title": "卡片标题"}))
    check("卡片归 other 带文本", m["kind"] == "other" and m["text"] == "卡片标题")
    m = parse_one(msg_bytes(11, 7, {"text": "我发的"}, sender="2002",
                            sec="SEC_ME"))
    check("is_self 判定", m["is_self"] is True)
    check("msg 契约字段齐全", all(k in m for k in (
        "id", "server_message_id", "index", "message_type", "kind", "text",
        "sender_uid", "sender_sec_uid", "is_self", "create_time", "media",
        "aweme_id", "aweme_url")))

    # ---------- envelope 构造 ----------
    env = dm.pb_parse(dm.build_envelope(2043, fv(2, 0), inbox_type=1))
    headers = {}
    for entry in dm.pb_msgs(env, 15):
        headers[dm.pb_str(entry, 1)] = dm.pb_str(entry, 2)
    check("envelope 会话字段", dm.pb_int(env, 1) == 2043
          and dm.pb_str(env, 3) == "0.1.8" and dm.pb_int(env, 6) == 1
          and dm.pb_str(env, 11) == "douyin_pc"
          and dm.pb_str(env, 21) == "douyin_web"
          and dm.pb_str(env, 22) == "web_sdk"
          and 2043 in dm.pb_msg(env, 8))
    check("envelope header 条目", headers.get("session_aid") == "6383"
          and headers.get("app_name") == "douyin_pc"
          and headers.get("timezone_name") == "Asia/Shanghai"
          and headers.get("deviceId") == "0")
    env = dm.pb_parse(dm.build_envelope(301, fb(1, "c1") + fv(5, 42),
                                        inbox_type=0))
    body301 = dm.pb_msg(dm.pb_msg(env, 8), 301)
    check("envelope 历史字段", dm.pb_int(env, 1) == 301
          and dm.pb_int(env, 6) == 0 and dm.pb_str(body301, 1) == "c1"
          and dm.pb_int(body301, 5) == 42)

    # ---------- 会话列表解析 ----------
    participant = lambda uid, sec: fb(1, fv(1, uid) + fb(5, sec))
    core = (fb(1, "0:1:1001:2002") + fv(2, 777) + fv(3, 1) +
            fb(4, "ticket-x") + fb(5, "") +
            fb(6, participant(1001, "SEC_PEER") + participant(2002, "SEC_ME")) +
            fb(50, fb(5, "") + fv(12, 2002) + fb(13, "SEC_ME")))
    entry = fb(1, core) + fb(2, msg_bytes(20, 27, {"resource_url": {
        "url_list": ["https://x/i.jpg"]}}, ts=1735689700000))
    data2043 = fb(1, entry)
    envelope_resp = fv(3, 0) + fb(6, fb(2043, data2043))
    data = dm._unwrap_envelope(envelope_resp, 2043)
    items = dm.parse_conversations(data, "2002", "SEC_ME")
    it = items[0] if items else {}
    check("会话解析字段", it.get("conversation_id") == "0:1:1001:2002"
          and it.get("conversation_short_id") == "777"
          and it.get("conversation_type") == 1
          and it.get("peer_sec_uid") == "SEC_PEER"
          and it.get("last_message") == "[图片]"
          and it.get("last_time") == 1735689700000
          and "unread_count" in it and "avatar" in it)

    def fake_user_info(path, params, cookie, method="GET", data=None, **k):
        assert path == "/aweme/v1/web/im/user/info/"
        secs = json.loads(data["sec_user_ids"])
        return {"data": [{"sec_uid": s, "nickname": "对方昵称",
                          "avatar_thumb": {"url_list": ["https://x/av.jpg"]}}
                         for s in secs]}
    fake_init(tmp, cookie="sessionid=abc", api_request=fake_user_info)
    items = dm._fill_nicknames(items, "sessionid=abc")
    check("昵称头像补齐", items[0]["nickname"] == "对方昵称"
          and items[0]["avatar"] == "https://x/av.jpg")

    # ---------- 历史解析 ----------
    hist = (fb(1, msg_bytes(31, 7, {"text": "第二条"}, index=2)) +
            fb(1, msg_bytes(30, 7, {"text": "第一条"}, index=1)) + fv(2, 999))
    msgs, cursor, has_more = dm.parse_history(dm.pb_parse(hist), "2002",
                                              "SEC_ME", cursor=0)
    check("历史解析排序+cursor", [x["text"] for x in msgs] == ["第一条", "第二条"]
          and cursor == 999 and has_more is True)
    msgs, cursor, has_more = dm.parse_history(dm.pb_parse(fv(2, 0)),
                                              "2002", "SEC_ME")
    check("历史空页 has_more=False", msgs == [] and has_more is False)

    # ---------- 媒体保存 ----------
    fake_init(tmp, cookie="")
    r = dm.save_media({"url": base + "/img.jpg", "kind": "image",
                       "conversation_name": "对方昵称", "message_id": "555",
                       "create_time": 1735689600000})
    check("图片保存到 私信媒体/<会话名>/ 且命名含日期+id+类型",
          r["success"] and "私信媒体" in r["path"]
          and "对方昵称" in r["path"]
          and r["file_name"].endswith("_555_image.jpg")
          and r["format"] == "jpg" and r["size"] > 4000, r["path"])
    r2 = dm.save_media({"url": base + "/img.jpg", "kind": "image",
                        "conversation_name": "对方昵称", "message_id": "555",
                        "create_time": 1735689600000})
    check("同名同大小去重跳过", r2.get("skipped") is True
          and "去重" in r2["note"] and r2["path"] == r["path"])
    save_dir = tmp / "另存"
    r = dm.save_media({"url": base + "/noext", "kind": "image",
                       "save_dir": str(save_dir), "message_id": "556",
                       "create_time": 1735689600000})
    check("无后缀按魔数判 png+另存目录", r["format"] == "png"
          and r["file_name"].endswith(".png")
          and str(save_dir) in r["path"])
    r = dm.save_media({"url": base + "/voice.silk", "kind": "voice",
                       "save_dir": str(save_dir), "message_id": "557",
                       "create_time": 1735689600000})
    try:
        import pilk  # noqa
        has_pilk = True
    except Exception:
        has_pilk = False
    if has_pilk:
        check("SILK 有 pilk 时转换或明确 note",
              r["converted"] or "SILK" in r["note"], str(r))
    else:
        check("SILK 无 pilk 保存原始+note 明说格式",
              r["format"] == "silk" and r["converted"] is False
              and r["file_name"].endswith(".silk")
              and "SILK" in r["note"] and "pilk" in r["note"], r["note"])
    check("魔数检测 AMR/OGG/WAV/MP3",
          dm.detect_format(b"#!AMR\nx")[0] == "amr"
          and dm.detect_format(b"OggSx")[0] == "ogg"
          and dm.detect_format(b"RIFF\x00\x00\x00\x00WAVE")[0] == "wav"
          and dm.detect_format(b"ID3x")[0] == "mp3"
          and dm.detect_format(b"\x02#!SILK_V3x")[0] == "silk")
    try:
        dm.save_media({"url": base + "/img.jpg", "kind": "image",
                       "save_dir": str(Path(__file__))})
        check("save_dir 是文件时报错", False)
    except ValueError:
        check("save_dir 是文件时报错", True)
    try:
        dm.save_media({"url": "ftp://x/y", "kind": "image"})
        check("非 http url 报错", False)
    except ValueError:
        check("非 http url 报错", True)

    # ---------- 匿名登录错误 ----------
    fake_init(tmp, cookie="")
    for name, fn in [
            ("conversations", lambda: dm.handle_get(
                "/api/app/messages/conversations", {})),
            ("history", lambda: dm.handle_get(
                "/api/app/messages/history", {"conversation_id": ["c1"]})),
            ("export", lambda: dm.handle_post(
                "/api/app/messages/export", {"conversation_id": "c1"})),
            ("listen 开启", lambda: dm.handle_post(
                "/api/app/messages/listen", {"enabled": True}))]:
        try:
            fn()
            check(f"匿名 {name} 明确登录错误", False, "未抛错")
        except ValueError as e:
            check(f"匿名 {name} 明确登录错误", "登录" in str(e), str(e)[:50])
    st = dm.handle_get("/api/app/messages/listen-status", {})
    check("listen-status 形状", st["success"] and st["enabled"] is False
          and st["connected"] is False and "recent" in st
          and "last_error" in st and "token" not in json.dumps(st))

    # ---------- 导出 job ----------
    fake_init(tmp, cookie="sessionid=abc")
    page1 = [parse_one(msg_bytes(41, 27, {"resource_url": {
                 "url_list": [base + "/img.jpg"]}}, index=3)),
             parse_one(msg_bytes(42, 7, {"text": "纯文本"}, index=2)),
             parse_one(msg_bytes(43, 17, {"resource_url": {
                 "url_list": [base + "/voice.mp3"]}}, index=1))]
    page2 = [parse_one(msg_bytes(44, 30, {"resource_url": {
                 "url_list": [base + "/vid.mp4"]}}, index=0))]
    pages = [(page1, 99, True), (page2, 0, False)]
    orig_history_page = dm._history_page
    dm._history_page = lambda *a, **k: pages.pop(0)
    try:
        export_dir = tmp / "export"
        r = dm.handle_post("/api/app/messages/export", {
            "conversation_id": "c1", "conversation_short_id": 777,
            "conversation_type": 1, "conversation_name": "对方昵称",
            "save_dir": str(export_dir)})
        check("导出启动返回 job_id", r["success"] and bool(r["job_id"]))
        job = None
        for _ in range(100):
            job = dm.handle_get("/api/app/messages/export-status",
                                {"job_id": [r["job_id"]]})
            if job["status"] in ("done", "error"):
                break
            time.sleep(0.1)
        check("导出 job 形状与统计", job["status"] == "done"
              and job["total"] == 3 and job["done"] == 3
              and job["saved"] == 3 and job["failed"] == 0
              and job["dir"] == str(export_dir)
              and "扫描 4 条" in job["message"], str(job))
        check("导出文件落盘", len(list(export_dir.iterdir())) == 3)
        # 再导一次：全部去重跳过
        pages = [(page1, 99, True), (page2, 0, False)]
        r = dm.handle_post("/api/app/messages/export", {
            "conversation_id": "c1", "conversation_name": "对方昵称",
            "save_dir": str(export_dir)})
        for _ in range(100):
            job = dm.handle_get("/api/app/messages/export-status",
                                {"job_id": [r["job_id"]]})
            if job["status"] in ("done", "error"):
                break
            time.sleep(0.1)
        check("重复导出全部跳过", job["skipped"] == 3 and job["saved"] == 0,
              str(job))
    finally:
        dm._history_page = orig_history_page
    try:
        dm.handle_get("/api/app/messages/export-status",
                      {"job_id": ["不存在"]})
        check("export-status 未知 job 报错", False)
    except ValueError:
        check("export-status 未知 job 报错", True)

    # ---------- WebSocket 帧 / PushFrame ----------
    payload = b"hello"
    frame = bytes([0x82, len(payload)]) + payload  # 服务器帧无掩码
    fin, opcode, data, consumed = dm._ws_parse_frame(frame + b"extra")
    check("WS 服务器帧解析", fin and opcode == 2 and data == payload
          and consumed == len(frame))
    check("WS 数据不足返回 None", dm._ws_parse_frame(b"\x82\x05he") is None)
    client = dm._ws_encode_frame(b"ping-data", opcode=9)
    fin, opcode, data, _ = dm._ws_parse_frame(client)
    check("WS 客户端掩码帧往返", opcode == 9 and data == b"ping-data"
          and client[1] & 0x80)
    inner_msg = msg_bytes(61, 27, {"resource_url": {
        "url_list": ["https://x/p.jpg"]}})
    push = fv(2, 12345) + fb(7, "pb") + fb(8, fb(6, fb(500, fb(5, inner_msg))))
    m, log_id = dm.parse_push_frame(push, "2002", "SEC_ME")
    check("PushFrame 新消息解析", m is not None and m["kind"] == "image"
          and m["media"]["url"] == "https://x/p.jpg" and log_id == 12345)
    expect = hashlib.md5(("9" + "e1bd35ec9db7b8d846de66ed140b1ad9"
                          + "dev1" + "f8a69f1719916z").encode()).hexdigest()
    check("frontier access_key 公式", dm.frontier_access_key("dev1") == expect)
    st = dm.handle_post("/api/app/messages/listen",
                        {"enabled": False, "auto_save": True})
    check("listen 关闭返回状态形状", st["success"] and st["enabled"] is False
          and st["auto_save"] is True)

    server.shutdown()

    # ---------- 隔离副本集成：路由接线 + 匿名 need_login ----------
    app = tmp / "app"
    shutil.copytree(SRC, app, ignore=shutil.ignore_patterns(
        "node_modules", "__pycache__", "downloads", "data", "dist-exe",
        ".git", "dist"))
    (app / "downloads").mkdir(exist_ok=True)
    proc = subprocess.Popen([sys.executable, "server.py", "18932"], cwd=app,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    base2 = "http://127.0.0.1:18932"

    def req(method, path, body=None):
        r = urllib.request.Request(
            base2 + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except Exception:
                return e.code, {}
    try:
        d = {}
        for _ in range(50):
            try:
                s, d = req("GET", "/api/health")
                break
            except Exception:
                time.sleep(0.3)
        check("集成 健康检查 version 与 server 一致", bool(d.get("version")) and d.get("version") in open("server.py",encoding="utf-8").read(),
              str(d)[:80])
        s, d = req("GET", "/api/app/messages/conversations")
        check("集成 匿名会话 need_login", not d.get("success")
              and d.get("need_login") is True and "登录" in d.get("error", ""),
              str(d)[:100])
        s, d = req("GET", "/api/app/messages/history?conversation_id=c1"
                   "&conversation_short_id=1&conversation_type=1")
        check("集成 匿名历史 need_login", not d.get("success")
              and d.get("need_login") is True, str(d)[:100])
        s, d = req("GET", "/api/app/messages/listen-status")
        check("集成 listen-status 形状", d.get("success")
              and d.get("connected") is False and "recent" in d)
        s, d = req("POST", "/api/app/messages/export",
                   {"conversation_id": "c1"})
        check("集成 匿名导出 need_login", not d.get("success")
              and d.get("need_login") is True, str(d)[:100])
        s, d = req("GET", "/api/app/messages/export-status?job_id=x")
        check("集成 export-status 未知 job 明确错误",
              not d.get("success") and bool(d.get("error")))
    finally:
        proc.terminate()

    failed = [r for r in results if not r[1]]
    print(f"\n共 {len(results)} 项，通过 {len(results) - len(failed)}，"
          f"失败 {len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
