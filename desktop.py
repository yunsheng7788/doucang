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

# pywebview 延迟导入：--selftest/--help 时不碰它。Windows 上导入
# webview 会牵连 winforms/pythonnet，在无头构建机上可能阻塞；
# 冒烟检查只需确认模块存在（find_spec，不执行导入）。
webview = None
_WEBVIEW_ERROR = None


def _load_webview():
    global webview, _WEBVIEW_ERROR
    if webview is not None:
        return webview
    try:
        import webview as _wv
        webview = _wv
        _WEBVIEW_ERROR = None
    except Exception as exc:  # 缺 pywebview 依赖（如 win-arm64）不裸崩
        webview = None
        _WEBVIEW_ERROR = exc
    return webview

import server
import updater_v133

PORT = None


def frontend_dist_dir():
    """前端 dist 目录（与 server.py 的 _STATIC_ROOT 口径一致）：
    打包版在 PyInstaller 临时解压目录 _MEIPASS/dist，源码版在
    本文件同目录 dist/。"""
    if getattr(sys, "frozen", False):
        root = getattr(sys, "_MEIPASS", os.path.dirname(
            os.path.abspath(sys.executable)))
    else:
        root = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(root, "dist")


def frontend_ready():
    """dist/index.html 是否存在。缺失时窗口只会显示 JSON 报错白屏，
    启动前先拦下来给人话提示。"""
    return os.path.isfile(os.path.join(frontend_dist_dir(), "index.html"))


def _fatal_message(title, message):
    """启动失败的人话提示：Windows 弹消息框，其它平台打到 stderr。
    打包版无控制台，只 print 用户什么都看不到。"""
    try:
        if sys.stderr is not None:
            print(f"{title}\n{message}", file=sys.stderr)
    except Exception:
        pass
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
        except Exception:
            pass


def _dist_missing_message():
    if getattr(sys, "frozen", False):
        return ("抖藏的界面文件缺失，无法启动。\n\n"
                "请到 GitHub Releases 重新下载完整的 DouCang.exe"
                "（或 DouCang-Setup.exe 安装包）替换当前文件，"
                "不要只拷贝单个 exe 的一部分。\n"
                "data 文件夹里的配置和登录状态不受影响。")
    return ("前端界面未构建（缺少 dist/index.html），无法启动。\n\n"
            "源码运行请先在 frontend/ 执行：\n"
            "npm ci --ignore-scripts && npm run build\n"
            "或直接到 GitHub Releases 下载打包好的 DouCang.exe。")


def _safe_print(text):
    """打包版 --noconsole 时 sys.stdout 为 None，print 会抛异常，
    PyInstaller 随即弹错误框等点击——无头构建机上永不退出
    （v1.4.0 Actions 冒烟卡死根因）。这里吞掉一切输出异常。"""
    try:
        if sys.stdout is not None:
            print(text, flush=True)
    except Exception:
        pass


def _webview_present():
    """只查 pywebview 是否打包进来了，不真正导入（导入会牵连
    winforms/pythonnet，无头环境可能阻塞）。"""
    mod = sys.modules.get("webview")
    if mod is not None:
        return hasattr(mod, "create_window") and hasattr(mod, "start")
    try:
        import importlib.util
        return importlib.util.find_spec("webview") is not None
    except Exception:
        return False


def run_selftest():
    """无头冒烟检查（构建流水线用）：不打开窗口、不导入 webview，
    全部通过返回 0。打包版无控制台时以退出码为准。"""
    checks = []

    def record(name, ok, detail=""):
        checks.append(bool(ok))
        _safe_print(f"{'PASS' if ok else 'FAIL'} {name}"
                    + (f" | {detail}" if detail else ""))

    try:
        record("python", True, sys.version.split()[0])
        record("webview 模块存在（未导入）", _webview_present())
        record("server 导入", hasattr(server, "Handler"))
        record("version", bool(getattr(server, "APP_VERSION", "")),
               "version=" + str(getattr(server, "APP_VERSION", "")))
        record("updater 导入",
               hasattr(updater_v133, "download_update")
               and hasattr(updater_v133, "apply_update"))
        record("前端 dist/index.html", frontend_ready(),
               frontend_dist_dir())
        record("更新镜像源已配置",
               len(updater_v133.MIRROR_PREFIXES) >= 2,
               ", ".join(label for label, _ in
                         updater_v133.MIRROR_PREFIXES))
    except Exception as exc:  # 冒烟绝不能抛异常弹框卡死流水线
        _safe_print(f"FAIL selftest 异常 | {exc!r}")
        return 1
    ok = all(checks)
    _safe_print(f"selftest: {sum(checks)}/{len(checks)} "
                + ("OK" if ok else "FAILED"))
    return 0 if ok else 1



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


_INJECT_SKIP_KEYS = {
    "UIFID", "UIFID_TEMP", "s_v_web_id", "ttwid", "msToken",
    "__ac_nonce", "__ac_signature", "__ac_referer",
    "bd_ticket_guard_client_data", "bd_ticket_guard_ree_public_key",
    "sessionid", "sessionid_ss", "sid_guard", "uid_tt", "uid_tt_ss",
}


def _cookie_inject_js(cookie_str, include_session=False):
    """把 Cookie 串组装成 document.cookie 注入脚本（纯函数可测）。
    v1.4.3：身份票据键不注入——旧值会覆盖 WebView 里刚刷新的
    UIFID/s_v_web_id/msToken，正是验证后仍被拦的嫌疑之一；
    登录态靠 WebView profile 本身。"""
    pairs = []
    for part in str(cookie_str or "").split(";"):
        part = part.strip()
        if "=" in part:
            name, value = part.split("=", 1)
            name = name.strip()
            skip = _INJECT_SKIP_KEYS - ({"sessionid", "sessionid_ss"}
                                        if include_session else set())
            if name and name not in skip and \
                    all(c.isalnum() or c in "_-" for c in name):
                pairs.append(f"{name}={value.strip()}")
    if not pairs:
        return ""
    lines = [
        "document.cookie = %s + '; domain=.douyin.com; path=/';"
        % json.dumps(pair) for pair in pairs]
    return "\n".join(lines)


def decide_close_action(cfg, quitting=False):
    """点窗口关闭时怎么办（纯函数可测）：返回 exit/tray/ask。
    已在退出流程（托盘退出/更新重启）直接 exit 不再弹窗；
    其余按配置 close_action（旧 tray_minimize 由 server 迁移）。"""
    if quitting:
        return "exit"
    return server.normalize_close_action(cfg)


class Api:
    """暴露给前端 window.pywebview.api 的桌面能力。"""

    def __init__(self):
        # main() 注入的关闭/退出处理（见 bind_close_handlers）；
        # 未注入（源码调试/测试）时 quit_app 退化为直接退出进程
        self._quit_handler = None
        self._minimize_handler = None
        self._stop_tray_handler = None
        self._close_prompt_done = None
        self._login_window = None
        self._login_cancelled = False
        self._verify_window = None
        self._verify_cancelled = False
        self._search_window = None
        self._search_window_ready = False
        self._update_progress = {
            "percent": 0, "downloaded": 0, "total": 0, "speed_bps": 0,
            "status": "idle", "message": "", "source_label": "",
        }

    def desktop_ping(self):
        """前端确认 pywebview api 已就绪且内置更新通道可用。"""
        return {"success": True, "desktop": True,
                "frozen": bool(getattr(sys, "frozen", False))}

    def bind_close_handlers(self, quit_handler=None, minimize_handler=None,
                            stop_tray_handler=None, prompt_done=None):
        """main() 注入窗口/托盘/后端清理逻辑（Api 本身不持有窗口）。"""
        self._quit_handler = quit_handler
        self._minimize_handler = minimize_handler
        self._stop_tray_handler = stop_tray_handler
        self._close_prompt_done = prompt_done

    def quit_app(self):
        """彻底退出：停托盘、销毁全部窗口（含隐藏搜索窗）、停后端、
        退出进程，不留托盘图标不留后台。强制更新弹窗的「退出软件」
        与托盘「退出」共用此路。延迟一拍执行，让本次 JS 调用先返回。"""
        def _run():
            time.sleep(0.2)
            if self._quit_handler is not None:
                self._quit_handler()
            else:
                os._exit(0)
        threading.Thread(target=_run, daemon=True).start()
        return {"success": True, "message": "正在退出…"}

    def minimize_to_tray(self):
        """隐藏主窗口到系统托盘；托盘不可用时返回失败原因，
        绝不把窗口藏到找不回来的地方。"""
        if self._minimize_handler is None:
            return {"success": False,
                    "message": "系统托盘不可用，无法最小化到托盘"}
        ok, detail = self._minimize_handler()
        return {"success": bool(ok), "message": detail or ""}

    def resolve_close_choice(self, action, remember=False):
        """关闭弹窗的选择回传：action=exit/tray/cancel。
        remember=True 时先把选择落盘（close_action，设置里可改）
        再执行，退出前落盘保证下次生效；cancel 只关弹窗不退出。"""
        action = str(action or "").strip().lower()
        if action not in ("exit", "tray", "cancel"):
            return {"success": False, "message": f"未知关闭选择：{action}"}
        if self._close_prompt_done is not None:
            try:
                self._close_prompt_done()
            except Exception:
                pass
        if action == "cancel":
            return {"success": True, "message": "已取消关闭"}
        if remember:
            try:
                server.save_app_config({"close_action": action})
            except Exception as exc:
                return {"success": False,
                        "message": f"保存关闭选择失败：{exc}"}
        if action == "tray":
            return self.minimize_to_tray()
        return self.quit_app()

    def get_update_progress(self):
        """更新进度：percent/downloaded/total/speed_bps/status/message/
        source_label（当前下载源名称，如「国内镜像 gh-proxy.com」，
        供前端显示正在从哪个源下载）。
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
                                  expected_sha256="", target_version=""):
        """内置更新（v1.3.3 重做，无 bat、无黑窗口；v1.4.0 多源
        断点续传）：updater_v133.download_update 自动在国内镜像与
        GitHub 直连间切换、断线 Range 续传重试、SHA256 校验兜底，
        进度含 source_label 当前下载源。下载校验通过后进程内静默
        替换并拉起新版，本进程延迟退出；改名被锁定时 updater 自动
        fallback 隐藏 PowerShell helper 等本进程退出后替换。
        data 配置不动。下载失败保留 .part 供下次续传、不退出。
        expected_size/expected_sha256 可选，来自版本接口。"""
        if not getattr(sys, "frozen", False):
            return {"success": False,
                    "message": "当前不是打包版 exe，无法内置更新；请用打包版 DouCang.exe 再点更新"}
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
            "message": "正在下载更新…", "source_label": "",
        }
        try:
            result_dl = updater_v133.download_update(
                url, tmp_path, expected_size=want_size,
                expected_sha256=expected_sha256,
                progress=lambda p: self._set_update_progress(
                    percent=p["percent"], downloaded=p["downloaded"],
                    total=p["total"], speed_bps=p["speed_bps"],
                    status="downloading", message=p["message"],
                    source_label=p["source_label"]),
                # 运行时动态取 urlopen，便于测试桩替换
                opener=lambda req, timeout=30:
                    urllib.request.urlopen(req, timeout=timeout),
            )
            self._set_update_progress(
                downloaded=result_dl["downloaded"],
                total=result_dl["total"] or result_dl["downloaded"],
                percent=100, speed_bps=0,
                source_label=result_dl["source_label"],
                message="下载完成，正在校验…")
        except Exception as e:
            self._set_update_progress(percent=0, speed_bps=0,
                                      status="error", message=str(e))
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
            # .part 有意保留：再次点更新会断点续传，不从头下
            return {"success": False,
                    "message": f"更新下载失败：{e}。已保留断点，再次点更新会续传重试"}
        self._set_update_progress(status="applying",
                                  message="校验通过，正在自检新版本…")
        ok, detail = updater_v133.preflight_new_exe(tmp_path, target_version=target_version)
        if not ok:
            self._set_update_progress(percent=0, speed_bps=0,
                                      status="error", message=detail)
            updater_v133.record_update_attempt(
                os.path.dirname(exe_path), target_version, "preflight_failed", detail)
            return {"success": False,
                    "message": f"更新已取消：{detail}。当前版本不受影响，可再次点更新重试"}
        updater_v133.record_update_attempt(
            os.path.dirname(exe_path), target_version, "applying", detail)
        self._set_update_progress(status="applying",
                                  message="自检通过，正在重启到新版本…")
        try:
            # v1.4.8: 优先进程内替换（可观测、失败回滚报错），
            # helper 仅作改名被锁时 fallback；新版单实例锁会等旧版退出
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
                               "可再次点更新重试"}
        self._set_update_progress(percent=100, status="applying",
                                  message="下载完成，正在重启到新版本…")

        def _exit_soon():
            time.sleep(0.8)
            try:
                if self._stop_tray_handler is not None:
                    self._stop_tray_handler()
                for w in list(webview.windows):
                    try:
                        w.destroy()
                    except Exception:
                        pass
                # 等 WebView2 子进程释放 PyInstaller 临时解压目录，
                # 避免旧进程退出时删不掉 _MEI 目录弹 Warning
                time.sleep(1.2)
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
        harvested = {}
        try:
            while time.time() < deadline:
                if self._verify_cancelled:
                    return {"success": False, "message": "已取消验证"}
                if closed.wait(0.5):
                    break
                # 持续收获验证窗口 Cookie：验证通过后抖音刷新
                # UIFID/s_v_web_id 等身份票据，关窗后 get_cookies
                # 就读不到了，必须在窗口活着时滚动保存最新一份，
                # 回写后端合并，否则后端旧 Cookie 重试仍被拦。
                try:
                    for c in win.get_cookies() or []:
                        for name, morsel in c.items():
                            harvested[name] = morsel.value
                except Exception:
                    continue  # 页面跳转期读不到是常态，不能就此放弃收获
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
        # 把收获的 Cookie 回写后端合并 + 解除冷却，前端自动重试；
        # 回写诊断（收获/更新键名，脱敏）透传前端显示
        diag = f"收获{len(harvested)}键"
        try:
            cookie_str = "; ".join(
                f"{k}={v}" for k, v in harvested.items() if v)
            req = urllib.request.Request(
                f"http://127.0.0.1:{PORT}/api/app/search-verify-done",
                data=json.dumps({"cookie": cookie_str}).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as r:
                resp = json.loads(r.read().decode("utf-8", "ignore"))
            diag = resp.get("verify_diag") or diag
        except Exception:
            pass
        return {"success": True,
                "message": f"验证窗口已关闭，正在自动重试搜索（{diag}）"}

    def _native_cookie_names(self, win):
        """原生 get_cookies 能看到 HttpOnly 的 sessionid；
        document.cookie 看不到（v1.4.4 诊断 hasSession=false
        是假阴性，不能据此判断未登录）。只返回键名不回传值。"""
        names = set()
        try:
            for c in win.get_cookies() or []:
                for name in c.keys():
                    names.add(name)
        except Exception:
            pass
        return names

    def _page_state(self, win):
        try:
            raw = win.evaluate_js(
                "JSON.stringify({href: location.href,"
                " ready: document.readyState, title: document.title,"
                " bodyLen: document.body ? document.body.innerText.length : 0,"
                " secsdk: !!(window.byted_acrawler || window.secsdk ||"
                " document.querySelector('script[src*=\"secsdk\"],script[src*=\"bdms\"]'))})")
            return json.loads(raw) if isinstance(raw, str) else {}
        except Exception:
            return {}

    def _wait_page_ready(self, win, timeout=25):
        """等页面可用再 fetch（v1.4.11：Gao 实测 ready=complete、
        bodyLen 数千但 title 恒空，旧判定等满 15 秒必超时。
        改为不等 title：ready 完成/交互且 (secsdk 存在或正文已渲染)
        即就绪；无 secsdk 信号时正文渲染后最多再宽限 3 秒装签名钩子，
        绝不因 title 空卡死。"""
        deadline = time.time() + timeout
        state = {}
        body_since = None
        while time.time() < deadline:
            state = self._page_state(win)
            ready = state.get("ready") in ("complete", "interactive")
            body = int(state.get("bodyLen") or 0)
            if ready and (state.get("secsdk") or state.get("title")):
                time.sleep(0.5)
                return True, self._page_state(win) or state
            if ready and body > 200:
                if body_since is None:
                    body_since = time.time()
                elif time.time() - body_since >= 3:
                    return True, state
            time.sleep(0.5)
        return False, state

    def _ensure_search_window(self, keyword="", force_reload=False):
        """复用隐藏搜索窗口（v1.4.5 重做就绪判定）：
        profile 已有 sessionid（原生 Cookie 判定）就不注入不刷新，
        直接等页面就绪；没有才 JS 注入后刷新并等加载完成。"""
        if self._search_window is not None and self._search_window_ready \
                and not force_reload:
            win = self._search_window
            ok, state = self._wait_page_ready(win, timeout=10)
            if ok:
                names = self._native_cookie_names(win)
                return win, (f"复用窗口 原生sessionid="
                             f"{'有' if 'sessionid' in names else '无'} "
                             f"页面={json.dumps(state, ensure_ascii=False)}")
            force_reload = True
        import urllib.parse as _up
        kw = _up.quote(str(keyword or "抖音"))
        win = self._search_window
        if win is None:
            win = webview.create_window(
                "抖藏搜索通道",
                f"https://www.douyin.com/search/{kw}?type=general",
                width=1100, height=780, hidden=True)
            self._search_window = win
            ok, state = self._wait_page_ready(win, timeout=15)
            if not ok:
                return None, (f"搜索窗口页面加载未就绪15秒 "
                              f"页面={json.dumps(state, ensure_ascii=False)}")
        names = self._native_cookie_names(win)
        injected = False
        if "sessionid" not in names or force_reload:
            try:
                cfg = server.get_config()
                cookie = server.current_cookie(cfg)
            except Exception:
                cookie = ""
            js = _cookie_inject_js(cookie, include_session=True)
            if js:
                try:
                    win.evaluate_js(js)
                    injected = True
                except Exception:
                    pass
            try:
                win.evaluate_js("location.reload(); 'reloading'")
            except Exception:
                pass
            ok, state = self._wait_page_ready(win, timeout=15)
            if not ok:
                self._search_window_ready = False
                return None, (f"注入后刷新页面未就绪15秒 注入="
                              f"{'有' if injected else '无Cookie'} "
                              f"页面={json.dumps(state, ensure_ascii=False)}")
            names = self._native_cookie_names(win)
        else:
            ok, state = self._wait_page_ready(win, timeout=15)
            if not ok:
                self._search_window_ready = False
                return None, (f"搜索窗口页面未就绪 "
                              f"页面={json.dumps(state, ensure_ascii=False)}")
        self._search_window_ready = True
        return win, (f"注入={'有' if injected else '免注入(profile已有)'} "
                     f"原生sessionid={'有' if 'sessionid' in names else '无'} "
                     f"页面={json.dumps(state, ensure_ascii=False)}")

    def _webview_fetch_once(self, win, path, params, timeout=15):
        """单次同源 fetch：JS 侧 AbortController 限时，挂死也能
        返回错误而不是等满轮询。返回 (data|None, 错误说明)。"""
        import urllib.parse as _up
        query = _up.urlencode(params or {})
        js = (
            "window.__dc_search = null;"
            "(() => { const ctl = new AbortController();"
            f" setTimeout(() => ctl.abort(), {int(timeout * 1000)});"
            " fetch(%s, {credentials: 'include', signal: ctl.signal,"
            " headers: {'Accept': 'application/json'}})"
            ".then(r => r.text())"
            ".then(t => { window.__dc_search = t; })"
            ".catch(e => { window.__dc_search = "
            "JSON.stringify({__dc_error: String(e)}); }); })();"
            "'started'" % json.dumps(f"{path}?{query}"))
        win.evaluate_js(js)
        deadline = time.time() + timeout + 5
        while time.time() < deadline:
            time.sleep(0.4)
            try:
                raw = win.evaluate_js("window.__dc_search")
            except Exception:
                continue
            if raw:
                try:
                    data = json.loads(raw)
                except Exception:
                    return None, "同源fetch返回非JSON"
                if isinstance(data, dict) and "__dc_error" in data:
                    return None, f"同源fetch异常 {data['__dc_error']}"
                return data, ""
        return None, f"同源fetch超时{timeout}秒"

    def search_via_webview(self, path, params, keyword=""):
        """WebView 同源 fetch 搜索（v1.4.5）：等页面就绪后 fetch，
        失败强制刷新窗口重试一次；诊断保留原生 sessionid 有无+
        页面状态。失败返回 {'__dc_diag': 原因}。"""
        if webview is None:
            return {"__dc_diag": "pywebview 不可用"}
        errors = []
        for attempt in range(2):
            try:
                win, diag = self._ensure_search_window(
                    keyword, force_reload=bool(attempt))
                if win is None:
                    errors.append(diag)
                    continue
                data, err = self._webview_fetch_once(win, path, params)
                if data is None:
                    errors.append(f"{err}（{diag}）")
                    self._search_window_ready = False
                    continue
                if isinstance(data, dict):
                    data["__dc_diag"] = diag
                try:
                    jar = {}
                    for c in win.get_cookies() or []:
                        for name, morsel in c.items():
                            jar[name] = morsel.value
                    if jar:
                        server.merge_verify_cookies(
                            "; ".join(f"{k}={v}" for k, v in jar.items() if v))
                except Exception:
                    pass
                return data
            except Exception as e:
                errors.append(f"同源通道异常 {type(e).__name__}: {e}")
                self._search_window = None
                self._search_window_ready = False
        return {"__dc_diag": "；重试后仍失败：".join(errors)
                if len(errors) > 1 else (errors[0] if errors else "同源失败")}

    def prewarm_search_window(self):
        """v1.4.10 预热：建/复用已登录同源窗口并等就绪，不发搜索。"""
        if webview is None:
            return "pywebview 不可用"
        win, diag = self._ensure_search_window("抖音")
        return diag if win is not None else f"预热失败 {diag}"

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


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--help" in argv or "-h" in argv:
        _safe_print("抖藏 DouCang 桌面版\n"
              "  （无参数）  启动桌面窗口\n"
              "  --selftest  无头冒烟检查（导入/界面文件/更新源），"
              "不打开窗口，全部通过退出码为 0\n"
              "  --help      显示本说明")
        return 0
    if "--selftest" in argv:
        code = run_selftest()
        if getattr(sys, "frozen", False):
            # 打包版强制秒退：不等任何后台线程/CLR 清理，
            # 避免无头构建机上进程不退出卡死流水线
            os._exit(code)
        return code
    # v1.4.7 单实例锁：重复启动直接退出，已有窗口继续用；更新交接时
    # 旧进程退出释放锁，新版才能起，避免两个 DouCang.exe 并存抢端口
    if os.name=="nt":
        try:
            import ctypes
            for _try in range(40):  # 更新交接等旧进程退净释放锁
                _mutex=ctypes.windll.kernel32.CreateMutexW(None,False,"DouCangSingleInstance")
                if ctypes.windll.kernel32.GetLastError()!=183: break
                ctypes.windll.kernel32.CloseHandle(_mutex); time.sleep(0.5)
            else:
                return 0
        except Exception: pass
    # v1.4.8: 上次更新 helper 失败要有提示，不再闪退无反应
    if getattr(sys, "frozen", False):
        try:
            _rp = os.path.join(os.path.dirname(os.path.abspath(sys.executable)),
                               "data", "update-result.json")
            with open(_rp, encoding="utf-8-sig") as _f:
                _res = json.load(_f)
            os.remove(_rp)
            if not _res.get("done"):
                _fatal_message("抖藏更新未完成",
                    "上次内置更新替换失败，已继续使用当前版本。\n"
                    f"原因：{_res.get('error') or '未知'}\n"
                    "可在设置里再次点更新重试；仍失败把这句原因发维护者。")
        except Exception:
            pass
    os.environ["DOUCANG_DESKTOP"] = "1"
    _load_webview()
    if webview is None:
        _fatal_message(
            "抖藏 DouCang 启动失败",
            "缺少窗口组件（pywebview），无法打开界面。\n\n"
            "请到 GitHub Releases 重新下载与你的电脑匹配的 "
            "DouCang.exe（或 DouCang-Setup.exe 安装包）；"
            "ARM 架构的 Windows 电脑请确认系统已开启 x64 应用兼容，"
            "并安装 Microsoft Edge WebView2 运行时后重试。\n\n"
            f"技术细节：{_WEBVIEW_ERROR}")
        return 2
    if not frontend_ready():
        # dist 缺失时窗口里只会是 JSON 报错白屏，启动前拦下给人话提示
        _fatal_message("抖藏 DouCang 启动失败", _dist_missing_message())
        return 2
    if getattr(sys, "frozen", False):
        # 清理上次内置更新的 .old/.new 残留（删不掉静默，下次再清）；
        # .part 续传文件保留 7 天供断点续传
        try:
            updater_v133.cleanup_leftovers(sys.executable)
        except Exception:
            pass
        # 后台清理历次退出没删掉的过期 _MEI 临时目录，不拖慢启动
        threading.Thread(
            target=lambda: updater_v133.cleanup_leftovers_retry(sys.executable), daemon=True).start()
        threading.Thread(
            target=lambda: updater_v133.cleanup_stale_mei_dirs(
                current_mei=getattr(sys, "_MEIPASS", None)),
            daemon=True).start()
    # v1.4.7 更新交接：旧版进程可能还没退净占着 8788，新版先等它退出
    # 再绑同端口，避免窗口连到旧后端显示旧版本/抢 profile 闪退。
    for _ in range(40):
        try:
            with urllib.request.urlopen("http://127.0.0.1:8788/api/health", timeout=1) as r:
                h=json.loads(r.read().decode("utf-8","ignore"))
            if str(h.get("version"))==str(server.APP_VERSION): break
            time.sleep(0.5)
        except Exception:
            break
    global PORT
    httpd = None
    for candidate in range(8788, 8799):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", candidate),
                                        server.Handler)
            PORT = candidate
            break
        except OSError:
            continue
    if httpd is None:
        _fatal_message("抖藏 DouCang 启动失败",
                       "8788-8798 端口都被占用，"
                       "请关掉已在运行的抖藏后重试。")
        return 2
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    api = Api()
    server.register_webview_search(api.search_via_webview, prewarm=api.prewarm_search_window)
    threading.Thread(target=lambda: (time.sleep(3), server.prewarm_webview_search()), daemon=True).start()  # v1.4.10 启动预热同源搜索窗
    _win = webview.create_window("抖藏 DouCang", f"http://127.0.0.1:{PORT}",
                          width=1180, height=800, min_size=(900, 600),
                          js_api=api)
    # 关闭选择：ask 弹窗选退出/最小化到托盘（可记住，设置可改），
    # exit 直接退出清干净，tray 最小化到托盘。旧 tray_minimize
    # 配置由 server.normalize_close_action 迁移。
    _state = {"quitting": False, "icon": None, "tray_ready": False,
              "prompting": False}
    def _stop_tray():
        _state["tray_ready"] = False
        icon = _state.get("icon")
        if icon is not None:
            try: icon.stop()
            except Exception: pass
    def _force_quit():
        """退出清所有：停托盘、销毁全部窗口（含隐藏搜索/登录窗，
        否则 webview.start 不返回、进程残留）、停后端、退出进程，
        任务管理器不留进程、右下角不留托盘图标。"""
        if _state["quitting"]:
            return
        _state["quitting"] = True
        _stop_tray()
        try:
            for w in list(webview.windows):
                try: w.destroy()
                except Exception: pass
        except Exception: pass
        def _finish():
            try: httpd.shutdown()
            except Exception: pass
            # 等 WebView2 子进程随窗口销毁退出，再退主进程
            time.sleep(0.4)
            os._exit(0)
        threading.Thread(target=_finish, daemon=True).start()
        # httpd.shutdown 万一挂住也不能留后台：兜底强退
        threading.Timer(3.0, lambda: os._exit(0)).start()
    def _tray_quit(icon=None, item=None):
        _force_quit()
    def _minimize_to_tray():
        # 托盘还没起好就等一小会；始终不可用则报原因不藏窗口
        for _ in range(30):
            if _state["tray_ready"]:
                break
            time.sleep(0.1)
        if not _state["tray_ready"]:
            return False, "系统托盘不可用（托盘组件未启动），无法最小化到托盘，请选择退出软件"
        try:
            _win.hide()
            return True, "已最小化到托盘，点托盘图标可恢复窗口"
        except Exception as exc:
            return False, f"最小化到托盘失败：{exc}"
    def _prompt_close_choice():
        """通知前端弹关闭选择框。前端没就绪（启动中/页面异常）
        重试数秒，仍不行直接退出，绝不让窗口关不掉。"""
        if _state["prompting"] or _state["quitting"]:
            return
        _state["prompting"] = True
        def _dispatch():
            js = ("window.__doucangCloseReady"
                  " ? (window.dispatchEvent(new CustomEvent("
                  "'doucang-close-request')), 'ok') : 'not-ready'")
            for _ in range(20):
                if _state["quitting"] or not _state["prompting"]:
                    return
                try:
                    if _win.evaluate_js(js) == "ok":
                        return
                except Exception:
                    pass
                time.sleep(0.5)
            _state["prompting"] = False
            _force_quit()  # 前端无响应：退出清干净，不留关不掉的窗口
        threading.Thread(target=_dispatch, daemon=True).start()
    def _on_closing():
        try:
            action = decide_close_action(server.get_config(),
                                         quitting=_state["quitting"])
        except Exception:
            action = "ask"
        if action == "tray":
            threading.Thread(target=lambda: (
                _minimize_to_tray()[0] or _prompt_close_choice()),
                daemon=True).start()
            return False  # 取消关闭，最小化到托盘
        if action == "exit":
            threading.Thread(target=_force_quit, daemon=True).start()
            return False  # 由 _force_quit 销毁全部窗口后退出
        _prompt_close_choice()
        return False  # 取消关闭，等用户在弹窗里选
    try: _win.events.closing += _on_closing
    except Exception: pass
    api.bind_close_handlers(
        quit_handler=_force_quit,
        minimize_handler=_minimize_to_tray,
        stop_tray_handler=_stop_tray,
        prompt_done=lambda: _state.update(prompting=False))
    def _tray_thread():
        try:
            import pystray
            from PIL import Image
            _img = Image.open(os.path.join(getattr(sys,"_MEIPASS",os.path.dirname(os.path.abspath(__file__))),"assets","icon.png"))
            def _show(icon=None,item=None):
                try: _win.show(); _win.restore()
                except Exception: pass
            _icon = pystray.Icon("DouCang", _img, "抖藏 DouCang",
                menu=pystray.Menu(pystray.MenuItem("显示窗口",_show,default=True),
                                  pystray.MenuItem("退出",_tray_quit)))
            _state["icon"] = _icon
            _state["tray_ready"] = True
            _icon.run()
        except Exception:
            _state["tray_ready"] = False
    threading.Thread(target=_tray_thread, daemon=True).start()
    # 图标随打包内嵌在 _MEIPASS/assets（--add-data），源码版在同目录
    icon_root = getattr(sys, "_MEIPASS", None) or os.path.dirname(
        os.path.abspath(__file__))
    icon = os.path.join(icon_root, "assets", "icon.ico")
    # v1.4.4：持久化 WebView profile（默认 private_mode 每次启动
    # 登录态清零，搜索/验证窗口变匿名必然 2483）；存 data/ 下
    storage = os.path.join(os.path.dirname(os.path.abspath(__file__))
                           if not getattr(sys, "frozen", False)
                           else os.path.dirname(os.path.abspath(sys.executable)),
                           "data", "webview-profile")
    try:
        os.makedirs(storage, exist_ok=True)
    except Exception:
        storage = None
    try:
        webview.start(icon=icon if os.path.exists(icon) else None,
                      private_mode=False, storage_path=storage)
    except TypeError:
        try:
            webview.start(private_mode=False, storage_path=storage)
        except TypeError:
            webview.start()
    # 关闭清干净：停托盘、停后端、退出进程，任务管理器不留进程
    _stop_tray()
    try: httpd.shutdown()
    except Exception: pass
    os._exit(0)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        # v1.4.6 启动崩溃留痕+人话提示，不再无声闪退
        import traceback
        tb = traceback.format_exc()
        try:
            base = os.path.dirname(os.path.abspath(
                sys.executable if getattr(sys, "frozen", False) else __file__))
            os.makedirs(os.path.join(base, "data"), exist_ok=True)
            with open(os.path.join(base, "data", "startup-error.log"),
                      "a", encoding="utf-8") as fh:
                fh.write(tb + "\n")
        except Exception:
            pass
        _fatal_message("抖藏 DouCang 启动失败",
                       "启动时出错，详情已写入 data/startup-error.log，"
                       "把该文件发给维护者即可定位。\n\n" + tb[-800:])
        sys.exit(2)
