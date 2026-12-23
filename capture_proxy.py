#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抖藏内置语音条抓包代理。

手机连同一 WiFi、WiFi 代理指向本机后，抖音 App 的评论接口流量经过这里；
对抖音相关域名做 MITM 解密，扫描响应里的 comment_audio 原声地址并自动下载。
其余域名只做 CONNECT 盲隧道转发，不解密、不记录内容。
仅用于抓取自己设备的流量。CA 私钥只保存在本机 config 目录。
"""
import gzip, hashlib, io, json, os, re, socket, socketserver, ssl, threading, time
import urllib.request, urllib.parse
from pathlib import Path

# 只解密这些后缀的域名（抖音/字节系接口），其余一律盲转发
MITM_SUFFIXES = (
    "douyin.com", "snssdk.com", "amemv.com", "bytedance.com",
    "byteimg.com", "douyinpic.com", "douyinvod.com", "zjcdn.com",
    "pstatp.com", "ixigua.com", "bytecdn.cn", "bytedance.net",
    "douyinstatic.com", "bytegoofy.com",
)
AUDIO_EXTS = (".mp3", ".m4a", ".aac", ".wav", ".ogg", ".opus", ".amr")
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148")


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "127.0.0.1"


class CertAuthority:
    """自签 CA + 按域名签发服务器证书（cryptography）。"""

    def __init__(self, cert_dir: Path):
        self.dir = Path(cert_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.ca_cert_file = self.dir / "doucang-ca.pem"
        self.ca_key_file = self.dir / "doucang-ca-key.pem"
        self._cache = {}
        self._lock = threading.Lock()
        self._load_or_create()

    def _load_or_create(self):
        from cryptography import x509
        from cryptography.x509.oid import NameOID
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        import datetime
        if self.ca_cert_file.exists() and self.ca_key_file.exists():
            self.ca_cert = x509.load_pem_x509_certificate(self.ca_cert_file.read_bytes())
            self.ca_key = serialization.load_pem_private_key(
                self.ca_key_file.read_bytes(), password=None)
            return
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, "DouCang Capture CA"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "DouCang"),
        ])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder()
                .subject_name(name).issuer_name(name)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=3650))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(x509.KeyUsage(
                    digital_signature=True, content_commitment=False,
                    key_encipherment=False, data_encipherment=False,
                    key_agreement=False, key_cert_sign=True, crl_sign=True,
                    encipher_only=False, decipher_only=False), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                               critical=False)
                .sign(key, hashes.SHA256()))
        self.ca_cert, self.ca_key = cert, key
        self.ca_cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        self.ca_key_file.write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
        try:
            os.chmod(self.ca_key_file, 0o600)
        except Exception:
            pass

    def ca_pem(self) -> bytes:
        return self.ca_cert_file.read_bytes()

    def server_context(self, host: str) -> ssl.SSLContext:
        with self._lock:
            if host in self._cache:
                return self._cache[host]
            from cryptography import x509
            from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import rsa
            import datetime, ipaddress
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            try:
                san = x509.IPAddress(ipaddress.ip_address(host))
            except ValueError:
                san = x509.DNSName(host)
            now = datetime.datetime.now(datetime.timezone.utc)
            cert = (x509.CertificateBuilder()
                    .subject_name(x509.Name(
                        [x509.NameAttribute(NameOID.COMMON_NAME, host)]))
                    .issuer_name(self.ca_cert.subject)
                    .public_key(key.public_key())
                    .serial_number(x509.random_serial_number())
                    .not_valid_before(now - datetime.timedelta(days=1))
                    .not_valid_after(now + datetime.timedelta(days=825))
                    .add_extension(x509.SubjectAlternativeName([san]), critical=False)
                    .add_extension(x509.ExtendedKeyUsage(
                        [ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                    .add_extension(x509.BasicConstraints(ca=False, path_length=None),
                                   critical=True)
                    .sign(self.ca_key, hashes.SHA256()))
            cert_pem = cert.public_bytes(serialization.Encoding.PEM)
            key_pem = key.private_bytes(serialization.Encoding.PEM,
                                        serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption())
            tmp = self.dir / f".host-{hashlib.md5(host.encode()).hexdigest()}.pem"
            tmp.write_bytes(cert_pem + key_pem)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(str(tmp))
            try:
                tmp.unlink()
            except Exception:
                pass
            if len(self._cache) > 200:
                self._cache.clear()
            self._cache[host] = ctx
            return ctx


def _unescape(text: str) -> str:
    return (text.replace("\\/", "/").replace("\\u0026", "&")
            .replace("\\u003d", "=").replace("&amp;", "&"))


def extract_audio_entries(body: bytes):
    """从响应体提取语音条条目 [{url, backup_url, author, duration, cid}]。"""
    entries, seen = [], set()

    def add(url, backup="", author="", duration=0, cid=""):
        url = _unescape(str(url or "")).strip()
        if not url.startswith("http") or url in seen:
            return
        seen.add(url)
        entries.append({"url": url, "backup_url": _unescape(str(backup or "")),
                        "author": author or "", "duration": duration or 0,
                        "cid": str(cid or "")})

    text = None
    for enc in ("utf-8", "gbk"):
        try:
            text = body.decode(enc)
            break
        except Exception:
            continue
    if text is None:
        text = body.decode("utf-8", "ignore")

    # 1) JSON 结构化解析：找 comment_audio（含作者/时长）
    try:
        data = json.loads(text)
    except Exception:
        data = None
    if data is not None:
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                ca = node.get("comment_audio")
                if isinstance(ca, dict):
                    content = ca.get("content")
                    if isinstance(content, str):
                        try:
                            content = json.loads(content)
                        except Exception:
                            content = {}
                    if isinstance(content, dict):
                        for item in (content.get("video_list") or
                                     content.get("audio_list") or []):
                            if isinstance(item, dict):
                                author = ((node.get("user") or {}).get("nickname")
                                          if isinstance(node.get("user"), dict) else "")
                                dur = (ca.get("duration") or item.get("duration")
                                       or content.get("duration") or 0)
                                add(item.get("main_url") or item.get("url"),
                                    item.get("backup_url"), author, dur,
                                    node.get("cid") or node.get("comment_id"))
                stack.extend(node.values())
            elif isinstance(node, list):
                stack.extend(node)

    # 2) 正则兜底：main_url / backup_url 对（comment_audio 附近或音频扩展名）
    if "main_url" in text or "comment_audio" in text:
        flat = _unescape(text)
        for m in re.finditer(r'"main_url"\s*:\s*"(https?://[^"]+)"', flat):
            tail = flat[m.end():m.end() + 600]
            bm = re.search(r'"backup_url"\s*:\s*"(https?://[^"]+)"', tail)
            add(m.group(1), bm.group(1) if bm else "")
    return entries


class CaptureManager:
    def __init__(self, root: Path, download_dir_fn):
        self.root = Path(root)
        self.download_dir_fn = download_dir_fn
        self.ca = None
        self.server = None
        self.thread = None
        self.port = 8899
        self.mitm = True
        self.started_at = 0
        self.lock = threading.Lock()
        self.hosts = {}          # host -> {count, mitm_ok, locked, last}
        self.audios = []         # 已提取条目（含文件路径/状态）
        self.seen_urls = set()
        self.error = ""
        # 一键向导状态
        self.auto_stop = True
        self.auto_stopped = False
        self.phone_ip = ""
        self.phone_connected_at = 0
        self.cert_downloaded_at = 0
        self.last_traffic_at = 0
        self.last_audio_at = 0
        self._watcher = None

    # ---------- 状态 ----------
    def status(self):
        with self.lock:
            hosts = sorted(self.hosts.items(),
                           key=lambda kv: -kv[1]["last"])[:30]
            return {
                "running": self.server is not None,
                "port": self.port, "mitm": self.mitm,
                "lan_ip": lan_ip(),
                "cert_url": f"http://{lan_ip()}:{self.port}/cert",
                "started_at": self.started_at,
                "error": self.error,
                "hosts": [{"host": h, **v} for h, v in hosts],
                "locked_hosts": [h for h, v in hosts if v.get("locked")],
                "audios": list(reversed(self.audios[-100:])),
                "audio_count": len(self.audios),
                "wizard": self._wizard_locked(),
            }

    def _wizard_locked(self):
        """一键向导五步状态（调用方需持锁或接受近似值）。"""
        now = int(time.time())
        running = self.server is not None
        cert_trusted = any(v.get("mitm_ok") for v in self.hosts.values())
        douyin_seen = any(
            any(h == suf or h.endswith("." + suf) for suf in MITM_SUFFIXES)
            for h in self.hosts)
        done = sum(1 for a in self.audios if a.get("status") == "done")
        steps = [
            {"key": "started", "label": "抓包已启动（后台自动）",
             "done": running or self.auto_stopped},
            {"key": "phone", "label": "手机已连接",
             "done": bool(self.phone_connected_at)},
            {"key": "cert", "label": "证书已信任（解密成功）",
             "done": cert_trusted},
            {"key": "douyin", "label": "已捕获抖音流量",
             "done": douyin_seen},
            {"key": "audio", "label": f"已提取 {done} 条语音条原声",
             "done": done > 0},
        ]
        hint = ""
        if self.auto_stopped:
            hint = "已自动停止抓包，可以把手机 WiFi 代理改回关闭了。"
        elif running and not self.phone_connected_at and \
                now - self.started_at > 90:
            hint = ("超过 90 秒还没等到手机流量：确认手机和电脑同一 WiFi、"
                    "WiFi 代理已填上方 IP:端口、Windows 防火墙已允许专用网络。")
        elif running and self.phone_connected_at and not cert_trusted and \
                any(v.get("locked") for v in self.hosts.values()):
            hint = ("手机已连上但解密失败：先扫码装证书并开启完全信任；"
                    "若已信任仍失败，说明抖音 App 证书锁定，需走安卓模拟器路线。")
        elif running and cert_trusted and not douyin_seen:
            hint = "证书已信任，打开抖音 App 进带语音条的评论区播放即可。"
        return {
            "steps": steps, "hint": hint,
            "phone_ip": self.phone_ip,
            "cert_downloaded": bool(self.cert_downloaded_at),
            "auto_stop": self.auto_stop,
            "auto_stopped": self.auto_stopped,
            "last_traffic_at": self.last_traffic_at,
        }

    def note_client(self, ip):
        if not ip or ip in ("127.0.0.1", "::1"):
            return
        with self.lock:
            self.phone_ip = ip
            if not self.phone_connected_at:
                self.phone_connected_at = int(time.time())
            self.last_traffic_at = int(time.time())

    def note_cert_download(self):
        with self.lock:
            self.cert_downloaded_at = int(time.time())

    def note_host(self, host, mitm_ok=None, locked=False):
        with self.lock:
            h = self.hosts.setdefault(
                host, {"count": 0, "mitm_ok": False, "locked": False, "last": 0})
            h["count"] += 1
            h["last"] = int(time.time())
            if mitm_ok:
                h["mitm_ok"] = True
                h["locked"] = False
            if locked and not h["mitm_ok"]:
                h["locked"] = True
            self.last_traffic_at = int(time.time())

    # ---------- 启停 ----------
    def start(self, port=8899, mitm=True, auto_port=False, auto_stop=True):
        if self.server is not None:
            return self.status()
        self.port = int(port or 8899)
        self.mitm = bool(mitm)
        self.auto_stop = bool(auto_stop)
        self.auto_stopped = False
        self.phone_connected_at = 0
        self.cert_downloaded_at = 0
        self.last_traffic_at = 0
        self.error = ""
        if self.mitm and self.ca is None:
            try:
                self.ca = CertAuthority(self.root / "capture-ca")
            except ImportError:
                raise ValueError(
                    "缺少 cryptography 组件，无法生成证书。请更新到最新版 exe，"
                    "或先关掉「解密 HTTPS」只记录域名")
        manager = self

        class Handler(_ProxyHandler):
            pass
        Handler.manager = manager

        class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
            daemon_threads = True
            allow_reuse_address = True
        last_err = None
        candidates = [self.port + i for i in range(20)] if auto_port else [self.port]
        for cand in candidates:
            try:
                self.server = Server(("0.0.0.0", cand), Handler)
                self.port = cand
                break
            except OSError as e:
                last_err = e
                self.server = None
        if self.server is None:
            raise ValueError(f"端口 {candidates[0]} 启动失败（可能被占用）：{last_err}")
        self.started_at = int(time.time())
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.3}, daemon=True)
        self.thread.start()
        if self.auto_stop:
            self._watcher = threading.Thread(target=self._auto_stop_watch,
                                             daemon=True)
            self._watcher.start()
        return self.status()

    def _auto_stop_watch(self):
        """捕获到语音条且 60 秒无新流量 -> 自动停止抓包。"""
        while self.server is not None:
            time.sleep(5)
            with self.lock:
                done = any(a.get("status") == "done" for a in self.audios)
                idle = int(time.time()) - max(self.last_traffic_at,
                                              self.last_audio_at)
            if done and self.last_traffic_at and idle >= 60:
                self.auto_stopped = True
                self.stop()
                return

    def stop(self):
        if self.server is not None:
            try:
                self.server.shutdown()
                self.server.server_close()
            except Exception:
                pass
            self.server = None
        return self.status()

    def ca_pem(self):
        if self.ca is None:
            self.ca = CertAuthority(self.root / "capture-ca")
        return self.ca.ca_pem()

    # ---------- 提取与下载 ----------
    def handle_body(self, host, body: bytes):
        if not body or len(body) > 30 * 1024 * 1024:
            return
        if b"comment_audio" not in body and b"main_url" not in body:
            return
        for entry in extract_audio_entries(body):
            with self.lock:
                if entry["url"] in self.seen_urls:
                    continue
                self.seen_urls.add(entry["url"])
            threading.Thread(target=self._download_audio,
                             args=(entry, host), daemon=True).start()

    def _download_audio(self, entry, host):
        record = {**entry, "host": host, "status": "downloading",
                  "file": "", "size": 0, "error": "", "time": int(time.time())}
        with self.lock:
            self.audios.append(record)
        last_err = ""
        for url in [entry["url"], entry.get("backup_url")]:
            if not url:
                continue
            try:
                req = urllib.request.Request(url, headers={
                    "User-Agent": UA, "Referer": "https://www.douyin.com/"})
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = resp.read()
                    ctype = resp.headers.get("Content-Type", "")
                if len(data) < 100:
                    raise ValueError("音频文件太小，可能已过期")
                ext = self._ext_for(url, ctype)
                out_dir = Path(self.download_dir_fn()) / "语音条抓包"
                out_dir.mkdir(parents=True, exist_ok=True)
                author = re.sub(r'[\\/:*?"<>|]', "_", entry.get("author") or "语音条")
                stamp = time.strftime("%Y%m%d_%H%M%S")
                name = f"{author}_{entry.get('cid') or stamp}{ext}"
                target = out_dir / name
                n = 1
                while target.exists():
                    target = out_dir / f"{author}_{entry.get('cid') or stamp}_{n}{ext}"
                    n += 1
                target.write_bytes(data)
                record.update(status="done", file=str(target), size=len(data))
                with self.lock:
                    self.last_audio_at = int(time.time())
                return
            except Exception as e:
                last_err = str(e)
        record.update(status="failed", error=last_err or "下载失败")

    @staticmethod
    def _ext_for(url, ctype):
        path = urllib.parse.urlparse(url).path.lower()
        for ext in AUDIO_EXTS:
            if path.endswith(ext):
                return ext
        ctype = (ctype or "").lower()
        for key, ext in (("mpeg", ".mp3"), ("mp4", ".m4a"), ("aac", ".aac"),
                         ("wav", ".wav"), ("ogg", ".ogg"), ("amr", ".amr")):
            if key in ctype:
                return ext
        return ".m4a"


def _read_headers(sock_file):
    """读 HTTP 头，返回 (first_line, headers dict 小写键, raw bytes)。"""
    first = sock_file.readline(65536)
    if not first:
        return None, {}, b""
    raw = first
    headers = {}
    while True:
        line = sock_file.readline(65536)
        if not line or line in (b"\r\n", b"\n"):
            raw += line
            break
        raw += line
        if b":" in line:
            k, v = line.split(b":", 1)
            headers[k.strip().lower().decode("latin1")] = v.strip().decode("latin1")
    return first.decode("latin1").strip(), headers, raw


def _read_body(sock_file, headers, first_line=""):
    """按 Content-Length / chunked 读 body，返回 (raw_bytes含分块头, body_bytes)。"""
    if "chunked" in headers.get("transfer-encoding", "").lower():
        raw, body = b"", b""
        while True:
            size_line = sock_file.readline(65536)
            if not size_line:
                break
            raw += size_line
            try:
                size = int(size_line.strip().split(b";")[0], 16)
            except ValueError:
                break
            if size == 0:
                # trailer 直到空行
                while True:
                    line = sock_file.readline(65536)
                    raw += line
                    if line in (b"\r\n", b"\n", b""):
                        break
                break
            chunk = b""
            while len(chunk) < size:
                part = sock_file.read(size - len(chunk))
                if not part:
                    break
                chunk += part
            crlf = sock_file.read(2)
            raw += chunk + crlf
            body += chunk
        return raw, body
    length = int(headers.get("content-length") or 0)
    if length <= 0:
        return b"", b""
    body = b""
    while len(body) < length:
        part = sock_file.read(min(262144, length - len(body)))
        if not part:
            break
        body += part
    return body, body


def _maybe_decompress(headers, body):
    enc = headers.get("content-encoding", "").lower()
    try:
        if "gzip" in enc:
            return gzip.decompress(body)
        if "deflate" in enc:
            import zlib
            return zlib.decompress(body)
    except Exception:
        pass
    return body


class _ProxyHandler(socketserver.BaseRequestHandler):
    manager: CaptureManager = None

    def handle(self):
        self.request.settimeout(60)
        try:
            self.manager.note_client(self.client_address[0])
        except Exception:
            pass
        try:
            f = self.request.makefile("rb")
            first, headers, raw = _read_headers(f)
            if not first:
                return
            parts = first.split(" ")
            if len(parts) < 2:
                return
            method, target = parts[0].upper(), parts[1]
            if method == "CONNECT":
                self._handle_connect(target)
            else:
                self._handle_http(method, target, first, headers, raw, f)
        except Exception:
            pass
        finally:
            try:
                self.request.close()
            except Exception:
                pass

    # ---------- 证书下载 / 说明页（手机浏览器直接访问代理地址） ----------
    def _serve_local(self, path):
        mgr = self.manager
        if path.startswith("/cert"):
            mgr.note_cert_download()
            try:
                pem = mgr.ca_pem()
            except Exception as e:
                body = f"证书生成失败：{e}".encode()
                self.request.sendall(
                    b"HTTP/1.1 500 Internal Server Error\r\nContent-Type: text/plain; charset=utf-8\r\n"
                    b"Content-Length: " + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
                return
            self.request.sendall(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/x-x509-ca-cert\r\n"
                b"Content-Disposition: attachment; filename=\"doucang-ca.crt\"\r\n"
                b"Content-Length: " + str(len(pem)).encode() +
                b"\r\nConnection: close\r\n\r\n" + pem)
            return
        html = ("<!doctype html><meta charset=utf-8><title>抖藏语音条抓包</title>"
                "<body style='font-family:sans-serif;padding:24px;line-height:1.8'>"
                "<h2>抖藏语音条抓包</h2>"
                "<p>1. 点下面按钮下载 CA 证书并安装描述文件</p>"
                "<p>2. iOS：设置 → 通用 → 关于本机 → 证书信任设置 → 开启完全信任</p>"
                "<p>3. 打开抖音 App，进带语音条的视频评论区，点开语音条播放</p>"
                "<p><a href='/cert' style='font-size:20px'>下载 CA 证书</a></p>"
                "<p>用完记得在抖藏里关闭抓包，并把 WiFi 代理改回关闭。</p></body>")
        body = html.encode()
        self.request.sendall(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
            b"Content-Length: " + str(len(body)).encode() +
            b"\r\nConnection: close\r\n\r\n" + body)

    # ---------- 普通 HTTP 代理 ----------
    def _handle_http(self, method, target, first, headers, raw, f):
        parsed = urllib.parse.urlparse(target)
        if not parsed.hostname:
            # 直接访问代理地址（手机浏览器下载证书）
            return self._serve_local(parsed.path or "/")
        host, port = parsed.hostname, parsed.port or 80
        self.manager.note_host(host)
        body_raw, _ = _read_body(f, headers)
        # 改写请求行与 Host，去掉代理专用头
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        lines = [f"{method} {path} HTTP/1.1"]
        for k, v in headers.items():
            if k in ("proxy-connection", "proxy-authorization", "connection"):
                continue
            lines.append(f"{k}: {v}")
        lines.append("Connection: close")
        req = ("\r\n".join(lines) + "\r\n\r\n").encode("latin1") + body_raw
        try:
            upstream = socket.create_connection((host, port), timeout=20)
        except Exception:
            return
        with upstream:
            upstream.sendall(req)
            self._relay_response(upstream.makefile("rb"), host)

    # ---------- CONNECT ----------
    def _handle_connect(self, target):
        host, _, port_s = target.partition(":")
        port = int(port_s or 443)
        mgr = self.manager
        mgr.note_host(host)
        should_mitm = (mgr.mitm and mgr.ca is not None and
                       any(host == s or host.endswith("." + s)
                           for s in MITM_SUFFIXES))
        if not should_mitm:
            return self._tunnel(host, port)
        # MITM：先回 200，再用自签证书与手机握手
        self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        try:
            ctx = mgr.ca.server_context(host)
            client = ctx.wrap_socket(self.request, server_side=True)
        except Exception:
            # 握手失败：证书未信任或 App 证书锁定
            mgr.note_host(host, locked=True)
            return
        mgr.note_host(host, mitm_ok=True)
        try:
            upstream_raw = socket.create_connection((host, port), timeout=20)
            upstream = ssl.create_default_context().wrap_socket(
                upstream_raw, server_hostname=host)
        except Exception:
            try:
                client.close()
            except Exception:
                pass
            return
        try:
            self._mitm_loop(client, upstream, host)
        finally:
            for s in (client, upstream):
                try:
                    s.close()
                except Exception:
                    pass

    def _tunnel(self, host, port):
        try:
            upstream = socket.create_connection((host, port), timeout=20)
        except Exception:
            self.request.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            return
        self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        self.request.settimeout(None)
        upstream.settimeout(None)

        def pump(src, dst):
            try:
                while True:
                    data = src.recv(65536)
                    if not data:
                        break
                    dst.sendall(data)
            except Exception:
                pass
            try:
                dst.shutdown(socket.SHUT_WR)
            except Exception:
                pass
        t = threading.Thread(target=pump, args=(self.request, upstream), daemon=True)
        t.start()
        pump(upstream, self.request)
        try:
            upstream.close()
        except Exception:
            pass

    def _mitm_loop(self, client, upstream, host):
        cf = client.makefile("rb")
        uf = upstream.makefile("rb")
        while True:
            first, headers, raw = _read_headers(cf)
            if not first:
                return
            body_raw, _ = _read_body(cf, headers)
            # 强制上游关闭连接，简化响应读取；去掉 accept-encoding 里的 br
            lines = [first]
            for k, v in headers.items():
                if k in ("connection", "proxy-connection"):
                    continue
                if k == "accept-encoding":
                    v = "gzip, deflate"
                lines.append(f"{k}: {v}")
            lines.append("Connection: close")
            upstream.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin1") + body_raw)
            if not self._relay_response(uf, host, client):
                return
            return  # Connection: close，一连接一请求

    def _relay_response(self, uf, host, client=None):
        """读上游响应转发给手机，顺带扫描语音条。返回是否成功。"""
        dest = client or self.request
        first, headers, raw = _read_headers(uf)
        if not first:
            return False
        status = 0
        m = re.search(r"\s(\d{3})\s", first + " ")
        if m:
            status = int(m.group(1))
        if status in (204, 304) or 100 <= status < 200:
            dest.sendall(raw)
            return True
        if "chunked" in headers.get("transfer-encoding", "").lower() or \
                headers.get("content-length"):
            body_raw, body = _read_body(uf, headers)
            dest.sendall(raw + body_raw)
        else:
            # 无长度：读到 EOF（已要求 Connection: close）
            chunks = []
            while True:
                part = uf.read(262144)
                if not part:
                    break
                chunks.append(part)
            body = b"".join(chunks)
            dest.sendall(raw + body)
        ctype = headers.get("content-type", "")
        if any(t in ctype for t in ("json", "text", "javascript")) or not ctype:
            self.manager.handle_body(host, _maybe_decompress(headers, body))
        return True
