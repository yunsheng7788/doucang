#!/usr/bin/env python3
# v1.4.2 追加：搜索验证 Cookie 回写 / 实况图文全量+BGM / 未读区分
import json, os, sys, tempfile
os.chdir(os.path.dirname(os.path.abspath(__file__)))
import server, dm_v130 as dm

fails = []
def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f" | {detail}" if detail and not cond else ""))
    if not cond: fails.append(name)

# 1 搜索验证 Cookie 合并
tmp = tempfile.mkdtemp()
cfg_file = server.CONFIG_FILE
server.CONFIG_FILE = type(cfg_file)(tmp) / "config.json"
server.save_json(server.CONFIG_FILE, {
    "cookie": "sessionid=OLD; UIFID=old-u; s_v_web_id=old-fp",
    "sec_uid": "SEC_ME", "current_sec_uid": "SEC_ME",
    "accounts": [{"sec_uid": "SEC_ME", "nickname": "我",
                  "cookie": "sessionid=OLD; UIFID=old-u; s_v_web_id=old-fp",
                  "is_valid": True}]})
server.mark_search_verify()
changed = server.merge_verify_cookies(
    "sessionid=OLD; UIFID=new-u; s_v_web_id=new-fp; ttwid=new-t")
cfg = server.get_config(); ck = server.parse_cookie(server.current_cookie(cfg))
check("验证票据合并 UIFID/fp/ttwid 更新", changed >= 3 and ck.get("UIFID") == "new-u"
      and ck.get("s_v_web_id") == "new-fp" and ck.get("ttwid") == "new-t", str(ck))
check("合并后冷却解除", server._search_verify_until == 0)
changed2 = server.merge_verify_cookies("sessionid=OTHER; UIFID=u2")
ck2 = server.parse_cookie(server.current_cookie(server.get_config()))
check("异账号 sessionid 不顶掉当前账号", ck2.get("sessionid") == "OLD" and ck2.get("UIFID") == "u2")
server.CONFIG_FILE = cfg_file

# 2 实况/图文全量 + BGM
aweme = {"aweme_id": "1", "aweme_type": 68, "media_type": 2, "desc": "图文",
         "author": {"nickname": "a", "sec_uid": "s"},
         "images": [
             {"url_list": ["https://x/1.jpg"], "video": {"play_addr": {"url_list": ["https://x/1.mp4"]}}},
             {"display_image": {"url_list": ["https://x/2.jpg"]}},
             {"url_list": ["https://x/3.jpg"], "video": {"play_addr": {"url_list": ["https://x/3.mp4"]}}}],
         "music": {"title": "歌", "play_url": {"url_list": []}},
         "video": {"play_addr": {"url_list": ["https://x/slideshow.mp4"]}}}
item = server.summarize(aweme)
check("图片全量 3 张", len(item["images"]) == 3, str(item["images"]))
check("BGM 幻灯片流兜底不为空", item["bgm_url"] == "https://x/slideshow.mp4", item["bgm_url"])
info = server.video_info(item)
check("media_urls 槽位对齐 3 个", len(info["media_urls"]) == 3
      and [m["type"] for m in info["media_urls"]] == ["live_photo", "image", "live_photo"],
      str(info["media_urls"]))
check("music.play_url 回落 bgm", info["music"]["play_url"] == "https://x/slideshow.mp4")
aweme2 = dict(aweme); aweme2.pop("images")
aweme2["image_post_info"] = {"images": [{"url_list": ["https://x/a.jpg"]},
                                        {"url_list": ["https://x/b.jpg"]}]}
check("image_post_info 图片形态全量", len(server._aweme_images(aweme2)) == 2)

# 3 未读区分：ext 新键名 + 转义形态
def fv_(n, v):
    out = b""
    x = (n << 3) | 0
    while x >= 0x80: out += bytes([(x & 0x7f) | 0x80]); x >>= 7
    out += bytes([x])
    while v >= 0x80: out += bytes([(v & 0x7f) | 0x80]); v >>= 7
    return out + bytes([v])
def fb_(n, b):
    if isinstance(b, str): b = b.encode()
    out = b""; x = (n << 3) | 2
    while x >= 0x80: out += bytes([(x & 0x7f) | 0x80]); x >>= 7
    out += bytes([x]); ln = len(b)
    while ln >= 0x80: out += bytes([(ln & 0x7f) | 0x80]); ln >>= 7
    return out + bytes([ln]) + b
def conv(cid, badge, meta):
    core = fb_(1, cid) + fv_(3, 2) + fb_(5, "群") + fv_(10, badge)
    core += fb_(50, fb_(10, meta))
    core += fb_(51, fv_(16, 0))
    return fb_(1, fb_(1, core))
items = dm.parse_conversations(dm.pb_parse(
    conv("0:2:1", 93, json.dumps({"disturb_type": 1}))
    + conv("0:2:2", 5, json.dumps({"ext": json.dumps({"is_mute": 1})}))
    + conv("0:2:3", 7, json.dumps({"disturb_type": 0}))), "2002", "SEC_ME")
by = {i["conversation_id"]: i for i in items}
check("disturb_type=1枚举不误判(v1.4.4回滚)", by["0:2:1"]["is_muted"] is False)
check("转义嵌套 is_mute 屏蔽识别", by["0:2:2"]["is_muted"] is True)
check("disturb_type=0 不误判", by["0:2:3"]["is_muted"] is False)
unmuted = sum(i["unread_count"] for i in items if not i["is_muted"])
muted = sum(i["unread_count"] for i in items if i["is_muted"])
check("未读区分 未屏蔽100/屏蔽5(v1.4.4回滚)", unmuted == 100 and muted == 5, f"{unmuted}/{muted}")

print(f"\n{ 'ALL PASS' if not fails else 'FAIL: '+str(fails)}")
sys.exit(1 if fails else 0)
