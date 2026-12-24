"""抖藏 v1.3.3 推荐流/列表无效条目过滤测试。

运行：python3 tests_v133_feed.py
构造混合条目（正常视频/纯图集/广告/直播占位/无 id/无作者无封面/
无播放地址空壳等）验证过滤与保留、占位合理化、推荐补拉逻辑形状；
打印计数，失败退出码非 0。
"""
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))
import server as srv

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name +
          (f" | {detail}" if detail else ""))


def video_aweme(aid, desc="正常视频", nickname="作者甲", cover=True,
                play=True, **extra):
    video = {"duration": 15000}
    if cover:
        video["origin_cover"] = {"url_list": [f"https://example.com/{aid}.jpg"]}
    if play:
        video["play_addr"] = {
            "url_list": [f"https://www.douyin.com/aweme/v1/play/?video_id={aid}"],
            "width": 720, "height": 1280}
    aweme = {"aweme_id": str(aid), "aweme_type": 0, "desc": desc,
             "create_time": 1700000000,
             "author": {"nickname": nickname, "sec_uid": f"SEC{aid}",
                        "uid": str(aid)},
             "video": video,
             "statistics": {"digg_count": 3}}
    aweme.update(extra)
    return aweme


def image_aweme(aid, desc="图集作品"):
    return {"aweme_id": str(aid), "aweme_type": 68, "desc": desc,
            "create_time": 1700000000,
            "author": {"nickname": "图集作者", "sec_uid": f"SEC{aid}"},
            "video": {},
            "images": [{"url_list": [f"https://example.com/{aid}-1.jpg"]},
                       {"url_list": [f"https://example.com/{aid}-2.jpg"]}]}


# ---------------------------------------------------------------- 过滤判定
normal = video_aweme(1)
check("正常视频保留", srv.is_valid_aweme(normal))
check("纯图集（aweme_type=68、无播放地址）保留",
      srv.is_valid_aweme(image_aweme(2)))
check("aweme_type 缺失时按结构判定保留",
      srv.is_valid_aweme({k: v for k, v in video_aweme(3).items()
                          if k != "aweme_type"}))
check("aweme_type 字符串 '0' 保留",
      srv.is_valid_aweme(video_aweme(4, aweme_type="0")))

check("广告 is_ads 剔除",
      srv.aweme_invalid_reason(video_aweme(10, is_ads=True)) == "ad")
check("广告 ad_info 剔除",
      srv.aweme_invalid_reason(
          video_aweme(11, ad_info={"ad_id": "x"})) == "ad")
check("广告 raw_ad_data 剔除",
      srv.aweme_invalid_reason(
          video_aweme(12, raw_ad_data="{}")) == "ad")
check("直播 is_live 剔除",
      srv.aweme_invalid_reason(video_aweme(13, is_live=True)) == "live")
check("直播 live_room 占位剔除",
      srv.aweme_invalid_reason(video_aweme(
          14, live_room={"room_id": "999", "status": 1})) == "live")
check("直播 room 占位（无播放地址）剔除",
      srv.aweme_invalid_reason(video_aweme(
          15, play=False, room={"id_str": "888"})) == "live")
check("裸 room_id 且无媒体剔除",
      srv.aweme_invalid_reason(video_aweme(
          16, play=False, live_room_id="777")) == "live")
check("裸 room_id 但可播（直播回放）保留",
      srv.is_valid_aweme(video_aweme(17, live_room_id="777")))
check("aweme_type 异常（101）剔除",
      srv.aweme_invalid_reason(video_aweme(18, aweme_type=101))
      == "aweme_type")
check("aweme_type 非数字剔除",
      srv.aweme_invalid_reason(video_aweme(19, aweme_type="x"))
      == "aweme_type")
check("已删除作品剔除",
      srv.aweme_invalid_reason(video_aweme(
          20, status={"is_delete": True})) == "deleted")

check("无 aweme_id 剔除",
      srv.aweme_invalid_reason(video_aweme("")) == "no_aweme_id")
check("aweme_id=0 剔除",
      srv.aweme_invalid_reason(video_aweme(0)) == "no_aweme_id")
check("非 dict 条目剔除", srv.aweme_invalid_reason(None) == "not_dict")

# Gao 截图复现：未知/无标题/未知作者空白占位卡
blank = {"aweme_id": "7300000000000000001", "aweme_type": 0, "desc": "",
         "author": {}, "video": {}}
check("空白占位卡（无作者/无封面/无媒体）剔除",
      not srv.is_valid_aweme(blank), srv.aweme_invalid_reason(blank))

no_author_no_cover = video_aweme(21, nickname="", cover=False)
no_author_no_cover["author"] = {}
check("无作者且无封面（有播放地址）剔除",
      srv.aweme_invalid_reason(no_author_no_cover)
      == "no_author_no_cover")
no_media = video_aweme(22, play=False)
check("无播放地址且无图片剔除",
      srv.aweme_invalid_reason(no_media) == "no_media")
check("图集无图片且无播放地址剔除",
      srv.aweme_invalid_reason({**image_aweme(23), "images": []})
      == "no_media")

no_author = video_aweme(24, nickname="")
no_author["author"] = {}
check("无作者但有封面+播放地址保留", srv.is_valid_aweme(no_author))
no_cover = video_aweme(25, cover=False)
check("有作者无封面但可播保留", srv.is_valid_aweme(no_cover))
no_title = video_aweme(26, desc="")
check("无标题但其余完整保留", srv.is_valid_aweme(no_title))

# ---------------------------------------------------------------- 混合列表
mixed = [blank, normal, video_aweme(10, is_ads=True), image_aweme(2),
         video_aweme(14, live_room={"room_id": "9"}), video_aweme(""),
         no_author, no_media, video_aweme(30)]
kept = srv.filter_valid_awemes(mixed)
check("混合列表只保留有效条目且顺序不变",
      [a["aweme_id"] for a in kept] == ["1", "2", "24", "30"],
      str([a["aweme_id"] for a in kept]))
items = srv.summarize_list(mixed)
check("summarize_list 同步过滤",
      [it["aweme_id"] for it in items] == ["1", "2", "24", "30"])
check("filter_valid_awemes(None) 返回空",
      srv.filter_valid_awemes(None) == [])

# ---------------------------------------------------------------- item 层过滤
check("is_valid_item 正常条目保留",
      srv.is_valid_item(srv.summarize(normal)))
check("is_valid_item 图集保留",
      srv.is_valid_item(srv.summarize(image_aweme(2))))
check("is_valid_item 空壳剔除",
      not srv.is_valid_item(srv.summarize(blank)))
check("is_valid_item 广告标记剔除",
      not srv.is_valid_item(srv.summarize(video_aweme(10, is_ads=True))))
check("filter_valid_items 混合过滤",
      [it["aweme_id"] for it in srv.filter_valid_items(items + [
          srv.summarize(blank), {"aweme_id": ""}, None])]
      == ["1", "2", "24", "30"])

# ---------------------------------------------------------------- 占位合理化
info = srv.video_info(srv.summarize(no_title))
check("无标题占位为（无标题作品）", info["desc"] == "（无标题作品）",
      info["desc"])
check("summarize 标题占位一致",
      srv.summarize(no_title)["title"] == "（无标题作品）")
info = srv.video_info(srv.summarize(no_author))
check("作者缺失占位为作者信息缺失（非未知作者）",
      info["author"]["nickname"] == "作者信息缺失"
      and info["author_missing"] is True)
info = srv.video_info(srv.summarize(no_cover))
check("封面缺失标记 cover_missing",
      info["cover_missing"] is True and info["cover_url"] == "")
info = srv.video_info(srv.summarize(image_aweme(2)))
check("图集封面用首图顶上且不标记缺失",
      info["cover_url"] == "https://example.com/2-1.jpg"
      and info["cover_missing"] is False)
info = srv.video_info(srv.summarize(normal))
check("正常条目占位标记均为 False",
      info["cover_missing"] is False and info["author_missing"] is False
      and info["author"]["nickname"] == "作者甲")

# ---------------------------------------------------------------- 推荐补拉
def batch(ids, **kw):
    return [video_aweme(i, **kw) for i in ids]


calls = []


def make_fetch(rounds):
    """rounds: 每次 fetch_batches 返回的一批原始条目（耗尽后返回空）。"""
    state = {"i": 0}

    def fetch(first):
        calls.append(first)
        if state["i"] >= len(rounds):
            return []
        out = rounds[state["i"]]
        state["i"] += 1
        return out
    return fetch


calls.clear()
page = srv._feed_page(make_fetch([batch([1, 2, 3])]), want=3)
check("首轮已满一页不补拉",
      [a["aweme_id"] for a in page] == ["1", "2", "3"] and calls == [True])

calls.clear()
page = srv._feed_page(make_fetch([
    [video_aweme(1), blank, video_aweme(10, is_ads=True)],
    batch([2, 3]),
    batch([4, 5]),
]), want=4)
check("过滤后不足一页逐批补拉填满",
      [a["aweme_id"] for a in page] == ["1", "2", "3", "4"]
      and calls == [True, False, False],
      f"{[a['aweme_id'] for a in page]} calls={calls}")

calls.clear()
page = srv._feed_page(make_fetch([
    [blank], [blank], [blank], [blank], [blank], batch([1]),
]), want=5)
check("补拉上限防死循环（首轮+最多3批）",
      page == [] and calls == [True, False, False, False],
      f"calls={calls}")

calls.clear()
page = srv._feed_page(make_fetch([
    batch([1, 1, 2]), batch([2, 3]),
]), want=3)
check("补拉去重（重复 id 不重复计数）",
      [a["aweme_id"] for a in page] == ["1", "2", "3"])

calls.clear()
page = srv._feed_page(make_fetch([batch([1]), []]), want=5)
check("补拉返回空批提前停止",
      [a["aweme_id"] for a in page] == ["1"] and calls == [True, False])


def flaky_fetch_factory(fail_after_first):
    state = {"n": 0}

    def fetch(first):
        state["n"] += 1
        if first:
            return batch([1, 2]) if fail_after_first else [blank]
        raise ValueError("风控")
    return fetch


page = srv._feed_page(flaky_fetch_factory(True), want=5)
check("补拉失败时已有条目照常返回",
      [a["aweme_id"] for a in page] == ["1", "2"])
try:
    srv._feed_page(flaky_fetch_factory(False), want=5)
    check("补拉失败且一条没有时抛错", False, "未抛错")
except ValueError:
    check("补拉失败且一条没有时抛错", True)

# ---------------------------------------------------------------- fetch_list 集成
orig_feed_once = srv._feed_once
feed_rounds = [
    [video_aweme(1), blank, video_aweme(10, is_ads=True)],
    [video_aweme(2), video_aweme(14, live_room={"room_id": "9"})],
    batch([3, 4, 5, 6]),
]
state = {"i": 0}


def fake_feed_once(cookie, count):
    out = feed_rounds[state["i"]] if state["i"] < len(feed_rounds) else []
    state["i"] += 1
    return out


srv._feed_once = fake_feed_once
try:
    result = srv.fetch_list("feed", "cookie", "", "0", 4)
finally:
    srv._feed_once = orig_feed_once
check("fetch_list 推荐流过滤+补拉填满一页",
      [it["aweme_id"] for it in result["items"]] == ["1", "2", "3", "4"]
      and result["has_more"] is True,
      str([it["aweme_id"] for it in result["items"]]))

orig_api_get = srv.api_get
srv.api_get = lambda *a, **kw: {
    "status_code": 0, "has_more": True, "max_cursor": "12345",
    "aweme_list": [blank, video_aweme(41), video_aweme(10, is_ads=True),
                   image_aweme(42)]}
try:
    result = srv.fetch_list("liked", "cookie", "SEC-FEED-TEST-UNIQUE",
                            "0", 20)
finally:
    srv.api_get = orig_api_get
check("fetch_list 点赞列表同类过滤且游标不变",
      [it["aweme_id"] for it in result["items"]] == ["41", "42"]
      and result["cursor"] == "12345" and result["has_more"] is True,
      str(result))

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
