"""抖藏 v1.3.2 内置一键自检测试。

运行：python3 tests_v132.py
构造各接口成功/失败响应，验证自检逐项结果、失败不中断、建议分类、
报告脱敏（不含 Cookie/sec_uid/长ID/本机用户名）、任务式接口形状。
"""
import sys
import time
from pathlib import Path
from types import SimpleNamespace

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))
import selfcheck_v132 as sc

results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name +
          (f" | {detail}" if detail else ""))


FAKE_COOKIE = "sessionid=SECRETSESSION123; UIFID=SECRETUIFID456; ttwid=abc"
FAKE_SEC = "MS4wLjABAAAAfakesecuidvalue1234567890"


def make_srv(fail_keys=()):
    def maybe(key, value):
        if key in fail_keys:
            raise ValueError(fail_keys[key])
        return value

    f120 = SimpleNamespace(
        search_videos=lambda q: maybe("search_video", {"items": [1, 2]}),
        collections_list=lambda: maybe("collections", {"items": [1]}),
        _user_list=lambda kind, q: maybe(kind, {"items": [1, 2, 3]}),
        following_feed=lambda q: maybe("following_feed", {"items": [1]}),
        notices_list=lambda q: maybe("notices", {"items": [1, 2]}),
        _load_subs=lambda: {"items": [{"sec_uid": FAKE_SEC}]},
    )
    dm = SimpleNamespace(
        conversations=lambda: maybe("dm", {"items": [1, 2]}))
    return SimpleNamespace(
        APP_VERSION="1.3.4",
        get_config=lambda: {},
        current_cookie=lambda cfg=None: FAKE_COOKIE,
        current_sec_uid=lambda cfg=None: FAKE_SEC,
        parse_cookie=lambda c: {"sessionid": "x"},
        anonymous_cookie=lambda: "anon",
        fetch_self=lambda c: maybe("login", {"sec_uid": FAKE_SEC}),
        fetch_list=lambda kind, c, s, cur="0", n=6: maybe(
            kind, {"items": [1, 2]}),
        fetch_search_user=lambda kw, c: maybe("search_user", [1]),
        fetch_user_detail=lambda s, c: maybe("profile", {"nickname": "x"}),
        fetch_user_videos=lambda s, c, cur="0", n=5: {"items": [1]},
        fetch_detail=lambda aid, c: maybe("parse", {"aweme_id": aid}),
        fetch_comments=lambda aid, c, cur="0", n=6: maybe(
            "comments", {"comments": [1, 2, 3]}),
        _f120=f120, _dm=dm, _f120_error="", _dm_error="",
    )


# ---- 全部通过 ----
sc.init(vars(make_srv()))
res = sc.run_checks()
check("自检 17 项齐全", len(res) == 17, str([r["key"] for r in res]))
check("全部通过", all(r["ok"] for r in res),
      str([(r["name"], r["error"]) for r in res if not r["ok"]]))
check("每项带耗时", all(r["elapsed_ms"] >= 0 for r in res))
check("详情含返回数量", any("返回" in r["detail"] for r in res))
names = [r["name"] for r in res]
for want in ("推荐视频", "搜索用户", "搜索视频", "用户主页", "点赞作品",
             "收藏作品", "收藏夹", "关注列表", "粉丝列表", "关注动态",
             "通知", "私信会话", "订阅检查", "解析示例链接", "评论"):
    check(f"含检查项 {want}", want in names)

report = sc.build_report(res)
check("报告含版本号", "v1.3.4" in report)
check("报告汇总 17/17", "17/17" in report)
check("报告明说只读不测写操作", "写操作" in report)
check("报告不含 sessionid 值", "SECRETSESSION123" not in report)
check("报告不含 UIFID 值", "SECRETUIFID456" not in report)
check("报告不含 sec_uid", FAKE_SEC not in report and "MS4w" not in report)

# ---- 部分失败：不中断 + 建议分类 + 错误脱敏 ----
sc.init(vars(make_srv(fail_keys={
    "notices": "通知接口被拒绝 status_code=5 参数不合法",
    "dm": f"私信失败 sessionid=SECRETSESSION123 sec={FAKE_SEC} "
          "uid=1234567890123456789 path=C:\\Users\\gao\\DouCang",
    "comments": "接口返回的数据格式变了，这块暂时解析不了",
    "search_user": "请先登录 status_code=2483",
})))
res2 = sc.run_checks()
by_key = {r["key"]: r for r in res2}
check("失败不中断其余项", len(res2) == 17
      and by_key["feed"]["ok"] and by_key["parse"]["ok"])
check("通知失败标记", not by_key["notices"]["ok"])
check("参数问题建议", "参数" in by_key["notices"]["advice"])
check("登录问题建议", "扫码登录" in by_key["search_user"]["advice"])
check("格式变更建议", "格式" in by_key["comments"]["advice"])
check("错误信息脱敏 sessionid", "SECRETSESSION123" not in by_key["dm"]["error"])
check("错误信息脱敏 sec_uid", "MS4w" not in by_key["dm"]["error"])
check("错误信息脱敏长ID", "1234567890123456789" not in by_key["dm"]["error"])
check("错误信息脱敏用户名", "gao" not in by_key["dm"]["error"])
report2 = sc.build_report(res2)
check("失败报告汇总", "13/17" in report2 and "4 项失败" in report2)
check("失败报告含错误与建议", "错误：" in report2 and "建议：" in report2)
check("失败报告无敏感值", all(s not in report2 for s in
      ("SECRETSESSION123", "SECRETUIFID456", FAKE_SEC, "MS4w")))

# ---- 未登录 ----
srv3 = make_srv()
srv3.current_cookie = lambda cfg=None: ""
srv3.current_sec_uid = lambda cfg=None: ""
sc.init(vars(srv3))
res3 = sc.run_checks()
by3 = {r["key"]: r for r in res3}
check("未登录时登录项失败+建议扫码",
      not by3["login"]["ok"] and "扫码" in by3["login"]["advice"])
check("未登录时主页项失败", not by3["profile"]["ok"])

# ---- 关注为空不算失败 ----
srv4 = make_srv(fail_keys={"following_feed": "关注列表为空，先关注几位作者再看动态"})
sc.init(vars(srv4))
by4 = {r["key"]: r for r in sc.run_checks()}
check("关注为空视为通过并说明", by4["following_feed"]["ok"]
      and "为空" in by4["following_feed"]["detail"])

# ---- 无订阅作者 ----
srv5 = make_srv()
srv5._f120._load_subs = lambda: {"items": []}
sc.init(vars(srv5))
by5 = {r["key"]: r for r in sc.run_checks()}
check("无订阅时订阅项通过并说明", by5["subscriptions"]["ok"]
      and "暂无订阅" in by5["subscriptions"]["detail"])

# ---- sanitize / advice 单元 ----
check("sanitize Cookie 头", "abc123" not in sc.sanitize("Cookie: sessionid=abc123; x=1"))
check("sanitize URL token", "tok999" not in sc.sanitize("https://x/?a_bogus=tok999&b=1"))
check("advice 风控", "风控" in sc.advice_for("HTTP 403 风控"))
check("advice 网络", "网络" in sc.advice_for("urlopen error timed out"))
check("advice 兜底", "报告" in sc.advice_for("莫名错误"))

# ---- 任务式接口 ----
sc.init(vars(make_srv()))
started = sc.handle_post("/api/app/selfcheck/start", {})
check("start 返回 job", started["success"] and started["job_id"]
      and started["total"] == 17)
deadline = time.time() + 10
payload = started
while payload["status"] != "done" and time.time() < deadline:
    time.sleep(0.05)
    payload = sc.handle_get("/api/app/selfcheck/status",
                            {"job_id": [started["job_id"]]})
check("任务跑完 done", payload["status"] == "done")
check("任务汇总字段", payload["passed"] == 17 and payload["failed"] == 0
      and "全部正常" in payload["summary"])
check("任务带脱敏报告", "一键自检报告" in payload["report"]
      and "SECRET" not in payload["report"])
check("未知路径返回 None", sc.handle_get("/api/app/other", {}) is None
      and sc.handle_post("/api/app/other", {}) is None)

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
