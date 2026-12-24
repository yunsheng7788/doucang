#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""桌面版入口：本地服务 + 原生窗口（pywebview，用系统 Edge WebView2 渲染）。
打包成 exe 见 build.bat。8788 被占时自动换下一个空闲端口。
扫码登录走原版同款路线：弹出抖音网页登录窗口，用户扫码后从 WebView
读 Cookie 并保存为账号（passport 接口直连已被抖音加签名门槛，不可靠）。"""
import json
import os
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer

import webview

import server
import updater_v133

PORT = None



def _hex_to_colorref(hex_color):
    """#RRGGBB -> COLORREF(0x00BBGGRR)；非法返回 None。"""
    try:
        h = str(hex_color).lstrip("#")
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        n = int(h, 16)
        return ((n & 0xFF) << 16) | (n & 0xFF00) | ((n >> 16) & 0xFF)
    except Exception:
        return None


def apply_titlebar_theme(caption, text, border, dark):
    """Windows DWM 标题栏染色：caption/文字/边框跟随主题，保留原生
    最小化/最大化/关闭按钮（不做假窗口按钮）。Win11 支持
    DWMWA_CAPTION_COLOR(35)/TEXT_COLOR(36)/BORDER_COLOR(34)，
    Win10 仅暗色模式属性(20)；不支持的系统静默降级不报错。"""
    if os.name != "nt":
        return {"success": False, "message": "仅 Windows 桌面版"}
    try:
        import ctypes
        hwnd = ctypes.windll.user32.FindWindowW(None, "抖藏 DouCang")
        if not hwnd:
            return {"success": False, "message": "窗口未就绪"}
        dwm = ctypes.windll.dwmapi
        applied = []
        dark_val = ctypes.c_int(1 if dark else 0)
        if dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_val),
                                     ctypes.sizeof(dark_val)) == 0:
            applied.append("dark")
        for attr, color, name in ((35, caption, "caption"),
                                  (36, text, "text"),
                                  (34, border, "border")):
            ref = _hex_to_colorref(color)
            if ref is None:
                continue
            val = ctypes.c_uint(ref)
            if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val),
                                         ctypes.sizeof(val)) == 0:
                applied.append(name)
        return {"success": bool(applied), "applied": applied}
    except Exception as exc:
        return {"success": False, "message": str(exc)}

def _valid_verify_url(verify_url, keyword=""):
    """只允许打开抖音站内搜索页，防前端传入任意地址。"""
    import urllib.parse
    url = str(verify_url or "").strip()
    try:
        p = urllib.parse.urlparse(url)
    except Exception:
        p = None
    if p and p.scheme == "https" and p.netloc in (
            "www.douyin.com", "douyin.com") and \
            p.path.startswith("/search/"):
        return url
    kw = urllib.parse.quote(str(keyword or "").strip() or "抖音")
    return f"https://www.douyin.com/search/{kw}?type=general"


def _cookie_inject_js(cookie_str):
    """把 Cookie 串组装成 document.cookie 注入脚本（纯函数可测）。
    值做 JSON 转义防注入；httpOnly Cookie 浏览器会拒绝写入，无副作用。"""
    pairs = []
    for part in str(cookie_str or "").split(";"):
        part = part.strip()
        if "=" in part:
            name, value = part.split("=", 1)
            name = name.strip()
            if name and all(c.isalnum() or c in "_-" for c in name):
                pairs.append(f"{name}={value.strip()}")
    if not pairs:
        return ""
    lines = [
        "document.cookie = %s + '; domain=.douyin.com; path=/';"
        % json.dumps(pair) for pair in pairs]
    return "\n".join(lines)


class Api:
    """暴露给前端 window.pywebview.api 的桌面能力。"""

    def __init__(self):
        self._login_window = None
        self._login_cancelled = False
        self._verify_window = None
        self._verify_cancelled = False
        self._update_progress = {
            "percent": 0, "downloaded": 0, "total": 0, "speed_bps": 0,
            "status": "idle", "message": "",
        }

    def get_update_progress(self):
        """更新进度：percent/downloaded/total/speed_bps/status/message。
        status 取值 idle/downloading/applying/error。"""
        return dict(self._update_progress)

    def _set_update_progress(self, **fields):
        self._update_progress.update(fields)

    def set_titlebar_theme(self, caption, text, border, dark):
        """前端主题切换时通知：标题栏颜色跟随主题+亮暗模式。"""
        return apply_titlebar_theme(caption, text, border, bool(dark))

    def get_clipboard_text(self):
        """读系统剪贴板文本（仅 Windows，ctypes 直读 CF_UNICODETEXT）。
        剪贴板监听开关打开时前端轮询；内容只在本机比对链接，不落盘。"""
        if os.name != "nt":
            return {"success": False, "text": "", "message": "仅桌面版支持"}
        try:
            import ctypes
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            CF_UNICODETEXT = 13
            if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                return {"success": True, "text": ""}
            if not user32.OpenClipboard(None):
                return {"success": False, "text": "", "message": "剪贴板被占用"}
            try:
                handle = user32.GetClipboardData(CF_UNICODETEXT)
                if not handle:
                    return {"success": True, "text": ""}
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    return {"success": True, "text": ""}
                try:
                    text = ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(handle)
                return {"success": True, "text": text[:10000]}
            finally:
                user32.CloseClipboard()
        except Exception as exc:
            return {"success": False, "text": "", "message": str(exc)}

    def download_and_apply_update(self, download_url, expected_size=0,
                                  expected_sha256=""):
        """内置更新（v1.3.3 重做，无 bat、无黑窗口）：下载新 exe 到
        当前 exe 同目录 DouCang.new.exe，校验（>1MB/MZ/大小/SHA256）
        后由 updater_v133 进程内静默替换并拉起新版，本进程延迟退出；
        改名被锁定时 updater 自动 fallback 隐藏 PowerShell helper
        等本进程退出后替换。data 配置不动。失败透传错误、不退出、
        清理 tmp。expected_size/expected_sha256 可选，来自版本接口。"""
        if not getattr(sys, "frozen", False):
            return {"success": False,
                    "message": "当前不是打包版 exe，无法内置更新，请手动下载替换"}
        url = str(download_url or "")
        if not url.startswith("https://"):
            return {"success": False, "message": "更新下载地址无效"}
        plan = updater_v133.plan_paths(sys.executable)
        exe_path = plan["exe_path"]
        tmp_path = plan["tmp_path"]
        try:
            want_size = int(expected_size or 0)
        except (TypeError, ValueError):
            want_size = 0
        self._update_progress = {
            "percent": 0, "downloaded": 0, "total": want_size,
            "speed_bps": 0, "status": "downloading",
            "message": "正在下载更新…",
        }
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "DouCang-Updater"})
            downloaded = 0
            started = time.monotonic()
            with urllib.request.urlopen(req, timeout=60) as r, \
                    open(tmp_path, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0) or want_size
                self._set_update_progress(total=total)
                while True:
                    chunk = r.read(256 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)
                    elapsed = time.monotonic() - started
                    self._set_update_progress(
                        downloaded=downloaded,
                        percent=(min(100.0, round(downloaded * 100 / total, 1))
                                 if total else 0),
                        speed_bps=(int(downloaded / elapsed)
                                   if elapsed > 0 else 0),
                    )
            self._set_update_progress(
                downloaded=downloaded, total=total or downloaded,
                percent=100, speed_bps=0, message="下载完成，正在校验…")
            updater_v133.verify_file(tmp_path, want_size, expected_sha256)
        except Exception as e:
            self._set_update_progress(percent=0, speed_bps=0,
                                      status="error", message=str(e))
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
            return {"success": False,
                    "message": f"更新下载失败：{e}。可改用浏览器手动下载替换"}
        self._set_update_progress(status="applying",
                                  message="校验通过，正在重启到新版本…")
        try:
            result = updater_v133.apply_update(exe_path, tmp_path)
        except Exception as e:
            self._set_update_progress(percent=0, speed_bps=0,
                                      status="error", message=str(e))
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
            return {"success": False,
                    "message": f"更新失败，已保持当前版本：{e}。"
                               "可改用浏览器手动下载替换"}
        self._set_update_progress(percent=100, status="applying",
                                  message="下载完成，正在重启到新版本…")

        def _exit_soon():
            time.sleep(0.8)
            try:
                for w in list(webview.windows):
                    try:
                        w.destroy()
                    except Exception:
                        pass
            finally:
                os._exit(0)

        threading.Thread(target=_exit_soon, daemon=True).start()
        return {"success": True, "mode": result.get("mode", "inplace"),
                "message": "更新已下载，软件将自动关闭并重启到新版本（data 配置不受影响）"}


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

    def open_search_verify(self, verify_url="", keyword=""):
        """搜索人机验证窗口（v1.3.4）：打开抖音网页搜索页，用户在窗口内
        完成滑块/验证后关掉窗口，本方法通知本地服务解除搜索冷却并返回，
        前端随即自动重试原搜索。与扫码登录共用 WebView 登录态（同一
        profile），另把已保存 Cookie 中可写部分注入页面兜底。"""
        url = _valid_verify_url(verify_url, keyword)
        self._verify_cancelled = False
        win = webview.create_window(
            "抖音搜索验证（完成验证后关闭此窗口）", url,
            width=1100, height=780, min_size=(900, 600))
        self._verify_window = win
        closed = threading.Event()
        try:
            win.events.closed += lambda: closed.set()
        except Exception:
            pass
        # 页面加载后注入已保存登录 Cookie（httpOnly 的写不进去，靠
        # WebView profile 里扫码登录留下的登录态；注入失败不阻断）
        def _inject():
            time.sleep(2.0)
            try:
                cfg = server.get_config()
                cookie = server.current_cookie(cfg)
            except Exception:
                cookie = ""
            js = _cookie_inject_js(cookie)
            if js:
                try:
                    win.evaluate_js(js)
                except Exception:
                    pass
        threading.Thread(target=_inject, daemon=True).start()
        deadline = time.time() + 300
        try:
            while time.time() < deadline:
                if self._verify_cancelled:
                    return {"success": False, "message": "已取消验证"}
                if closed.wait(0.5):
                    break
                # 窗口被用户关掉时 get_cookies 会抛错，作为关闭兜底信号
                try:
                    win.get_cookies()
                except Exception:
                    break
            else:
                return {"success": False,
                        "message": "验证超时（5 分钟），请重试"}
        finally:
            try:
                win.destroy()
            except Exception:
                pass
            self._verify_window = None
        if self._verify_cancelled:
            return {"success": False, "message": "已取消验证"}
        # 解除后端搜索冷却，前端自动重试
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{PORT}/api/app/search-verify-done",
                data=b"{}", headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=10).read()
        except Exception:
            pass
        return {"success": True,
                "message": "验证窗口已关闭，正在自动重试搜索"}

    def cancel_search_verify(self):
        self._verify_cancelled = True
        win = getattr(self, "_verify_window", None)
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass
        return {"success": True, "message": "已取消验证"}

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
    if getattr(sys, "frozen", False):
        # 清理上次内置更新的 .old/.new 残留（删不掉静默，下次再清）
        try:
            updater_v133.cleanup_leftovers(sys.executable)
        except Exception:
            pass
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
