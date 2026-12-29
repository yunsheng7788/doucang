"""抖藏 v1.2.0 自动化测试：隔离副本 + 构造数据，逐功能断言。
运行：python3 tests_v120.py（在工程目录外任意位置均可，脚本自建隔离副本）
输出逐项 PASS/FAIL，退出码非 0 表示有失败。"""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request, urllib.error
from pathlib import Path

SRC = Path(__file__).resolve().parent
results = []
def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + (f" | {detail}" if detail else ""))

def main():
    tmp = Path(tempfile.mkdtemp(prefix="doucang-test-"))
    app = tmp / "app"
    shutil.copytree(SRC, app, ignore=shutil.ignore_patterns(
        "node_modules", "__pycache__", "downloads", "data", "dist-exe", ".git"))
    dl = app / "downloads"; dl.mkdir(exist_ok=True)
    # 构造媒体库样本：两个相同内容（重复）+ 一个不同 + 封面
    blob = b"\x00\x00\x00\x18ftypmp42" + b"A" * 200000
    (dl / "作者甲_作品一_111.mp4").write_bytes(blob)
    (dl / "作者甲_作品一_111.jpg").write_bytes(b"\xff\xd8\xff" + b"j" * 5000)
    (dl / "作者甲_作品一副本_222.mp4").write_bytes(blob)
    (dl / "作者乙_作品二_333.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"B" * 150000)
    env = dict(os.environ)
    proc = subprocess.Popen([sys.executable, "server.py", "18931"], cwd=app, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = "http://127.0.0.1:18931"
    def req(method, path, body=None):
        r = urllib.request.Request(base + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            try: return e.code, json.loads(e.read() or b"{}")
            except Exception: return e.code, {}
    try:
        for _ in range(50):
            try:
                s, d = req("GET", "/api/health"); break
            except Exception: time.sleep(0.3)
        check("健康检查 version 与 server 一致", d.get("version") in (SRC/"server.py").read_text(encoding="utf-8") and bool(d.get("version")), str(d)[:80])
        # 订阅
        s, d = req("POST", "/api/app/subscriptions/add", {"sec_uid": "MS4wTEST", "nickname": "测试作者", "avatar": ""})
        check("订阅添加", d.get("success") and any(x["sec_uid"] == "MS4wTEST" for x in d["items"]))
        check("订阅条目别名字段", d["items"] and "last_checked_at" in d["items"][0] and "id" in d["items"][0])
        s, d = req("POST", "/api/app/subscriptions/settings", {"enabled": True, "interval_minutes": 30, "auto_download": True})
        check("订阅设置 auto_download 别名", d["settings"].get("auto_download") is True and d["settings"].get("auto_download_default") is True)
        s, d = req("GET", "/api/app/subscriptions")
        check("订阅列表+settings", d.get("success") and "settings" in d and "new_items" in d)
        s, d = req("POST", "/api/app/subscriptions/check-now", {})
        check("订阅检查形状(无Cookie逐作者透传或完成)", "checked" in d or "errors" in d or not d.get("success"), str(d)[:120])
        s, d = req("POST", "/api/app/subscriptions/remove", {"sec_uid": "MS4wTEST"})
        check("订阅移除", d.get("success") and not d["items"])
        # 媒体库
        s, d = req("GET", "/api/app/library")
        check("媒体库列表3条封面不单独成条", d.get("success") and d["total"] == 3, f"total={d.get('total')}")
        it = d["items"][0] if d.get("items") else {}
        check("媒体库条目字段 id/mtime/cover", "id" in it and "mtime" in it and "cover" in it)
        s, d = req("GET", "/api/app/library?sort=size&order=asc")
        check("媒体库按大小排序", d["items"][0]["size"] <= d["items"][-1]["size"])
        s, d = req("GET", "/api/app/library/stats")
        check("媒体库统计字段", d.get("total_count") == 3 and d.get("duplicate_count") == 1 and "authors" in d, str({k: d.get(k) for k in ("total_count","duplicate_count")}))
        s, d = req("POST", "/api/app/library/delete", {"paths": ["/etc/passwd"]})
        check("媒体库越界删除拒绝", not d.get("success"))
        s, d = req("POST", "/api/app/library/duplicates/clean", {"keep_first": True})
        check("重复清理", d.get("success"))
        s, d = req("GET", "/api/app/library")
        check("清理后剩2条", d.get("total") == 2, f"total={d.get('total')}")
        # 写操作无 Cookie
        for name, path, body in [
            ("点赞", "/api/app/action/like", {"aweme_id": "1", "liked": True}),
            ("取消点赞参数", "/api/app/action/like", {"aweme_id": "1", "liked": False}),
            ("收藏", "/api/app/action/collect", {"aweme_id": "1", "collected": True}),
            ("关注", "/api/app/action/follow", {"sec_uid": "x", "follow": True}),
            ("评论", "/api/app/action/comment", {"aweme_id": "1", "text": "hi"}),
            ("编辑资料", "/api/app/profile/edit", {"nickname": "n"}),
            ("作品置顶", "/api/app/profile/work-action", {"aweme_id": "1", "action": "pin"}),
            ("收藏夹新建", "/api/app/collections/create", {"name": "x"}),
        ]:
            s, d = req("POST", path, body)
            check(f"写操作[{name}]无Cookie明确错误不假装成功", not d.get("success") and bool(d.get("error")), str(d.get("error"))[:60])
        for name, path in [("关注列表", "/api/app/profile/following"), ("粉丝列表", "/api/app/profile/followers"),
                           ("主页概览", "/api/app/profile/overview"), ("通知", "/api/app/notices"),
                           ("私信会话", "/api/app/messages/conversations"), ("收藏夹列表", "/api/app/collections"),
                           ("关注动态", "/api/app/following-feed")]:
            s, d = req("GET", path)
            check(f"[{name}]无Cookie明确错误", not d.get("success") and bool(d.get("error")), str(d.get("error"))[:60])
        # 搜索形状（匿名预期需登录错误或成功）
        for name, path in [("视频搜索", "/api/app/search-videos?keyword=test"),
                           ("话题搜索", "/api/app/search-topics?keyword=test"),
                           ("音乐搜索", "/api/app/search-music?keyword=test")]:
            s, d = req("GET", path)
            check(f"[{name}]形状明确(成功或需登录错误)", d.get("success") or bool(d.get("error")), str(d.get("error"))[:60])
        # 旧接口回归
        for name, path in [("config", "/api/app/config"), ("history", "/api/app/history"), ("tasks", "/api/app/tasks")]:
            s, d = req("GET", path)
            check(f"旧接口回归[{name}]", s == 200)
    finally:
        proc.terminate()
    # 静态回归：主题/双声
    fe = SRC / "frontend" / "src"
    check("主题皮肤模块+持久化键", "doucang_skin" in (fe / "lib/theme-skins.ts").read_text())
    check("媒体仲裁入口安装", "media-arbiter" in (fe / "main.tsx").read_text() or "arbiter" in (fe / "main.tsx").read_text())
    check("导航新入口齐全", all(x in (fe / "components/layout/sidebar.tsx").read_text() for x in ["订阅监控", "本地媒体库", "关注动态", "通知"]))
    failed = [r for r in results if not r[1]]
    print(f"\n共 {len(results)} 项，通过 {len(results)-len(failed)}，失败 {len(failed)}")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
