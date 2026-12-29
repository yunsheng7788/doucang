#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
抖藏 DouCang v1.3.0 私信媒体提取（后端）。

协议连接方式（imapi.douyin.com 的 protobuf envelope、frontier-im 的
WebSocket 推送帧、消息类型字段）参考了开源项目 cv-cat/DouYin_Spider
公开的协议结构思路；该仓库无许可证，本模块代码全部自写（最小
protobuf 编解码、消息分类、媒体保存、导出与监听均为本项目实现），
未复制其源码。

设计与 features_v120 一致：server.py 调用 init(globals()) 注入已有
能力（配置/Cookie/下载目录/api_get 等）；handle_get/handle_post 返回
dict 表示已处理、None 表示不是本模块路径；抛 ValueError 由
server.Handler.fail 包装 {success:false,message,error,need_login}。

安全：sessionid 只用于拼 WebSocket 连接参数与请求 Cookie 头，
绝不写日志、不回传前端。
"""
import base64
import hashlib
import json
import os
import random
import re
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

srv = None  # server.py 注入的命名空间（SimpleNamespace）

_FALLBACK_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/139.0.0.0 Safari/537.36")
_IM_BASE = "https://imapi.douyin.com"
_CMD_CONVERSATIONS = 2043
_CMD_HISTORY = 301
_CMD_SEND = 100          # 发送消息（v1.4.12 回复框）
_MSG_TYPE_TEXT = 7       # 文本（含 [微笑] 等抖音表情码，与网页版一致）
_SEND_TEXT_MAX = 1000    # 抖音文本消息长度上限
_SEND_MIN_INTERVAL = 0.8  # 发送最小间隔（秒），防连点/风控
_EXPORT_MAX_MESSAGES = 2000
_EXPORT_MAX_PAGES = 40
_EXPORT_PAGE_SIZE = 50
_MAX_MEDIA_BYTES = 500 * 1024 * 1024


def init(ns):
    """server.py 调用：注入已有函数/常量。"""
    global srv
    import types
    srv = types.SimpleNamespace(**{k: v for k, v in ns.items()
                                   if not k.startswith("__")})
    return True


# ---------------------------------------------------------------- 通用小工具
def _cfg():
    try:
        return srv.get_config() or {}
    except Exception:
        return {}


def _cookie():
    try:
        return srv.current_cookie(_cfg()) or ""
    except Exception:
        return _cfg().get("cookie") or ""


def _parse_cookie(cookie):
    fn = getattr(srv, "parse_cookie", None) if srv else None
    if fn:
        try:
            return fn(cookie) or {}
        except Exception:
            pass
    out = {}
    for part in (cookie or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _require_login(what="私信"):
    cookie = _cookie()
    if not cookie or "sessionid" not in _parse_cookie(cookie):
        raise ValueError(f"{what}需要登录：请先在设置里扫码登录抖音账号，"
                         "拿到带 sessionid 的登录 Cookie 后再试")
    return cookie


def _ua():
    return (getattr(srv, "UA", "") if srv else "") or _FALLBACK_UA


def _download_dir():
    cfg = _cfg()
    raw = cfg.get("download_dir") or (
        str(srv.DL_DIR) if srv and getattr(srv, "DL_DIR", None)
        else str(Path.cwd() / "downloads"))
    return Path(raw).expanduser()


def _safe_name(s, limit=60):
    fn = getattr(srv, "safe_name", None) if srv else None
    if fn:
        try:
            return fn(str(s or ""), limit)
        except Exception:
            pass
    s = re.sub(r'[\\/:*?"<>|\r\n]+', "_", str(s or "")).strip(" .")
    return s[:limit] or "未命名"


def _first_url(obj):
    if isinstance(obj, dict):
        urls = obj.get("url_list") or obj.get("origin_url_list") or []
        if urls:
            return str(urls[0])
        if obj.get("url"):
            return str(obj["url"])
    if isinstance(obj, str) and obj.startswith(("http://", "https://")):
        return obj
    return ""


# ---------------------------------------------------------------- protobuf 编解码（自写最小实现）
def pb_varint(n):
    n = int(n)
    if n < 0:
        n &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def pb_tag(field_no, wire_type):
    return pb_varint((int(field_no) << 3) | wire_type)


def pb_field_varint(field_no, value):
    return pb_tag(field_no, 0) + pb_varint(value)


def pb_field_bytes(field_no, data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    data = bytes(data)
    return pb_tag(field_no, 2) + pb_varint(len(data)) + data


def pb_field_str(field_no, s):
    return pb_field_bytes(field_no, str(s))


def _read_varint(data, pos):
    result, shift = 0, 0
    while pos < len(data):
        b = data[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
        if shift > 70:
            break
    raise ValueError("protobuf varint 截断或过长")


def pb_parse(data):
    """解析 protobuf 字节为 {field_no: [value, ...]}。

    varint -> int，length-delimited -> bytes，32/64 位 -> bytes。
    遇到截断/未知 wire type 时停在已解析部分（防御式，不整包失败）。
    """
    fields = {}
    if not data:
        return fields
    data = bytes(data)
    pos, n = 0, len(data)
    while pos < n:
        try:
            tag, pos = _read_varint(data, pos)
        except ValueError:
            break
        field_no, wire = tag >> 3, tag & 7
        if field_no <= 0:
            break
        try:
            if wire == 0:
                value, pos = _read_varint(data, pos)
            elif wire == 2:
                length, pos = _read_varint(data, pos)
                if length < 0 or pos + length > n:
                    break
                value = data[pos:pos + length]
                pos += length
            elif wire == 5:
                if pos + 4 > n:
                    break
                value = data[pos:pos + 4]
                pos += 4
            elif wire == 1:
                if pos + 8 > n:
                    break
                value = data[pos:pos + 8]
                pos += 8
            else:
                break
        except ValueError:
            break
        fields.setdefault(field_no, []).append(value)
    return fields


def pb_one(fields, field_no, default=None):
    values = (fields or {}).get(field_no)
    return values[0] if values else default


def pb_all(fields, field_no):
    return (fields or {}).get(field_no) or []


def pb_str(fields, field_no, default=""):
    v = pb_one(fields, field_no)
    if isinstance(v, bytes):
        return v.decode("utf-8", "ignore")
    if isinstance(v, int):
        return str(v)
    return default


def pb_int(fields, field_no, default=0):
    v = pb_one(fields, field_no)
    if isinstance(v, int):
        return v
    if isinstance(v, bytes):
        s = v.decode("utf-8", "ignore").strip()
        return int(s) if s.lstrip("-").isdigit() else default
    return default


def pb_msg(fields, field_no):
    v = pb_one(fields, field_no)
    return pb_parse(v) if isinstance(v, bytes) else {}


def pb_msgs(fields, field_no):
    return [pb_parse(v) for v in pb_all(fields, field_no)
            if isinstance(v, bytes)]


# ---------------------------------------------------------------- IM envelope / 请求
def _envelope_headers():
    ua = _ua()
    m = re.search(r"Chrome/([\d.]+)", ua)
    return [
        ("session_aid", "6383"),
        ("session_did", "0"),
        ("app_name", "douyin_pc"),
        ("priority_region", "cn"),
        ("user_agent", ua),
        ("cookie_enabled", "true"),
        ("browser_language", "zh-CN"),
        ("browser_platform", "Win32"),
        ("browser_name", "Mozilla"),
        ("browser_version", m.group(1) if m else "139.0.0.0"),
        ("screen_width", "1536"),
        ("screen_height", "864"),
        ("referer", "https://www.douyin.com/"),
        ("timezone_name", "Asia/Shanghai"),
        ("deviceId", "0"),
        ("is-retry", "0"),
    ]


def build_envelope(command, body, inbox_type):
    """组装 imapi 请求 envelope（字段号为协议事实，代码自写）。"""
    seq = int(time.time() * 1000) % 100000000 + random.randint(0, 9999)
    inner = pb_field_bytes(command, body)
    out = b""
    out += pb_field_varint(1, command)
    out += pb_field_varint(2, seq)
    out += pb_field_str(3, "0.1.8")
    out += pb_field_varint(5, 3)
    out += pb_field_varint(6, inbox_type)
    out += pb_field_str(7, "0d50935:feat/pc-im-group")
    out += pb_field_bytes(8, inner)
    out += pb_field_str(9, "0")
    out += pb_field_str(11, "douyin_pc")
    out += pb_field_str(14, "360000")
    for key, value in _envelope_headers():
        entry = pb_field_str(1, key) + pb_field_str(2, value)
        out += pb_field_bytes(15, entry)
    out += pb_field_varint(18, 1)
    out += pb_field_str(21, "douyin_web")
    out += pb_field_str(22, "web_sdk")
    return out


def _im_post_full(path, command, body, inbox_type, cookie):
    """同 _im_post，但返回 (error_code, error_msg, data)。

    只读接口沿用 _im_post 的宽容判定；发送是写操作，必须拿到
    error_code 本身严格判定成败，不能「有 data 就算成功」。
    """
    payload = build_envelope(command, body, inbox_type)
    headers = {
        "User-Agent": _ua(),
        "Content-Type": "application/x-protobuf",
        "Accept": "application/x-protobuf",
        "Referer": "https://www.douyin.com/",
        "Origin": "https://www.douyin.com",
        "Cookie": cookie,
    }
    req = urllib.request.Request(_IM_BASE + path, data=payload,
                                 headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read()[:200].decode("utf-8", "ignore")
        except Exception:
            pass
        raise ValueError(f"私信接口 HTTP {e.code}，可能登录已失效，"
                         f"请重新扫码登录后再试{('：' + detail) if detail else ''}")
    except Exception as e:
        raise ValueError(f"私信接口连接失败：{e}（检查网络后重试）")
    if not raw:
        raise ValueError("私信接口返回空响应，可能登录已失效或被风控，"
                         "请重新扫码登录后再试")
    return _unwrap_envelope_full(raw, command)


def _im_post(path, command, body, inbox_type, cookie):
    return _im_post_full(path, command, body, inbox_type, cookie)[2]


def _unwrap_envelope_full(raw, command):
    """响应 envelope：3=error_code,4=error_msg,6=body{command: 数据}。

    返回 (code, msg, data)；code 非 0 且无 data 时抛错（只读口径），
    code 非 0 但有 data 时原样交回调用方判定（发送走严格口径）。
    """
    env = pb_parse(raw)
    code = pb_int(env, 3, 0)
    msg = pb_str(env, 4)
    body = pb_msg(env, 6)
    data = pb_msg(body, command)
    if code not in (0, None) and not data:
        hint = "，请重新扫码登录后再试" if any(
            k in msg.lower() for k in ("auth", "login", "session", "token")) else ""
        raise ValueError(f"私信接口返回错误 {code}：{msg or '未知错误'}{hint}")
    if not data and not body:
        raise ValueError("私信接口响应里没有数据，可能登录已失效，"
                         "请重新扫码登录后再试")
    return code or 0, msg, data


def _unwrap_envelope(raw, command):
    return _unwrap_envelope_full(raw, command)[2]


# ---------------------------------------------------------------- 自己账号信息（uid/sec_uid，缓存）
_self_cache = {}
_self_lock = threading.Lock()


def _self_info(cookie):
    """返回 (self_uid, self_sec_uid)，拿不到时返回 ("", 配置里的 sec_uid)。"""
    cfg = _cfg()
    sec = ""
    try:
        sec = srv.current_sec_uid(cfg) or ""
    except Exception:
        sec = cfg.get("sec_uid") or ""
    if not cookie:
        return "", sec
    key = hashlib.md5(cookie.encode()).hexdigest()
    with _self_lock:
        hit = _self_cache.get(key)
        if hit and time.time() - hit[2] < 600:
            return hit[0], hit[1] or sec
    uid = ""
    api_get = getattr(srv, "api_get", None) if srv else None
    if api_get:
        try:
            data = api_get("/aweme/v1/web/user/profile/self/", {}, cookie)
            user = (data or {}).get("user") or {}
            uid = str(user.get("uid") or "")
            sec = user.get("sec_uid") or sec
        except Exception:
            pass  # 非致命：is_self/对方判定退化为 sec_uid 比较
    with _self_lock:
        _self_cache[key] = (uid, sec, time.time())
    return uid, sec


# ---------------------------------------------------------------- 消息 content 防御式解析
def _walk(obj):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


def _urls_from(obj):
    """从 url_list/origin_url_list/单个 url 字符串里收集 URL（保序去重）。"""
    out = []

    def add(u):
        if isinstance(u, str) and u.startswith(("http://", "https://")) \
                and u not in out:
            out.append(u)

    if isinstance(obj, str):
        add(obj)
    elif isinstance(obj, list):
        for u in obj:
            add(u)
    elif isinstance(obj, dict):
        for key in ("origin_url_list", "url_list", "urls"):
            for u in obj.get(key) or []:
                add(u)
        add(obj.get("url"))
    return out


def _find_urls(content, preferred_keys):
    """按 key 优先级在 content 任意层级找 URL 列表。"""
    if not isinstance(content, dict):
        return []
    for key in preferred_keys:
        for node in _walk(content):
            if key in node:
                urls = _urls_from(node.get(key))
                if urls:
                    return urls
    return []


def _find_cover(content):
    if not isinstance(content, dict):
        return ""
    for key in ("cover", "cover_url", "poster", "thumb", "thumbnail",
                "cover_image", "image_cover"):
        for node in _walk(content):
            if key in node:
                url = _first_url(node.get(key)) or (
                    node.get(key) if isinstance(node.get(key), str)
                    and node[key].startswith("http") else "")
                if url:
                    return url
    return ""


def _find_number(content, keys):
    if not isinstance(content, dict):
        return 0
    for key in keys:
        for node in _walk(content):
            v = node.get(key)
            if isinstance(v, (int, float)) and v:
                return int(v)
            if isinstance(v, str) and v.strip().isdigit() and int(v):
                return int(v)
    return 0


def _find_str(content, keys):
    if not isinstance(content, dict):
        return ""
    for key in keys:
        for node in _walk(content):
            v = node.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
            if isinstance(v, (int, float)) and v:
                return str(int(v))
    return ""


def _duration_ms(content):
    ms = _find_number(content, ("duration_ms", "audio_duration_ms",
                                "voice_duration_ms"))
    if ms:
        return ms
    v = _find_number(content, ("duration", "audio_duration",
                               "voice_duration", "length"))
    if not v:
        return 0
    # 无单位字段：>=1000 按毫秒，<1000 按秒（语音条时长通常如此下发）
    return v if v >= 1000 else v * 1000


def _aweme_id_from(content):
    aid = _find_str(content, ("itemId", "item_id", "aweme_id", "awemeId",
                              "object_id", "objectId"))
    if aid and aid.isdigit():
        return aid
    blob = json.dumps(content, ensure_ascii=False) if content else ""
    m = re.search(r"(?:video|note)/(\d{10,})", blob)
    return m.group(1) if m else ""


_KIND_BY_TYPE = {
    7: "text", 5: "emoji", 27: "image", 30: "video", 17: "voice",
    109: "voice", 8: "share", 77: "share", 26: "share", 25: "share",
    6: "file",
}
_KIND_LABEL = {"image": "[图片]", "video": "[视频]", "voice": "[语音]",
               "emoji": "[表情]", "share": "[分享]", "file": "[文件]",
               "other": "[消息]"}


def _parse_content(raw):
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {"text": str(data)}
        except Exception:
            return {"text": raw}
    return {}


# 抖音表情码 -> Unicode（v1.3.4）：文本消息里的 [黑脸] 等表情码
# 渲染成对应表情；表情消息优先用 content 里的图片 URL，没有图片时
# 用这里的 Unicode 兜底，不再显示 [黑脸] 原始文字。
DOUYIN_EMOJI = {
    "微笑": "😊", "撇嘴": "😒", "色": "😍", "发呆": "😳", "得意": "😏",
    "流泪": "😢", "害羞": "☺️", "闭嘴": "🤐", "睡": "😴", "大哭": "😭",
    "尴尬": "😅", "发怒": "😡", "调皮": "😜", "呲牙": "😁", "惊讶": "😲",
    "难过": "😞", "酷": "😎", "冷汗": "😓", "抓狂": "😫", "吐": "🤮",
    "偷笑": "🤭", "愉快": "🙂", "白眼": "🙄", "傲慢": "😤", "困": "🥱",
    "惊恐": "😱", "流汗": "😅", "憨笑": "😄", "悠闲": "😌", "奋斗": "💪",
    "咒骂": "🤬", "疑问": "🤔", "嘘": "🤫", "晕": "😵‍💫", "衰": "😩",
    "骷髅": "💀", "敲打": "🔨", "再见": "👋", "擦汗": "😓", "抠鼻": "👃",
    "鼓掌": "👏", "糗大了": "😬", "坏笑": "😏", "左哼哼": "😤",
    "右哼哼": "😤", "哈欠": "🥱", "鄙视": "😒", "委屈": "🥺",
    "快哭了": "😢", "阴险": "😈", "亲亲": "😘", "吓": "😨", "可怜": "🥺",
    "菜刀": "🔪", "西瓜": "🍉", "啤酒": "🍺", "篮球": "🏀", "乒乓": "🏓",
    "咖啡": "☕", "饭": "🍚", "猪头": "🐷", "玫瑰": "🌹", "凋谢": "🥀",
    "嘴唇": "👄", "爱心": "❤️", "心碎": "💔", "蛋糕": "🎂", "闪电": "⚡",
    "炸弹": "💣", "刀": "🔪", "足球": "⚽", "瓢虫": "🐞", "便便": "💩",
    "月亮": "🌙", "太阳": "☀️", "礼物": "🎁", "拥抱": "🤗", "强": "👍",
    "弱": "👎", "握手": "🤝", "胜利": "✌️", "抱拳": "🙏", "勾引": "👆",
    "拳头": "👊", "差劲": "👎", "爱你": "🤟", "NO": "🙅", "OK": "👌",
    "爱情": "💑", "飞吻": "😘", "跳跳": "💃", "发抖": "🥶", "怄火": "😤",
    "转圈": "🌀", "磕头": "🙇", "回头": "↩️", "跳绳": "🤸", "挥手": "👋",
    "激动": "🤩", "街舞": "💃", "献吻": "😘", "黑脸": "🌚", "捂脸": "🤦",
    "奸笑": "😏", "机智": "🤓", "皱眉": "😟", "耶": "✌️", "吃瓜": "🍉",
    "哈士奇": "🐶", "柠檬": "🍋", "狗头": "🐶", "狗": "🐶", "猫": "🐱",
    "裂开": "🫠", "融化": "🫠", "翻白眼": "🙄", "无语": "😑", "汗": "💦",
    "泪奔": "😭", "笑哭": "😂", "大笑": "😆", "开心": "😄", "生气": "😠",
    "思考": "🤔", "点赞": "👍", "比心": "🫰", "打call": "📣", "666": "6️⃣",
    "玫瑰花": "🌹", "红包": "🧧", "烟花": "🎆", "福": "🧧", "喜": "🎊",
    # v1.4.2 补全：尬笑/捂笑等私信高频表情（与前端 emoji-text 同步）
    "尬笑": "😅", "捂笑": "🤭", "捂嘴笑": "🤭", "嘿嘿": "😁",
    "哈哈": "😄", "嘻嘻": "😁", "呵呵": "🙂", "傻笑": "🤪",
    "苦笑": "😅", "冷笑": "😏", "嘲笑": "😏", "狂笑": "🤣",
    "爆笑": "🤣", "捧腹大笑": "🤣", "哭笑不得": "😂", "笑出眼泪": "😂",
    "乐开花": "😆", "眯眼笑": "😊", "咧嘴笑": "😁", "偷着乐": "🤭",
    "暗喜": "🤭", "窃喜": "🤭", "泪目": "🥹", "感动": "🥹",
    "震惊": "😲", "惊呆": "😲", "呆滞": "😳", "石化": "🗿",
    "懵": "😵‍💫", "懵圈": "😵‍💫", "问号": "❓", "脸红": "😳",
    "羞涩": "☺️", "心动": "💗", "喜欢": "🥰", "崇拜": "🤩",
    "星星眼": "🤩", "流口水": "🤤", "满足": "😌", "幸福": "🥰",
    "甜蜜": "🥰", "撒娇": "🥺", "卖萌": "🥺", "可爱": "🥰",
    "乖": "😊", "委屈巴巴": "🥺", "可怜巴巴": "🥺", "求求了": "🙏",
    "拜托": "🙏", "谢谢": "🙏", "感谢": "🙏", "感恩": "🙏",
    "送花": "💐", "鲜花": "💐", "掌声": "👏", "喝彩": "👏",
    "加油": "💪", "努力": "💪", "冲鸭": "🦆", "摸鱼": "🐟",
    "躺平": "🛌", "佛系": "🧘", "咸鱼": "🐟", "干饭": "🍚",
    "干饭人": "🍚", "奶茶": "🧋", "熬夜": "🦉", "早睡": "😴",
    "好梦": "🌙", "打哈欠": "🥱", "犯困": "🥱", "瞌睡": "😴",
    "精神": "🤩", "元气": "✨", "闪亮": "✨", "发光": "✨",
    "酷毙了": "😎", "帅": "😎", "美": "😍", "漂亮": "😍",
    "仙女": "🧚", "王子": "🤴", "公主": "👸", "女王": "👸",
    "大佬": "😎", "学霸": "🤓", "学渣": "😵", "考试": "📝",
    "工作": "💼", "加班": "💼", "下班": "🎉", "放假": "🎉",
    "周末": "🎉", "旅行": "✈️", "拍照": "📷", "自拍": "🤳",
    "唱歌": "🎤", "跳舞": "💃", "听歌": "🎧", "游戏": "🎮",
    "打游戏": "🎮", "看电影": "🎬", "追剧": "📺", "读书": "📚",
    "学习": "📚", "运动": "🏃", "跑步": "🏃", "健身": "🏋️",
    "游泳": "🏊", "骑车": "🚴", "爬山": "🧗", "露营": "🏕️",
    "钓鱼": "🎣", "做饭": "🍳", "美食": "🍜", "火锅": "🍲",
    "烧烤": "🍖", "甜品": "🍰", "冰淇淋": "🍦", "巧克力": "🍫",
    "糖果": "🍬", "水果": "🍎", "苹果": "🍎", "香蕉": "🍌",
    "草莓": "🍓", "葡萄": "🍇", "桃子": "🍑", "樱桃": "🍒",
    "柠檬精": "🍋", "酸了": "🍋", "吃醋": "😒", "嫉妒": "😒",
    "羡慕": "🥺", "眼红": "😳", "上头": "🤯", "下头": "😑",
    "破防": "😭", "扎心": "💔", "心碎了": "💔", "难受": "😣",
    "痛苦": "😖", "煎熬": "😫", "崩溃": "😱", "绝望": "😩",
    "无奈": "🤷", "叹气": "😮‍💨", "长叹": "😮‍💨", "松口气": "😮‍💨",
    "放心": "😌", "安心": "😌", "淡定": "😌", "冷静": "🧊",
    "镇定": "😌", "慌了": "😰", "紧张": "😬", "害怕": "😨",
    "瑟瑟发抖": "🥶", "发冷": "🥶", "热死了": "🥵", "出汗": "💦",
    "汗颜": "😓", "无地自容": "🫣", "捂眼睛": "🫣", "不敢看": "🫣",
    "偷看": "👀", "围观": "👀", "吃瓜群众": "🍉", "看戏": "🍿",
    "爆米花": "🍿", "瓜子": "🌻", "板凳": "🪑", "前排": "🪑",
    "沙发": "🛋️", "打卡": "✅", "签到": "✅", "完成": "✅",
    "搞定": "👌", "没问题": "👌", "可以": "👌", "不行": "🙅",
    "拒绝": "🙅", "不要": "🙅", "停停停": "✋", "等等": "✋",
    "稍等": "⏳", "马上": "⚡", "立刻": "⚡", "出发": "🚀",
    "冲": "🚀", "起飞": "🚀", "火箭": "🚀", "飞船": "🛸",
    "外星人": "👽", "机器人": "🤖", "幽灵": "👻", "南瓜": "🎃",
    "圣诞": "🎄", "新年": "🎆", "春节": "🧧", "中秋": "🥮",
    "月饼": "🥮", "粽子": "🍙", "汤圆": "🍡", "饺子": "🥟",
    "面条": "🍜", "包子": "🥟", "馒头": "🍞", "面包": "🍞",
}


def render_emoji_text(text):
    """把文本里的 [表情名] 替换为 Unicode；未知表情码原样保留。"""
    if not text or "[" not in str(text):
        return text or ""
    return re.sub(r"\[([^\[\]]{1,8})\]",
                  lambda m: DOUYIN_EMOJI.get(m.group(1), m.group(0)),
                  str(text))


def parse_message(fields, self_uid="", self_sec_uid=""):
    """protobuf 消息字段 dict -> 契约 msg dict。"""
    conv_id = pb_str(fields, 1)
    server_id = pb_str(fields, 3)
    index = pb_int(fields, 4, 0)
    msg_type = pb_int(fields, 6, 0)
    sender_uid = pb_str(fields, 7)
    sender_sec = pb_str(fields, 14)
    ts = pb_int(fields, 10, 0)
    if 0 < ts < 10_000_000_000:  # 秒级时间戳防御
        ts *= 1000
    content = _parse_content(pb_str(fields, 8))
    kind = _KIND_BY_TYPE.get(msg_type, "other")
    text = ""
    media = None
    aweme_id = ""
    aweme_url = ""

    if kind == "text":
        text = _find_str(content, ("text", "content", "msg")) or \
            (content.get("text") if isinstance(content.get("text"), str) else "")
    elif kind == "emoji":
        # 表情图片优先：emoji/sticker 对象里的 url_list、animate/static
        urls = _find_urls(content, ("animate_url", "emoji_url",
                                    "sticker_url", "gif_url", "url",
                                    "sticker", "emoji", "static_url",
                                    "image_url", "resource_url",
                                    "url_list"))
        if urls:
            media = _media(urls, cover=urls[0], content=content)
        text = _find_str(content, ("text", "name", "desc", "emoji_name"))
        if not urls:
            # 无图片地址：[黑脸] 等表情码映射 Unicode 渲染，不显示原文
            name = text.strip("[]")
            text = DOUYIN_EMOJI.get(name) or render_emoji_text(text) \
                or "😊"
    elif kind == "image":
        # 原图优先：resource_url.origin_url_list > url_list
        urls = _find_urls(content, ("resource_url", "image", "pic",
                                    "origin_url_list", "url_list"))
        if urls:
            media = _media(urls, cover=_find_cover(content) or urls[-1],
                           content=content)
        text = _find_str(content, ("text", "desc", "caption"))
    elif kind == "video":
        urls = _find_urls(content, ("resource_url", "video_url",
                                    "play_addr", "play_url", "video",
                                    "url_list"))
        cover = _find_cover(content)
        if urls:
            media = _media(urls, cover=cover, content=content)
        text = _find_str(content, ("text", "desc", "title", "caption"))
    elif kind == "voice":
        urls = _find_urls(content, ("resource_url", "audio_url", "url",
                                    "url_list"))
        if urls:
            media = _media(urls, content=content)
            media["duration_ms"] = _duration_ms(content)
        if msg_type == 109:
            text = "[加密语音]"
    elif kind == "file":
        urls = _find_urls(content, ("resource_url", "file_url", "url",
                                    "url_list"))
        if urls:
            media = _media(urls, content=content)
            media["file_name"] = _find_str(
                content, ("file_name", "filename", "name", "title"))
            media["size"] = _find_number(
                content, ("file_size", "size", "fileSize"))
        text = _find_str(content, ("text", "desc"))
    elif kind == "share":
        aweme_id = _aweme_id_from(content)
        if aweme_id:
            seg = "note" if msg_type == 77 else "video"
            aweme_url = f"https://www.douyin.com/{seg}/{aweme_id}"
        cover = _find_cover(content)
        if cover:
            media = _media([], cover=cover, content=content)
            media["url"] = ""
        text = _find_str(content, ("title", "desc", "text", "name",
                                   "share_title"))
        if msg_type == 26 and not text:
            text = _find_str(content, ("url", "link_url", "share_url"))
    else:  # other / 卡片：尽量提取文本与封面，不假装懂
        text = _find_str(content, ("title", "text", "desc", "content",
                                   "name"))
        cover = _find_cover(content)
        urls = _find_urls(content, ("resource_url", "url_list"))
        if urls or cover:
            media = _media(urls, cover=cover, content=content)
        aweme_id = _aweme_id_from(content)
        if aweme_id:
            aweme_url = f"https://www.douyin.com/video/{aweme_id}"

    is_self = bool((self_uid and sender_uid and sender_uid == str(self_uid))
                   or (self_sec_uid and sender_sec
                       and sender_sec == self_sec_uid))
    # 文本里的 [黑脸] 等抖音表情码渲染为 Unicode（会话列表预览同理，
    # message_summary 走 text 字段自动受益）
    text = render_emoji_text(text)
    return {
        "id": server_id or (f"{conv_id}_{index}" if conv_id or index else ""),
        "server_message_id": server_id,
        "index": index,
        "message_type": msg_type,
        "kind": kind,
        "text": text or "",
        "sender_uid": sender_uid,
        "sender_sec_uid": sender_sec,
        "is_self": is_self,
        "create_time": ts,
        "media": media,
        "aweme_id": aweme_id,
        "aweme_url": aweme_url,
        "conversation_id": conv_id,
    }


def _media(urls, cover="", content=None):
    content = content or {}
    return {
        "url": urls[0] if urls else "",
        "urls": list(urls),
        "cover": cover or "",
        "width": _find_number(content, ("width", "w", "image_width",
                                        "video_width")),
        "height": _find_number(content, ("height", "h", "image_height",
                                         "video_height")),
        "duration_ms": _duration_ms(content),
        "file_name": "",
        "size": _find_number(content, ("file_size", "size")),
    }


def message_summary(msg):
    if msg.get("text"):
        return msg["text"]
    return _KIND_LABEL.get(msg.get("kind"), "[消息]")


# ---------------------------------------------------------------- 会话列表
def _union_unread(union):
    """ConvUnreadUnion 防御式解析：map 条目 {1:key, 2:ConvUnread{1:badge,
    2:read_badge}}，未读 = Σ max(0, badge - read_badge)。无条目返回 None。"""
    if not union:
        return None
    total, found = 0, False
    for entry in pb_msgs(union, 1):
        conv_unread = pb_msg(entry, 2)
        if not conv_unread:
            continue
        found = True
        total += max(0, pb_int(conv_unread, 1, 0)
                     - pb_int(conv_unread, 2, 0))
    return total if found else None


def _unread_count(core):
    """会话真实未读数（ConversationInfoV2 协议字段）。

    主来源：core.badge_count(10) - setting(51).read_badge_count(16)
    （badge 为累计角标数、read_badge 为已读角标数，与 ConvUnread
    {badge_count, read_badge_count} 同构）。badge 字段缺失时依次退到
    conv_unread_union(70)/setting.conv_unread_union(31)、
    last_message_indexv2(52) - setting.read_index_v2(14)。
    返回 (unread, badge_count, read_badge_count)，后两者供本机核对语义。
    """
    setting = pb_msg(core, 51)
    read_badge = pb_int(setting, 16, 0)
    badge_raw = pb_one(core, 10)
    if isinstance(badge_raw, int):
        return max(0, badge_raw - read_badge), badge_raw, read_badge
    for union in (pb_msg(core, 70), pb_msg(setting, 31)):
        unread = _union_unread(union)
        if unread is not None:
            return unread, 0, read_badge
    last_index = pb_int(core, 52, 0)
    read_index = pb_int(setting, 14, 0) or pb_int(setting, 5, 0)
    if last_index and read_index:
        return max(0, last_index - read_index), 0, read_badge
    return 0, 0, read_badge


def _chat_type(conv_type_raw, conv_id, participant_count):
    """单聊/群聊语义判定，返回 (chat_type, 判定依据)。

    协议事实（字节 IM ConversationCoreInfo）：conversation_type(3)
    1=单聊、2=群聊；conversation_id 形如 "0:{type}:..."；core.name(5)
    /metadata(50).name 为群名（单聊时多为空或备注名，不能单独作群聊
    证据）。防御顺序：type=2 → 成员数>2（单聊不可能有 3 个不同成员，
    可覆盖 type=1 的异常数据）→ type=1 → type 缺失/未知时看
    conversation_id 第二段 → 成员数=2 → 默认单聊。群聊真实字段
    （成员列表是否完整下发等）待本机登录态验证。
    """
    if conv_type_raw == 2:
        return "group", "conversation_type=2"
    if participant_count > 2:
        return "group", f"participants={participant_count}>2"
    if conv_type_raw == 1:
        return "single", "conversation_type=1"
    parts = str(conv_id or "").split(":")
    if len(parts) >= 2 and parts[1] == "2":
        return "group", "conversation_id type segment=2"
    if len(parts) >= 2 and parts[1] == "1":
        return "single", "conversation_id type segment=1"
    if participant_count == 2:
        return "single", "participants=2"
    return "single", "default"


# metadata ext JSON 里显式为真才算免打扰：键名出现不算数。
# v1.3.4 误判根因：旧判定对 metadata/core 全部字符串做子串匹配，
# 只要 ext JSON 带 "is_mute":0 / "no_disturb":false 这类默认字段
# （几乎每个会话都下发），含 "is_mute" 子串就被判免打扰+灰点，
# 未读也被排除出角标。v1.4.0 只认显式真值（1/true/"1"），
# 裸文本「免打扰」字样（群名/文案里也可能有）不再作证据。
# v1.4.4 回滚过宽识别：Gao 实测 45/45 全判免打扰。*_type/*_status/
# notify_type/push_type 等是枚举字段，默认值就常为 1，绝不能当免打扰；
# 只认布尔语义键名的显式真值（恰好 1/true），拿不准不判。
_MUTE_JSON_TRUE = re.compile(
    r'"(?:is_mute|is_muted|no_disturb|is_no_disturb|do_not_disturb|'
    r'is_shield|is_block|is_mute_msg)"\s*:\s*(?:1|true|"1"|"true")'
    r'(?![0-9])',
    re.IGNORECASE)
# ext JSON 有时整串被转义嵌套（\"is_mute\":1），两种形态都认
_MUTE_JSON_TRUE_ESCAPED = re.compile(
    r'\\"(?:is_mute|is_muted|no_disturb|is_no_disturb|do_not_disturb|'
    r'is_shield|is_block|is_mute_msg)\\"'
    r'\s*:\s*(?:1|true)(?![0-9])',
    re.IGNORECASE)


def _is_muted(core, entry=None):
    """会话免打扰/屏蔽判定（v1.4.0 收紧），返回 (muted, source)。

    setting(51) 字段（字节 IM ConversationSetting 协议事实，参考
    cv-cat/DouYin_Spider 协议结构自写、未抄代码）：read_index=5、
    read_index_v2=14、read_badge_count=16、conv_unread_union=31，
    其前连续布尔位 is_top=2、is_mute=3、is_block=4。布尔位只认
    恰好为 1：大于 1 的值说明该位实际是枚举/计数而非布尔，
    不能当免打扰（防御字段语义漂移时整表误判）。
    metadata(50) ext JSON 兜底只认显式真值，见 _MUTE_JSON_TRUE。
    source 透传供本机核对。"""
    setting = pb_msg(core, 51)
    # v1.4.4：只认恰好 1。v1.4.3 放宽到 1..3 后 Gao 实测 45/45
    # 全判免打扰——该位实际是枚举，>1 不是布尔真值。
    if pb_int(setting, 3, 0) == 1:
        return True, "setting.is_mute(3)"
    if pb_int(setting, 4, 0) == 1:
        return True, "setting.is_block(4)"
    # 只扫 metadata(50) 里的 ext JSON 显式真值；扫整个 core/entry
    # 会把最近消息正文里的 JSON 样文本也误判（v1.4.3 过宽之一）
    seen_nodes = set()
    def walk(node, depth=0):
        if depth > 6 or id(node) in seen_nodes:
            return False
        seen_nodes.add(id(node))
        if isinstance(node, dict):
            return any(walk(v, depth + 1) for v in node.values())
        if isinstance(node, list):
            return any(walk(v, depth + 1) for v in node)
        if isinstance(node, bytes):
            node = node.decode("utf-8", "ignore")
        return isinstance(node, str) and bool(
            _MUTE_JSON_TRUE.search(node)
            or _MUTE_JSON_TRUE_ESCAPED.search(node))
    if walk(pb_msg(core, 50)):
        return True, "metadata.mute"
    return False, ""


def _remark_of(row):
    """好友备注：im/user/info 等用户对象里的备注字段（多命名防御）。
    无备注返回空串，显示层回落昵称。"""
    row = row or {}
    for key in ("remark_name", "remark", "alias_name", "friend_remark",
                "remarkName"):
        v = row.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""

def _group_avatar(core):
    """群头像：扫 core/metadata 里的图片 URL（排除成员块与最近消息，
    它们不在 core 内）。优先含 avatar/icon 的地址。"""
    urls = []

    def scan(node, depth=0):
        if depth > 4 or not isinstance(node, dict):
            return
        for key, value in node.items():
            if key in (6,):  # participants 块，成员头像不算群头像
                continue
            for v in value if isinstance(value, list) else [value]:
                if isinstance(v, bytes):
                    text = v.decode("utf-8", "ignore")
                    if text.startswith(("http://", "https://")):
                        urls.append(text)
                    elif depth < 4:
                        scan(pb_parse(v), depth + 1)
                elif isinstance(v, str) and v.startswith(
                        ("http://", "https://")):
                    urls.append(v)
                elif isinstance(v, dict):
                    scan(v, depth + 1)

    scan(pb_msg(core, 50))
    scan(core)
    for u in urls:
        if any(k in u.lower() for k in ("avatar", "icon", "group")):
            return u
    return urls[0] if urls else ""


# 发送 ticket 缓存：会话 core 字段 4 是该会话的发送 ticket（v1.4.12）。
# 只存后端内存、绝不下发前端/不写日志（防截图与日志泄露）；每次拉
# 会话列表刷新。前端只拿到 has_ticket 布尔。
_ticket_cache = {}
_ticket_lock = threading.Lock()


def _cache_ticket(conv_id, ticket):
    if conv_id and ticket:
        with _ticket_lock:
            _ticket_cache[str(conv_id)] = str(ticket)


def _ticket_for(conv_id):
    with _ticket_lock:
        return _ticket_cache.get(str(conv_id or ""), "")


def parse_conversations(data, self_uid="", self_sec_uid=""):
    """data = envelope body 内 2043 字段的解析 dict。"""
    items = []
    for entry in pb_msgs(data, 1):
        core = pb_msg(entry, 1)
        if not core:
            continue
        conv_id = pb_str(core, 1)
        ticket = pb_str(core, 4)
        _cache_ticket(conv_id, ticket)
        short_id = pb_int(core, 2, 0)
        conv_type_raw = pb_one(core, 3)  # 缺失时为 None，判定不能假装是 1
        conv_type = conv_type_raw if isinstance(conv_type_raw, int) \
            and conv_type_raw else 1
        name = pb_str(core, 5)
        metadata = pb_msg(core, 50)
        if not name:
            name = pb_str(metadata, 5) or pb_str(metadata, 6)
        participants, seen_participants = [], set()
        block = pb_msg(core, 6)
        for p in pb_msgs(block, 1):
            uid, sec = pb_str(p, 1), pb_str(p, 5)
            key = sec or uid
            if key and key in seen_participants:
                continue
            if key:
                seen_participants.add(key)
            participants.append({"uid": uid, "sec_uid": sec})
        member_count = len(participants)
        chat_type, chat_type_source = _chat_type(
            conv_type_raw if isinstance(conv_type_raw, int) else None,
            conv_id, member_count)
        is_group = chat_type == "group"
        group_name = name if is_group else ""
        if is_group:
            display_name = group_name or (
                f"群聊（{member_count}人）" if member_count > 2
                else "未命名群聊")
        else:
            display_name = name
        peer = {}
        for p in participants:
            if self_sec_uid and p["sec_uid"] == self_sec_uid:
                continue
            if self_uid and p["uid"] == str(self_uid):
                continue
            peer = p
            break
        if not peer and participants:
            peer = participants[-1]
        recent = [parse_message(m, self_uid, self_sec_uid)
                  for m in pb_msgs(entry, 2)]
        last = max(recent, key=lambda m: (m["create_time"], m["index"]),
                   default=None)
        unread, badge, read_badge = _unread_count(core)
        muted, mute_source = _is_muted(core, entry)
        items.append({
            "conversation_id": conv_id,
            # short_id 是 int64 大整数（常 >2^53）：必须以字符串过 JSON，
            # 否则前端 JS Number 丢精度，回传历史/导出接口会报
            # 「conversation not found」。后端编码 protobuf 时再转 int。
            "conversation_short_id": str(short_id),
            "conversation_type": conv_type,
            # 单聊/群聊语义字段：前端筛选与群标识只认 chat_type，
            # 不要再靠 conversation_type 数值自行猜。
            "chat_type": chat_type,
            "is_group": is_group,
            "chat_type_source": chat_type_source,
            "group_name": group_name,
            "member_count": member_count,
            "participant_count": member_count,
            "display_name": display_name,
            # nickname 兼容旧前端/导出目录名：群聊=群名（或群聊（N人）），
            # 单聊=对方昵称（后续 _fill_nicknames 补齐）。
            "nickname": display_name,
            # 群聊优先群头像字段；没有则前端用 member_avatars 拼宫格
            "avatar": _group_avatar(core) if is_group else "",
            "participants": participants,
            "member_avatars": [],
            # 好友备注（_fill_nicknames 补齐）：display_name 备注优先，
            # nickname 保持纯昵称；无备注 display_name=昵称（v1.4.0）
            "remark": "",
            "remark_name": "",
            # 免打扰/屏蔽：未读不计角标、列表灰点+免打扰图标（v1.3.4，
            # v1.4.0 收紧判定见 _is_muted；mute_debug 供本机核对字段）
            "is_muted": muted,
            "mute_source": mute_source,
            "mute_debug": {
                f"setting_{i}": pb_int(pb_msg(core, 51), i, 0)
                for i in (1, 2, 3, 4, 6, 7, 8)},
            "peer_sec_uid": peer.get("sec_uid", ""),
            "peer_uid": peer.get("uid", ""),
            # 能否回复（有发送 ticket）；ticket 本身只在后端缓存
            "has_ticket": bool(ticket),
            "last_message": message_summary(last) if last else "",
            "last_time": last["create_time"] if last else 0,
            "unread_count": unread,
            "badge_count": badge,
            "read_badge_count": read_badge,
        })
    items.sort(key=lambda x: x["last_time"], reverse=True)
    return items


def _row_avatar(row):
    return _first_url(row.get("avatar_thumb")) or \
        _first_url(row.get("avatar_medium")) or \
        _first_url(row.get("avatar_larger")) or \
        (row.get("avatar") if isinstance(row.get("avatar"), str) else "")


def _user_info_map(secs, cookie):
    """POST /aweme/v1/web/im/user/info/ 批量补昵称头像（失败返回空）。"""
    secs = [s for s in dict.fromkeys(secs) if s]
    api_request = getattr(srv, "api_request", None) if srv else None
    if not secs or not api_request:
        return {}
    info = {}
    for i in range(0, len(secs), 50):
        chunk = secs[i:i + 50]
        try:
            data = api_request(
                "/aweme/v1/web/im/user/info/", {}, cookie, method="POST",
                data={"sec_user_ids": json.dumps(chunk)},
                referer="https://www.douyin.com/")
        except Exception:
            continue
        rows = []
        if isinstance(data, dict):
            rows = data.get("data") or data.get("user_list") or \
                data.get("users") or []
            if isinstance(rows, dict):
                rows = list(rows.values())
        for row in rows:
            if not isinstance(row, dict):
                continue
            sec = row.get("sec_uid") or row.get("sec_user_id") or ""
            if sec:
                info[sec] = row
    return info


def _fill_nicknames(items, cookie):
    """补单聊对方昵称头像 + 群成员头像（群头像缺失时拼宫格，v1.3.4）。
    群聊显示群名，不能拿某个群成员的昵称覆盖。失败不阻断列表。"""
    secs = []
    for it in items:
        if it.get("is_group") or it.get("chat_type") == "group":
            for p in (it.get("participants") or [])[:9]:
                if p.get("sec_uid"):
                    secs.append(p["sec_uid"])
            continue
        sec = it.get("peer_sec_uid")
        # 备注只在 im/user/info 里有：单聊一律查，不能因已有昵称跳过，
        # 否则备注永远补不进来（v1.4.0）
        if sec:
            secs.append(sec)
    info = _user_info_map(secs, cookie)
    if not info:
        return items
    for it in items:
        if it.get("is_group") or it.get("chat_type") == "group":
            avatars = []
            for p in it.get("participants") or []:
                row = info.get(p.get("sec_uid") or "")
                if not row:
                    continue
                if row.get("nickname"):
                    p["nickname"] = row["nickname"]
                remark = _remark_of(row)
                if remark:
                    p["remark"] = remark
                    p["remark_name"] = remark
                    p["display_name"] = remark
                elif row.get("nickname"):
                    p["display_name"] = row["nickname"]
                avatar = _row_avatar(row)
                if avatar:
                    p["avatar"] = avatar
                    if len(avatars) < 9:
                        avatars.append(avatar)
            it["member_avatars"] = avatars
            continue
        row = info.get(it.get("peer_sec_uid") or "")
        if not row:
            continue
        if row.get("nickname"):
            it["nickname"] = row["nickname"]
        # 好友备注优先显示：display_name=备注（无备注=昵称），
        # nickname 保留纯昵称供导出目录名/搜索；聊天标题认 display_name
        remark = _remark_of(row)
        it["remark"] = remark
        it["remark_name"] = remark
        it["display_name"] = remark or it.get("nickname") or \
            it.get("display_name") or ""
        avatar = _row_avatar(row)
        if avatar:
            it["avatar"] = avatar
    return items


def _fill_sender_info(msgs, cookie):
    """给历史消息补发送者昵称头像（自己/对方/群成员，v1.3.4）。
    按 sender_sec_uid 批量查 im/user/info，失败不阻断历史。"""
    secs = [m.get("sender_sec_uid") for m in msgs
            if m.get("sender_sec_uid")]
    info = _user_info_map(secs, cookie)
    for m in msgs:
        row = info.get(m.get("sender_sec_uid") or "")
        m["sender_nickname"] = (row or {}).get("nickname") or ""
        m["sender_remark"] = _remark_of(row)
        m["sender_display_name"] = m["sender_remark"] or \
            m["sender_nickname"]
        m["sender_avatar"] = _row_avatar(row) if row else ""
    return msgs


def conversations():
    cookie = _require_login("私信会话列表")
    self_uid, self_sec = _self_info(cookie)
    body = pb_field_varint(2, 0)
    data = _im_post("/v1/message/get_message_by_init",
                    _CMD_CONVERSATIONS, body, inbox_type=1, cookie=cookie)
    items = parse_conversations(data, self_uid, self_sec)
    items = _fill_nicknames(items, cookie)
    for it in items:
        if not it["nickname"]:
            it["nickname"] = "未命名群聊" if it.get("is_group") else "未命名会话"
            if not it.get("display_name"):  # 备注已填时不覆盖（v1.4.0）
                it["display_name"] = it["nickname"]
    # 免打扰/屏蔽会话未读不计入角标总数（手机上屏蔽的群不扎眼，v1.3.4）
    unread_total = sum(max(0, it.get("unread_count") or 0) for it in items
                       if not it.get("is_muted"))
    unread_muted = sum(max(0, it.get("unread_count") or 0) for it in items
                       if it.get("is_muted"))
    return {"success": True, "items": items, "self_uid": self_uid,
            "self_sec_uid": self_sec,
            # 角标只算未屏蔽；屏蔽未读单独下发供列表灰显区分
            "unread_total": unread_total, "unread_count": unread_total,
            "unread_unmuted_total": unread_total,
            "unread_muted_total": unread_muted,
            "unread_all_total": unread_total + unread_muted}


# ---------------------------------------------------------------- 历史消息
def parse_history(data, self_uid="", self_sec_uid="", cursor=0):
    msgs = [parse_message(m, self_uid, self_sec_uid)
            for m in pb_msgs(data, 1)]
    next_cursor = pb_int(data, 2, 0)
    msgs.sort(key=lambda m: (m["index"], m["create_time"]))
    has_more = bool(msgs) and bool(next_cursor) and next_cursor != cursor
    return msgs, next_cursor, has_more


def build_history_body(conversation_id, conversation_type,
                       conversation_short_id, cursor=0, count=50):
    """get_by_conversation(301) 请求体（字段号为协议事实）。

    1=conversation_id(string) 2=conversation_type 3=conversation_short_id
    (int64) 4=1 5=cursor 6=count。short_id/cursor 可为前端回传的字符串，
    在此转 Python int 编码，64 位精度不丢。
    """
    body = b""
    body += pb_field_str(1, str(conversation_id))
    body += pb_field_varint(2, _to_int(conversation_type, 1) or 1)
    body += pb_field_varint(3, _to_int(conversation_short_id))
    body += pb_field_varint(4, 1)
    body += pb_field_varint(5, _to_int(cursor))
    body += pb_field_varint(6, max(1, min(_to_int(count, 50) or 50, 50)))
    return body


def _history_page(cookie, conversation_id, conversation_type,
                  conversation_short_id, cursor, count,
                  self_uid="", self_sec_uid=""):
    body = build_history_body(conversation_id, conversation_type,
                              conversation_short_id, cursor, count)
    data = _im_post("/v1/message/get_by_conversation", _CMD_HISTORY,
                    body, inbox_type=0, cookie=cookie)
    return parse_history(data, self_uid, self_sec_uid, int(cursor or 0))


def _to_int(v, default=0):
    try:
        return int(str(v).strip())
    except Exception:
        return default


def history(query):
    cookie = _require_login("私信记录")
    conv_id = (query.get("conversation_id") or [""])[0]
    if not conv_id:
        raise ValueError("缺少 conversation_id")
    short_id = _to_int((query.get("conversation_short_id") or ["0"])[0])
    conv_type = _to_int((query.get("conversation_type") or ["1"])[0], 1)
    cursor = _to_int((query.get("cursor") or ["0"])[0])
    count = _to_int((query.get("count") or ["50"])[0], 50)
    self_uid, self_sec = _self_info(cookie)
    msgs, next_cursor, has_more = _history_page(
        cookie, conv_id, conv_type, short_id, cursor, count,
        self_uid, self_sec)
    msgs = _fill_sender_info(msgs, cookie)
    # cursor 可能是 64 位大整数：字符串过 JSON，前端原样回传不丢精度
    return {"success": True, "items": msgs, "messages": msgs,
            "cursor": str(next_cursor), "cursor_str": str(next_cursor),
            "has_more": has_more,
            "self_uid": self_uid, "self_sec_uid": self_sec}


# ---------------------------------------------------------------- 媒体保存
def detect_format(head, content_type="", url="", kind=""):
    """按魔数 > Content-Type > URL 后缀 > kind 默认判断 (format, ext)。"""
    h = bytes(head or b"")
    if h.startswith(b"\xff\xd8\xff"):
        return "jpg", ".jpg"
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", ".png"
    if h.startswith((b"GIF87a", b"GIF89a")):
        return "gif", ".gif"
    if h[:4] == b"RIFF" and h[8:12] == b"WEBP":
        return "webp", ".webp"
    if h[:4] == b"RIFF" and h[8:12] == b"WAVE":
        return "wav", ".wav"
    if h.startswith(b"BM"):
        return "bmp", ".bmp"
    if h[4:8] == b"ftyp":
        brand = h[8:12]
        if brand in (b"M4A ", b"M4B ", b"mp42", b"mp41") and kind == "voice":
            return "m4a", ".m4a"
        if brand in (b"M4A ", b"M4B "):
            return "m4a", ".m4a"
        if brand in (b"qt  ",):
            return "mov", ".mov"
        return "mp4", ".mp4"
    if h.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm", ".webm"
    if h.startswith(b"#!SILK_V3") or h.startswith(b"\x02#!SILK_V3"):
        return "silk", ".silk"
    if h.startswith(b"#!AMR"):
        return "amr", ".amr"
    if h.startswith(b"OggS"):
        return "ogg", ".ogg"
    if h.startswith(b"fLaC"):
        return "flac", ".flac"
    if h.startswith(b"ID3") or (len(h) > 1 and h[0] == 0xFF
                                 and (h[1] & 0xE0) == 0xE0
                                 and (h[1] & 0x06) != 0):
        # MP3 帧同步与 ADTS AAC 区分：layer bits 非 0 为 MP3
        return "mp3", ".mp3"
    if h.startswith(b"%PDF"):
        return "pdf", ".pdf"
    if h.startswith(b"PK\x03\x04"):
        return "zip", ".zip"
    ct = (content_type or "").split(";")[0].strip().lower()
    by_ct = {
        "image/jpeg": ("jpg", ".jpg"), "image/png": ("png", ".png"),
        "image/gif": ("gif", ".gif"), "image/webp": ("webp", ".webp"),
        "image/bmp": ("bmp", ".bmp"), "video/mp4": ("mp4", ".mp4"),
        "video/quicktime": ("mov", ".mov"), "video/webm": ("webm", ".webm"),
        "audio/mpeg": ("mp3", ".mp3"), "audio/mp4": ("m4a", ".m4a"),
        "audio/x-m4a": ("m4a", ".m4a"), "audio/ogg": ("ogg", ".ogg"),
        "audio/wav": ("wav", ".wav"), "audio/x-wav": ("wav", ".wav"),
        "audio/amr": ("amr", ".amr"), "audio/flac": ("flac", ".flac"),
        "application/pdf": ("pdf", ".pdf"),
    }
    if ct in by_ct:
        return by_ct[ct]
    path = urllib.parse.urlparse(url or "").path.lower()
    m = re.search(r"\.([a-z0-9]{2,5})$", path)
    if m and m.group(1) in ("jpg", "jpeg", "png", "gif", "webp", "bmp",
                             "mp4", "mov", "webm", "mkv", "mp3", "m4a",
                             "ogg", "wav", "amr", "silk", "flac", "aac",
                             "pdf", "zip"):
        ext = m.group(1)
        return ("jpg" if ext == "jpeg" else ext), "." + ext
    default = {"image": ("jpg", ".jpg"), "video": ("mp4", ".mp4"),
               "voice": ("mp3", ".mp3"), "emoji": ("gif", ".gif"),
               "file": ("bin", ".bin")}.get(kind, ("bin", ".bin"))
    return default


def _resolve_save_dir(save_dir, conversation_name):
    if save_dir:
        target = Path(str(save_dir)).expanduser()
        if target.exists() and not target.is_dir():
            raise ValueError(f"另存目录不是文件夹：{save_dir}")
        try:
            target.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            raise ValueError(f"另存目录无法创建：{save_dir}（{e}）")
        return target
    target = _download_dir() / "私信媒体" / _safe_name(
        conversation_name or "未命名会话", 60)
    target.mkdir(parents=True, exist_ok=True)
    return target


def _download_to_temp(url, target_dir):
    headers = {"User-Agent": _ua(), "Referer": "https://www.douyin.com/",
               "Accept": "*/*"}
    cookie = _cookie()
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, headers=headers)
    tmp = target_dir / f".dm-tmp-{uuid.uuid4().hex[:12]}"
    size = 0
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            content_type = resp.headers.get("Content-Type") or ""
            with open(tmp, "wb") as fh:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > _MAX_MEDIA_BYTES:
                        raise ValueError("媒体文件超过 500MB 上限，已停止下载")
                    fh.write(chunk)
    except ValueError:
        tmp.unlink(missing_ok=True)
        raise
    except Exception as e:
        tmp.unlink(missing_ok=True)
        raise ValueError(f"媒体下载失败：{e}（链接可能已过期，"
                         "刷新私信记录后重试）")
    if size == 0:
        tmp.unlink(missing_ok=True)
        raise ValueError("媒体下载结果为空，链接可能已过期，刷新私信记录后重试")
    return tmp, size, content_type


def _convert_silk(silk_path, target_dir):
    """SILK -> wav（pilk 可用时），有 lameenc 再转 mp3。

    返回 (converted_path, format, note)；转不了返回 (None, "", note)。
    """
    try:
        import pilk
    except Exception:
        return None, "", ("语音为 SILK 格式，当前环境没有 pilk 解码器，"
                          "已保存原始 .silk 文件，普通播放器可能无法播放")
    pcm_path = target_dir / f".dm-pcm-{uuid.uuid4().hex[:12]}"
    try:
        pilk.decode(str(silk_path), str(pcm_path))
        raw = pcm_path.read_bytes()
        if not raw:
            raise ValueError("解码结果为空")
        if raw.startswith(b"RIFF"):  # 某些版本直接输出 wav
            wav_bytes, pcm = raw, raw[44:]
        else:  # 原始 PCM（16bit 单声道），包一层 WAV 头
            import io
            import wave
            pcm = raw
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(24000)
                wf.writeframes(raw)
            wav_bytes = buf.getvalue()
        try:
            import lameenc
            enc = lameenc.Encoder()
            enc.set_bit_rate(64)
            enc.set_in_sample_rate(24000)
            enc.set_channels(1)
            enc.set_quality(2)
            mp3 = enc.encode(pcm) + enc.flush()
            if mp3:
                out = target_dir / f".dm-mp3-{uuid.uuid4().hex[:12]}"
                out.write_bytes(mp3)
                return out, "mp3", "SILK 语音已解码转 MP3"
        except Exception:
            pass  # 无 lameenc 就给 wav
        out = target_dir / f".dm-wav-{uuid.uuid4().hex[:12]}"
        out.write_bytes(wav_bytes)
        return out, "wav", "SILK 语音已解码转 WAV"
    except Exception as e:
        return None, "", (f"SILK 语音解码失败（{e}），已保存原始 .silk 文件，"
                          "普通播放器可能无法播放")
    finally:
        pcm_path.unlink(missing_ok=True)


def _target_name(kind, ext, file_name, message_id, create_time, url):
    if file_name:
        stem = _safe_name(Path(str(file_name)).stem, 80)
        given_ext = Path(str(file_name)).suffix.lower()
        if given_ext and given_ext != ext and ext != ".bin":
            # 实际格式与原名后缀不一致时以实际格式为准，避免播不了
            return stem + ext
        return stem + (given_ext or ext)
    ts = _to_int(create_time)
    if ts > 10_000_000_000:
        when = datetime.fromtimestamp(ts / 1000)
    elif ts > 0:
        when = datetime.fromtimestamp(ts)
    else:
        when = datetime.now()
    if str(message_id or "").strip():
        mid = _safe_name(str(message_id), 40)
    else:
        mid = hashlib.md5((url or "").encode()).hexdigest()[:10]
    return f"{when:%Y%m%d_%H%M%S}_{mid}_{kind or 'media'}{ext}"


def save_media(body):
    url = str((body or {}).get("url") or "").strip()
    if not re.match(r"https?://", url):
        raise ValueError("缺少有效的媒体 url")
    kind = str(body.get("kind") or "other").strip() or "other"
    target_dir = _resolve_save_dir(body.get("save_dir"),
                                   body.get("conversation_name"))
    tmp, size, content_type = _download_to_temp(url, target_dir)
    converted = False
    note = ""
    final_tmp, final_size = tmp, size
    try:
        with open(tmp, "rb") as fh:
            head = fh.read(64)
        fmt, ext = detect_format(head, content_type, url, kind)
        if fmt == "silk" and kind in ("voice", "other"):
            conv_path, conv_fmt, conv_note = _convert_silk(tmp, target_dir)
            note = conv_note
            if conv_path is not None:
                converted = True
                fmt, ext = conv_fmt, "." + conv_fmt
                final_tmp = conv_path
                final_size = conv_path.stat().st_size
        name = _target_name(kind, ext, body.get("file_name"),
                            body.get("message_id"), body.get("create_time"),
                            url)
        dest = target_dir / name
        skipped = False
        if dest.exists() and dest.stat().st_size == final_size:
            skipped = True
            note = (note + "；" if note else "") + "已存在相同文件，已跳过（去重）"
        else:
            if dest.exists():  # 同名不同大小：加序号不覆盖
                stem, suffix = dest.stem, dest.suffix
                for i in range(1, 1000):
                    cand = target_dir / f"{stem}_{i}{suffix}"
                    if not cand.exists():
                        dest = cand
                        break
                    if cand.stat().st_size == final_size:
                        dest, skipped = cand, True
                        note = (note + "；" if note else "") + \
                            "已存在相同文件，已跳过（去重）"
                        break
            if not skipped:
                os.replace(final_tmp, dest)
                final_tmp = None
        return {"success": True, "path": str(dest),
                "file_name": dest.name, "size": final_size,
                "format": fmt, "converted": converted,
                "skipped": skipped, "note": note}
    finally:
        for p in (tmp, final_tmp):
            if p is not None:
                try:
                    Path(p).unlink(missing_ok=True)
                except Exception:
                    pass


# ---------------------------------------------------------------- 批量导出
_jobs = {}
_jobs_lock = threading.Lock()
_EXPORT_KINDS = ("image", "video", "voice", "emoji", "file")


def _job_public(job):
    return {"success": True, "job_id": job["job_id"],
            "status": job["status"], "total": job["total"],
            "done": job["done"], "saved": job["saved"],
            "skipped": job["skipped"], "failed": job["failed"],
            "dir": job["dir"], "message": job["message"],
            "scanned": job.get("scanned", 0)}


def _export_worker(job, cookie, conv_id, conv_type, short_id,
                   conv_name, save_dir):
    try:
        self_uid, self_sec = _self_info(cookie)
        media_msgs, seen = [], set()
        cursor, scanned = 0, 0
        for _ in range(_EXPORT_MAX_PAGES):
            if scanned >= _EXPORT_MAX_MESSAGES:
                break
            msgs, next_cursor, has_more = _history_page(
                cookie, conv_id, conv_type, short_id, cursor,
                _EXPORT_PAGE_SIZE, self_uid, self_sec)
            if not msgs:
                break
            for m in msgs:
                if m["id"] in seen:
                    continue
                seen.add(m["id"])
                scanned += 1
                if m["kind"] in _EXPORT_KINDS and m.get("media") \
                        and m["media"].get("url"):
                    media_msgs.append(m)
            job["scanned"] = scanned
            job["message"] = (f"正在拉取历史：已扫描 {scanned} 条消息，"
                              f"找到 {len(media_msgs)} 个媒体"
                              f"（范围：最近 {_EXPORT_MAX_MESSAGES} 条 / "
                              f"{_EXPORT_MAX_PAGES} 页）")
            if not has_more or not next_cursor or next_cursor == cursor:
                break
            cursor = next_cursor
        job["total"] = len(media_msgs)
        job["dir"] = str(_resolve_save_dir(save_dir, conv_name))
        if not media_msgs:
            job["status"] = "done"
            job["message"] = (f"扫描了 {scanned} 条消息，没有可保存的"
                              "图片/视频/语音/表情/文件")
            return
        for m in media_msgs:
            try:
                result = save_media({
                    "url": m["media"]["url"], "kind": m["kind"],
                    "file_name": m["media"].get("file_name") or "",
                    "save_dir": job["dir"],
                    "conversation_name": conv_name,
                    "message_id": m["server_message_id"] or m["id"],
                    "create_time": m["create_time"],
                })
                if result.get("skipped"):
                    job["skipped"] += 1
                else:
                    job["saved"] += 1
            except Exception:
                job["failed"] += 1
            job["done"] += 1
            job["message"] = (f"正在保存媒体 {job['done']}/{job['total']}"
                              f"（已扫描 {scanned} 条消息）")
        job["status"] = "done"
        job["message"] = (f"导出完成：扫描 {scanned} 条消息，"
                          f"保存 {job['saved']} 个，跳过重复 "
                          f"{job['skipped']} 个，失败 {job['failed']} 个")
    except Exception as e:
        job["status"] = "error"
        job["message"] = f"导出失败：{e}"


def export_start(body):
    cookie = _require_login("私信批量导出")
    conv_id = str(body.get("conversation_id") or "").strip()
    if not conv_id:
        raise ValueError("缺少 conversation_id")
    conv_type = _to_int(body.get("conversation_type"), 1)
    short_id = _to_int(body.get("conversation_short_id"))
    conv_name = str(body.get("conversation_name") or "未命名会话")
    save_dir = body.get("save_dir") or ""
    if save_dir:  # 先校验目录，失败立刻报错而不是进了后台才失败
        _resolve_save_dir(save_dir, conv_name)
    job = {"job_id": uuid.uuid4().hex[:16], "status": "running",
           "total": 0, "done": 0, "saved": 0, "skipped": 0, "failed": 0,
           "scanned": 0, "dir": "",
           "message": (f"正在拉取历史（范围：最近 {_EXPORT_MAX_MESSAGES} "
                       f"条消息 / {_EXPORT_MAX_PAGES} 页）")}
    with _jobs_lock:
        _jobs[job["job_id"]] = job
        # 只保留最近 20 个任务记录
        if len(_jobs) > 20:
            for old in list(_jobs)[:-20]:
                _jobs.pop(old, None)
    threading.Thread(
        target=_export_worker,
        args=(job, cookie, conv_id, conv_type, short_id, conv_name,
              save_dir),
        daemon=True, name="dm-export").start()
    return {"success": True, "job_id": job["job_id"],
            "message": job["message"]}


def export_status(query):
    job_id = (query.get("job_id") or [""])[0]
    with _jobs_lock:
        job = _jobs.get(job_id)
    if not job:
        raise ValueError("导出任务不存在（可能已过期），请重新发起导出")
    return _job_public(job)


# ---------------------------------------------------------------- 实时监听（WebSocket，默认关）
_listen = {"enabled": False, "connected": False, "auto_save": False,
           "received": 0, "saved": 0, "last_error": "", "recent": []}
_listen_lock = threading.Lock()
_listen_thread = None
_listen_stop = threading.Event()
_listen_sock = None


def _listen_status():
    with _listen_lock:
        return {"success": True, "enabled": _listen["enabled"],
                "connected": _listen["connected"],
                "auto_save": _listen["auto_save"],
                "received": _listen["received"],
                "saved": _listen["saved"],
                "last_error": _listen["last_error"],
                "recent": list(_listen["recent"])}


def _find_device_id(cookie):
    """尝试从 Cookie / query/user 接口拿 device_id，拿不到返回 ""。"""
    cookies = _parse_cookie(cookie)
    for key in ("device_id", "deviceId", "dy_device_id"):
        if cookies.get(key):
            return cookies[key]
    api_get = getattr(srv, "api_get", None) if srv else None
    if api_get:
        for path in ("/aweme/v1/web/query/user/",
                     "/aweme/v1/web/im/user/info/"):
            try:
                data = api_get(path, {}, cookie,
                               referer="https://www.douyin.com/")
            except Exception:
                continue
            for node in _walk(data):
                for key in ("device_id", "deviceId"):
                    v = node.get(key)
                    if v and str(v) not in ("0", ""):
                        return str(v)
    return ""


def frontier_access_key(device_id):
    raw = "9" + "e1bd35ec9db7b8d846de66ed140b1ad9" + str(device_id) \
        + "f8a69f1719916z"
    return hashlib.md5(raw.encode()).hexdigest()


def _ws_encode_frame(payload, opcode=2):
    """客户端帧（必须带掩码）。"""
    payload = bytes(payload)
    mask = os.urandom(4)
    header = bytearray([0x80 | opcode])
    n = len(payload)
    if n < 126:
        header.append(0x80 | n)
    elif n < 65536:
        header.append(0x80 | 126)
        header += struct.pack(">H", n)
    else:
        header.append(0x80 | 127)
        header += struct.pack(">Q", n)
    header += mask
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return bytes(header) + masked


def _ws_parse_frame(buf):
    """解析一帧，返回 (fin, opcode, payload, consumed)；数据不足返回 None。"""
    if len(buf) < 2:
        return None
    fin = bool(buf[0] & 0x80)
    opcode = buf[0] & 0x0F
    masked = bool(buf[1] & 0x80)
    length = buf[1] & 0x7F
    pos = 2
    if length == 126:
        if len(buf) < pos + 2:
            return None
        length = struct.unpack(">H", buf[pos:pos + 2])[0]
        pos += 2
    elif length == 127:
        if len(buf) < pos + 8:
            return None
        length = struct.unpack(">Q", buf[pos:pos + 8])[0]
        pos += 8
    mask = b""
    if masked:
        if len(buf) < pos + 4:
            return None
        mask = buf[pos:pos + 4]
        pos += 4
    if len(buf) < pos + length:
        return None
    payload = bytes(buf[pos:pos + length])
    if masked:
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return fin, opcode, payload, pos + length


def parse_push_frame(data, self_uid="", self_sec_uid=""):
    """PushFrame{7:payloadType,8:payload} -> (msg|None, log_id)。"""
    frame = pb_parse(data)
    log_id = pb_int(frame, 2, 0)
    payload_type = pb_str(frame, 7)
    payload = pb_one(frame, 8)
    if not isinstance(payload, bytes) or not payload:
        return None, log_id
    if payload_type and payload_type != "pb":
        return None, log_id
    response = pb_parse(payload)
    body = pb_msg(response, 6)
    notify = pb_msg(body, 500)
    msg_fields = pb_msg(notify, 5)
    if not msg_fields:
        return None, log_id
    return parse_message(msg_fields, self_uid, self_sec_uid), log_id


def _listen_on_message(msg):
    summary = {"conversation_id": msg.get("conversation_id", ""),
               "kind": msg.get("kind", "other"),
               "text": message_summary(msg),
               "create_time": msg.get("create_time", 0),
               "sender_uid": msg.get("sender_uid", ""),
               "is_self": msg.get("is_self", False)}
    with _listen_lock:
        _listen["received"] += 1
        _listen["recent"] = ([summary] + _listen["recent"])[:20]
        auto_save = _listen["auto_save"]
    if auto_save and msg.get("media") and msg["media"].get("url") \
            and msg.get("kind") in _EXPORT_KINDS:
        conv = msg.get("conversation_id") or ""
        name = f"实时监听_{conv[-8:]}" if conv else "实时监听"
        try:
            result = save_media({
                "url": msg["media"]["url"], "kind": msg["kind"],
                "file_name": msg["media"].get("file_name") or "",
                "conversation_name": name,
                "message_id": msg.get("server_message_id") or msg.get("id"),
                "create_time": msg.get("create_time"),
            })
            if not result.get("skipped"):
                with _listen_lock:
                    _listen["saved"] += 1
        except Exception as e:
            with _listen_lock:
                _listen["last_error"] = f"自动保存媒体失败：{e}"


def _listen_worker(cookie, device_id):
    global _listen_sock
    sessionid = _parse_cookie(cookie).get("sessionid", "")
    self_uid, self_sec = _self_info(cookie)
    query = urllib.parse.urlencode({
        "aid": "6383", "device_platform": "douyin_pc", "fpid": "9",
        "device_id": device_id, "token": sessionid,
        "access_key": frontier_access_key(device_id),
    })
    path = "/ws/v2?" + query
    sock = None
    try:
        raw_sock = socket.create_connection(
            ("frontier-im.douyin.com", 443), timeout=20)
        ctx = ssl.create_default_context()
        sock = ctx.wrap_socket(raw_sock,
                               server_hostname="frontier-im.douyin.com")
        with _listen_lock:
            _listen_sock = sock
        key = base64.b64encode(os.urandom(16)).decode()
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            "Host: frontier-im.douyin.com\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "Sec-WebSocket-Protocol: binary, base64, pbbp2\r\n"
            "Origin: https://www.douyin.com\r\n"
            f"User-Agent: {_ua()}\r\n"
            f"Cookie: {cookie}\r\n"
            "\r\n")
        sock.sendall(handshake.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise ConnectionError("握手时连接被关闭")
            buf += chunk
            if len(buf) > 65536:
                raise ConnectionError("握手响应异常")
        head, buf = buf.split(b"\r\n\r\n", 1)
        status_line = head.split(b"\r\n", 1)[0].decode("utf-8", "ignore")
        if " 101" not in status_line:
            raise ConnectionError(
                f"WebSocket 握手失败（{status_line}），"
                "可能登录已失效，请重新扫码登录后再试")
        with _listen_lock:
            _listen["connected"] = True
            _listen["last_error"] = ""
        sock.settimeout(30)
        fragments = b""
        last_ping = time.time()
        while not _listen_stop.is_set():
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                chunk = b""
                if time.time() - last_ping > 25:
                    sock.sendall(_ws_encode_frame(b"", opcode=9))
                    last_ping = time.time()
                continue
            if not chunk:
                raise ConnectionError("连接已被服务器关闭")
            buf += chunk
            while True:
                parsed = _ws_parse_frame(buf)
                if parsed is None:
                    break
                fin, opcode, payload, consumed = parsed
                buf = buf[consumed:]
                if opcode == 9:  # ping -> pong
                    sock.sendall(_ws_encode_frame(payload, opcode=10))
                elif opcode == 8:  # close
                    raise ConnectionError("服务器关闭了实时连接")
                elif opcode in (0, 1, 2):
                    fragments += payload
                    if not fin:
                        continue
                    data, fragments = fragments, b""
                    if opcode == 1:  # 文本帧可能是 base64 包裹
                        try:
                            data = base64.b64decode(data)
                        except Exception:
                            continue
                    msg, log_id = parse_push_frame(data, self_uid, self_sec)
                    if log_id:  # frontier ack，避免服务器重推
                        ack = pb_field_varint(2, log_id) + \
                            pb_field_str(7, "ack") + \
                            pb_field_bytes(8, str(log_id))
                        try:
                            sock.sendall(_ws_encode_frame(ack, opcode=2))
                        except Exception:
                            pass
                    if msg:
                        _listen_on_message(msg)
    except Exception as e:
        if not _listen_stop.is_set():
            with _listen_lock:
                _listen["last_error"] = f"实时监听连接失败：{e}"
    finally:
        with _listen_lock:
            _listen["connected"] = False
            _listen["enabled"] = False
            _listen_sock = None
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass


def listen_set(body):
    global _listen_thread
    enabled = bool(body.get("enabled"))
    auto_save = bool(body.get("auto_save"))
    if not enabled:
        _listen_stop.set()
        with _listen_lock:
            sock = _listen_sock
            _listen["enabled"] = False
            _listen["connected"] = False
            _listen["auto_save"] = auto_save
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
        return _listen_status()
    cookie = _require_login("私信实时监听")
    with _listen_lock:
        already = _listen["enabled"] and _listen_thread is not None \
            and _listen_thread.is_alive()
        _listen["auto_save"] = auto_save
    if already:
        return _listen_status()
    device_id = _find_device_id(cookie)
    if not device_id:
        with _listen_lock:
            _listen["enabled"] = False
            _listen["connected"] = False
            _listen["last_error"] = (
                "没拿到 device_id，实时监听无法连接：请确认已扫码登录，"
                "或先在抖音网页版打开一次私信页后再试")
        return _listen_status()
    _listen_stop.clear()
    with _listen_lock:
        _listen["enabled"] = True
        _listen["connected"] = False
        _listen["last_error"] = ""
    _listen_thread = threading.Thread(
        target=_listen_worker, args=(cookie, device_id),
        daemon=True, name="dm-listen")
    _listen_thread.start()
    return _listen_status()


# ---------------------------------------------------------------- 发送消息（v1.4.12 回复框）
# 协议事实（自写实现，未抄无许可证代码）：cmd=100，请求体字段
# 1=conversation_id 2=conversation_type 3=conversation_short_id
# 4=content(JSON 字符串) 5=ext(键值对，可空) 6=message_type
# 7=ticket(会话 core 字段 4) 8=client_message_id(uuid)。
# 文本 message_type=7，content={"type":0,"text":...,"aweType":700,
# "richTextInfos":[]}；抖音内置表情就是文本里的 [微笑] 表情码，
# 与网页版点表情插入输入框的行为一致，不另走表情消息类型。
# 未做（不做假按钮）：图片(27)/视频(30)/文件/语音/贴纸表情(5)发送
# 需要先走 upload/config 拿 STS、TOS 上传、Commit 拿 uri/skey，
# 图片本体还带 skey 加密；这条上传链未经真机验证，盲写大概率发
# 出对方打不开的幽灵消息，故 send_media 明确报错、前端禁用并说明。
_send_lock = threading.Lock()
_send_last_at = [0.0]


def build_send_body(conversation_id, conversation_type,
                    conversation_short_id, content, message_type,
                    ticket, client_message_id):
    """cmd 100 发送请求体（字段号为协议事实，代码自写）。"""
    body = b""
    body += pb_field_str(1, str(conversation_id))
    body += pb_field_varint(2, _to_int(conversation_type, 1) or 1)
    body += pb_field_varint(3, _to_int(conversation_short_id))
    body += pb_field_str(4, content)
    body += pb_field_varint(6, int(message_type))
    if ticket:
        body += pb_field_str(7, str(ticket))
    body += pb_field_str(8, str(client_message_id))
    return body


def text_content(text):
    """文本消息 content JSON（aweType 700，与接收侧解析对齐）。"""
    return json.dumps(
        {"type": 0, "text": text, "aweType": 700, "richTextInfos": []},
        ensure_ascii=False, separators=(",", ":"))


def _parse_send_response(data, self_uid="", self_sec_uid=""):
    """发送响应防御式解析：尽量提取服务端消息 id/index。

    响应结构未经真机确认，只认「看起来像一条消息」的子结构
    （含 conversation_id 或 server id 字段），提取不到就返回空，
    前端靠刷新历史确认送达，不假装拿到回执。
    """
    candidates = [data] + [pb_msg(data, n) for n in (1, 2, 3)]
    for cand in candidates:
        if not cand:
            continue
        msg = parse_message(cand, self_uid, self_sec_uid)
        if msg["server_message_id"] or msg["index"]:
            return msg
    return None


def send_message(body):
    """POST /api/app/messages/send：回复文本/表情码（写操作）。

    body: conversation_id/conversation_type/conversation_short_id/text
    可选 client_message_id（前端生成做幂等/去重，缺省后端生成）。
    成功判定严格：envelope error_code 必须为 0，否则透传服务端
    错误并提示不要连点重试（防风控/重复发送）。
    """
    cookie = _require_login("发送私信")
    conv_id = str(body.get("conversation_id") or "").strip()
    if not conv_id:
        raise ValueError("缺少 conversation_id，请先打开一个会话再回复")
    text = str(body.get("text") or "")
    if not text.strip():
        raise ValueError("消息内容不能为空")
    if len(text) > _SEND_TEXT_MAX:
        raise ValueError(f"消息太长（{len(text)} 字），抖音文本私信"
                         f"上限 {_SEND_TEXT_MAX} 字，请分段发送")
    ticket = _ticket_for(conv_id)
    if not ticket:
        raise ValueError("这个会话还没有发送凭据（ticket）：请先点"
                         "「刷新会话」重新拉取会话列表，再打开会话回复")
    with _send_lock:
        wait = _SEND_MIN_INTERVAL - (time.time() - _send_last_at[0])
        if wait > 0:
            raise ValueError("发送太频繁，请稍等一秒再发（防风控）")
        _send_last_at[0] = time.time()
    client_id = str(body.get("client_message_id") or "").strip() \
        or str(uuid.uuid4())
    payload = build_send_body(
        conv_id, body.get("conversation_type"),
        body.get("conversation_short_id"), text_content(text),
        _MSG_TYPE_TEXT, ticket, client_id)
    code, msg, data = _im_post_full(
        "/v1/message/send", _CMD_SEND, payload, inbox_type=0,
        cookie=cookie)
    if code != 0:
        raise ValueError(
            f"发送被抖音拒绝（错误 {code}：{msg or '未知原因'}）。"
            "不要连点重试；若提示登录/验证问题，请重新扫码登录，"
            "或先在抖音网页版手动发一条确认账号状态")
    self_uid, self_sec = _self_info(cookie)
    sent = _parse_send_response(data, self_uid, self_sec)
    return {"success": True, "client_message_id": client_id,
            "server_message_id": (sent or {}).get("server_message_id", ""),
            "index": (sent or {}).get("index", 0),
            "message": sent,
            "note": "" if sent else "服务端已受理，但回执里没解析到"
                    "消息 id；以刷新后的历史记录为准"}


def send_media(body):
    """图片/视频发送：明确未开通，不做假按钮（见本节头注释）。"""
    kind = str(body.get("kind") or "image")
    label = {"image": "图片", "video": "视频", "file": "文件",
             "voice": "语音", "emoji": "贴纸表情"}.get(kind, "媒体")
    raise ValueError(
        f"{label}发送暂未开通：抖音媒体私信要先走上传链"
        "（upload/config 拿 STS → TOS 上传 → Commit 拿 uri/skey，"
        "图片还带 skey 加密），这条链未经真机验证，盲发容易变成"
        "对方打不开的幽灵消息。先用文字/表情回复；"
        f"{label}请在抖音 App 或网页版发送")


# ---------------------------------------------------------------- 路由分发
_GET_ROUTES = {
    "/api/app/messages/conversations": lambda q: conversations(),
    "/api/app/messages/history": history,
    "/api/app/messages/export-status": export_status,
    "/api/app/messages/listen-status": lambda q: _listen_status(),
}

_POST_ROUTES = {
    "/api/app/messages/save-media": save_media,
    "/api/app/messages/export": export_start,
    "/api/app/messages/listen": listen_set,
    "/api/app/messages/send": send_message,
    "/api/app/messages/send-media": send_media,
}


def handle_get(path, query):
    handler = _GET_ROUTES.get(path)
    return handler(query or {}) if handler else None


def handle_post(path, body):
    handler = _POST_ROUTES.get(path)
    return handler(body or {}) if handler else None
