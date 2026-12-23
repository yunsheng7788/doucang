#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""桌面版入口：本地服务 + 原生窗口（pywebview，用系统 Edge WebView2 渲染）。
打包成 exe 见 build.bat。8788 被占时自动换下一个空闲端口。
扫码登录走原版同款路线：弹出抖音网页登录窗口，用户扫码后从 WebView
读 Cookie 并保存为账号（passport 接口直连已被抖音加签名门槛，不可靠）。"""
import json
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer

import webview

import server

PORT = None


class Api:
    """暴露给前端 window.pywebview.api 的桌面能力。"""

    def __init__(self):
        self._login_window = None
        self._login_cancelled = False

    def open_douyin_login(self):
        """打开抖音登录窗口，轮询 Cookie，登录成功后保存账号。"""
        self._login_cancelled = False
        win = webview.create_window(
            "登录抖音（扫码后自动保存）", "https://www.douyin.com/",
            width=1100, height=780, min_size=(900, 600))
        self._login_window = win
        deadline = time.time() + 300
        try:
            while time.time() < deadline:
                if self._login_cancelled:
                    return {"success": False, "message": "已取消登录"}
                time.sleep(1.5)
                try:
                    cookies = win.get_cookies() or []
                except Exception:
                    continue
                jar = {}
                for c in cookies:
                    try:
                        for name, morsel in c.items():
                            jar[name] = morsel.value
                    except Exception:
                        continue
                if jar.get("sessionid"):
                    cookie_str = "; ".join(f"{k}={v}" for k, v in jar.items())
                    return self._save_account(cookie_str)
            return {"success": False, "message": "登录超时（5 分钟），请重试"}
        finally:
            try:
                win.destroy()
            except Exception:
                pass
            self._login_window = None

    def cancel_douyin_login(self):
        self._login_cancelled = True
        if self._login_window is not None:
            try:
                self._login_window.destroy()
            except Exception:
                pass
        return {"success": True, "message": "已取消登录"}

    def _save_account(self, cookie_str):
        req = urllib.request.Request(
            f"http://127.0.0.1:{PORT}/api/app/accounts/add",
            data=json.dumps({"cookie": cookie_str}).encode(),
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read().decode("utf-8", "ignore"))
        except Exception as e:
            return {"success": False, "message": f"保存账号失败：{e}"}
        if data.get("success"):
            return {"success": True,
                    "message": f"登录成功：{data.get('nickname') or '已保存账号'}",
                    "nickname": data.get("nickname") or "",
                    "sec_uid": data.get("sec_uid") or ""}
        return {"success": False,
                "message": data.get("message") or "Cookie 校验失败，请重新登录"}


if __name__ == "__main__":
    httpd = None
    for candidate in range(8788, 8799):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", candidate), server.Handler)
            PORT = candidate
            break
        except OSError:
            continue
    if httpd is None:
        raise SystemExit("8788-8798 端口都被占用，请关掉已在运行的抖藏后重试。")
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    webview.create_window("抖藏 DouCang", f"http://127.0.0.1:{PORT}",
                          width=1180, height=800, min_size=(900, 600),
                          js_api=Api())
    import os
    icon = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "icon.ico")
    try:
        webview.start(icon=icon if os.path.exists(icon) else None)
    except TypeError:
        webview.start()
    httpd.shutdown()
