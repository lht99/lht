"""Runs on the WireGuard server, behind Cloudflare Tunnel.

The tunnel has one job: Cloudflare names the client's public IP in CF-Connecting-IP. The client adds
its fixed UDP port, and this program makes WireGuard send to that address.
"""
import hmac
import ipaddress
import json
import logging
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import backup, files
from .direct import Pairs
from .peers import Peers
from .phones import Phones
from .punch import Puncher
from .rate import Rate
from .server_common import Refused, token_hash
from .web import PAGES, Web, asset
from .wg import WgError, WireGuard
from .wol import Wol

log = logging.getLogger("server")

MAX_BODY = 1024
MAX_BACKUP = 2 * 1024 * 1024
SECURITY = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self' https://api.ipify.org; img-src 'self' data:; "
                               "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
    "Strict-Transport-Security": "max-age=31536000",
}


# Everything that phones, clients and installers need lies below this path, so that Cloudflare Access can
# close the rest: only /punch and /ip have to stay open. "-" is not used as the name of a client.
PUBLIC = "/punch/-/"
OPEN = re.compile(r"style\.css|phone\.js|ip\.js|share\.js|common\.js|guide\.js|share|guide|phone|where|config|peers|enroll|i/[A-Za-z0-9_-]{32}/[A-Za-z0-9.-]+")


def route(path):
    """The inner path of a request. Below PUBLIC only what is meant to be open; the admin page never is."""
    path = path.split("?", 1)[0]
    if path.startswith(PUBLIC):
        rest = path[len(PUBLIC):]
        return "/" + rest if OPEN.fullmatch(rest) else ""
    if re.fullmatch(r"/punch/[A-Za-z0-9_.-]{0,40}", path):
        return "/punch"
    return path


def visitor(remote, header, trusted):
    """Address of the visitor. The header only counts when cloudflared delivered the request."""
    if remote not in trusted:
        raise Refused(403, "request did not come from cloudflared")
    if not header:
        raise Refused(400, "CF-Connecting-IP missing: open the tunnel hostname, not the local port")
    try:
        return ipaddress.ip_address(header.strip())
    except ValueError:
        raise Refused(400, "invalid CF-Connecting-IP")


def limit_key(ip):
    """One customer may have 65536 networks of IPv6 (a /48), so they count as one."""
    return str(ip) if ip.version == 4 else str(ipaddress.ip_network((ip, 48), strict=False))


def public_ipv4(ip, claimed=None):
    """For WireGuard. A browser on IPv6 says nothing about IPv4; only then its own claim is used."""
    if ip.version == 6 and isinstance(claimed, str):
        try:
            ip = ipaddress.IPv4Address(claimed)
        except ValueError:
            raise Refused(400, "invalid ip")
    if ip.version != 4:
        raise Refused(400, "connected over IPv6; the client must connect over IPv4")
    if not ip.is_global or ip.is_multicast:  # Includes the 240.0.0.0/4 made up by Cloudflare's "Pseudo IPv4".
        raise Refused(400, "%s is not a public IPv4 address" % ip)
    return str(ip)


class PunchServer:
    def __init__(self, config_path, puncher=None, store=None):
        self.config_path, self.lock = config_path, threading.Lock()
        self._stamp = self._config = None
        self.puncher = puncher or Puncher(WireGuard(self.config()["interface"]))
        self.peers = Peers(self, self.puncher.wg, store)
        self.web = Web(self, self.peers)
        self.restart = lambda: os._exit(3)  # Docker or the scheduled task starts the program again.
        self.phones, self.pairs, self.rate, self.wol = Phones(self), Pairs(self), Rate(), Wol(self)

    def config(self):
        """Current configuration; an added client works without a restart."""
        with self.lock:
            state = os.stat(self.config_path)
            stamp = state.st_mtime_ns, state.st_size, state.st_ino  # Two changes may come within one tick of the clock.
            if stamp != self._stamp:
                try:
                    self._config = files.load(self.config_path)
                except ValueError as exc:
                    if self._config is None:
                        raise
                    log.error("%s không hợp lệ, giữ cấu hình cũ: %s", self.config_path, exc)
                self._stamp = stamp
            return self._config

    def authenticate(self, authorization):
        scheme, _, token = (authorization or "").partition(" ")
        digest, found = token_hash(token), None
        if scheme == "Bearer":
            for name, client in self.config()["clients"].items():
                if hmac.compare_digest(client["token_sha256"], digest):
                    found = name, client
        if found is None:
            raise Refused(401, "invalid token")
        if not self.peers.active(found[1]):  # The same answer code: the client then gives its machine the normal network back.
            raise Refused(401, "Máy này đang bị tạm khóa, hết hạn hoặc hết dung lượng")
        return found[0], found[1]["public_key"]

    def punch(self, name, key, ip, port):
        if type(port) is not int or not 1 <= port <= 65535:
            raise Refused(400, "port must be 1-65535")
        endpoint = "%s:%d" % (ip, port)
        self.puncher.start(name, key, endpoint)
        return {"your_endpoint": endpoint, "server_endpoint": self.config()["endpoint"]}


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version, sys_version = "wgpunch", ""
        timeout = 30

        def log_message(self, *args):
            pass  # Only punches are logged.

        def reply(self, status, data, kind="application/json", cookie=None):
            body = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", kind)
            for name, value in SECURITY.items():
                self.send_header(name, value)
            if cookie is not None:
                self.send_header("Set-Cookie", (cookie if cookie.startswith("__Host-") else "__Host-wgpunch=" + cookie) + "; Path=/; Secure; HttpOnly; SameSite=Strict")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            # Always: cloudflared shares its connections between visitors, and bytes that this request left
            # unread would be taken for the next request, with an address of the sender's choice.
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def visitor(self):
            return visitor(self.client_address[0], self.headers.get("CF-Connecting-IP"), app.config()["trusted_proxies"])

        def ip(self, claimed=None):
            return public_ipv4(self.visitor(), claimed)

        def throttle(self, path):
            if self.headers.get("CF-Connecting-IP"):  # Without it nothing but /healthz answers.
                address = limit_key(self.visitor())
                app.rate.count("all", address)
                kind = "install" if path == "/enroll" or path.startswith("/i/") else "login" if path in ("/share", "/api/login", "/api/create-password") else ""
                if kind:
                    app.rate.count(kind, address)

        def body(self):
            """Read once, before any refusal: closing with unread data can lose the answer."""
            if self.data is None:
                self.data = self.read_body()
            return self.data

        def read_body(self):
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                raise Refused(411, "Content-Length required")
            most = MAX_BACKUP if route(self.path) == "/api/restore" and app.web.signed_in(self.headers.get("Cookie")) else MAX_BODY
            if not 0 <= length <= most:
                self.rfile.read(max(0, min(length, 64 * MAX_BODY)))  # Otherwise the answer may get lost.
                raise Refused(413, "body too large")
            try:
                data = json.loads(self.rfile.read(length))
            except ValueError:
                raise Refused(400, "invalid JSON")
            if not isinstance(data, dict):
                raise Refused(400, "body must be an object")
            return data

        def answer(self, work):
            try:
                result = work()
                self.reply(200, *(result if isinstance(result, tuple) else (result,)))
            except Refused as exc:
                self.reply(exc.status, {"error": str(exc)})
            except UnicodeError:  # Half of a character, which JSON allows.
                self.reply(400, {"error": "invalid text"})
            except WgError as exc:
                log.error("Lệnh wg lỗi: %s", exc)
                self.reply(500, {"error": "Lệnh wg lỗi: %s" % exc})
            except (ConnectionError, TimeoutError):  # The visitor left.
                self.close_connection = True
            except Exception:
                log.exception("Lỗi khi xử lý %s", self.path)
                self.reply(500, {"error": "internal error"})

        def do_GET(self):
            length = self.headers.get("Content-Length", "")
            if length.isdigit():  # Not used, only read, so that the answer is not lost.
                self.rfile.read(min(int(length), 64 * MAX_BODY))

            def work():
                path = route(self.path)
                self.throttle(path)
                if path == "/healthz":
                    return {"ok": True}
                if path == "/ip" and "text/html" not in self.headers.get("Accept", ""):  # curl
                    ip = self.ip()
                    return {"ip": ip, "vpn": app.phones.own(ip)}
                if path in PAGES:
                    self.visitor()
                    name, kind = PAGES[path]
                    return asset(name).encode("utf-8"), kind + "; charset=utf-8"
                link = re.fullmatch(r"/i/([A-Za-z0-9_-]{32})/([A-Za-z0-9.-]+)", path)
                if link:
                    self.visitor()
                    return app.web.download(*link.groups())
                raise Refused(404, "not found")
            self.answer(work)

        def do_POST(self):
            self.data = None

            def work():
                data, path = self.body(), route(self.path)
                self.throttle(path)
                if path == "/enroll":
                    ip = self.visitor()
                    client = app.web.enroll(data.get("code"), data.get("public_key"), data.get("app"))
                    log.info("Đã thêm client %s qua link cài, từ %s", client["name"], ip)
                    return client
                if path.startswith("/api/"):
                    return self.api(path)
                if path == "/share":
                    if self.headers.get("Origin") != app.config()["url"]:
                        raise Refused(403, "Yêu cầu không đến từ trang này")
                    source = limit_key(self.visitor())
                    shown = app.web.guest(source, data.get("user"), data.get("password"))
                    log.info("Tài khoản chia sẻ của %s đăng nhập từ %s", shown["name"], source)
                    return shown, "application/json", app.phones.cookie(shown["name"])  # This browser may punch for it.
                if path in ("/phone", "/where"):
                    if self.headers.get("Origin") != app.config()["url"]:
                        raise Refused(403, "Yêu cầu không đến từ trang này")
                    source, ip = self.visitor(), self.ip(data.get("ip"))
                    app.phones.limit(limit_key(source), source.version == 6)
                    cookies = self.headers.get("Cookie")
                    admin = app.web.signed_in(cookies)
                    if path == "/where":  # The state of a named client only for a browser that has its code.
                        try:
                            name = app.phones.admit(data.get("name"), "", None, cookies, admin)
                        except Refused:
                            name = None
                        return dict(app.phones.where(name, ip), ipv6=source.version == 6)
                    name = app.phones.admit(data.get("name"), limit_key(source), data.get("code"), cookies, admin)
                    return app.phones.call(name, ip), "application/json", app.phones.cookie(name)
                if path not in ("/punch", "/config", "/peers"):
                    raise Refused(404, "not found")
                name, key = app.authenticate(self.headers.get("Authorization"))
                if path == "/config":
                    self.visitor()
                    return app.web.client_config(name)
                if path == "/peers":
                    try:
                        ip = self.ip()
                    except Refused:
                        ip = ""
                    answer = {"peers": app.pairs.ask(name, "" if app.phones.own(ip) else ip, data.get("lan"), data.get("live", []), data.get("quick"))}
                    app.pairs.internet(name, data.get("internet"))
                    wake = app.wol.take(name) if data.get("wol") is True else []  # Older programs do not say it.
                    return dict(answer, wake=wake, public=ip) if wake else answer  # "public": to tell its LAN from the Internet.
                return app.punch(name, key, self.ip(), data.get("port"))
            self.answer(work)

        def api(self, path):
            ip = limit_key(self.visitor())
            if self.headers.get("Origin") != app.config()["url"]:
                raise Refused(403, "Yêu cầu không đến từ trang này")
            data = self.body()
            if path == "/api/login":
                try:
                    session = app.web.login(ip, data.get("username", ""), data.get("password"), data.get("otp"))
                except Refused as exc:
                    log.warning("Đăng nhập thất bại từ %s: %s", ip, exc)
                    raise
                log.info("Đăng nhập từ %s", ip)
                return {"ok": True}, "application/json", session + "; Max-Age=43200"
            if path == "/api/first":
                config = app.config()  # A name that the owner chose is not told to visitors.
                return {"first": not config.get("admin_password"), "username": "" if config.get("admin_user") else app.web.username(),
                        "otp": bool(config.get("otp_secret"))}
            if path == "/api/create-password":
                session = app.web.change_password(ip, data.get("username"), data.get("code"), data.get("password"), "setup_code")
                log.info("Đã tạo mật khẩu quản trị, từ %s", ip)
                return {"ok": True}, "application/json", session + "; Max-Age=43200"
            key = app.web.session(self.headers.get("Cookie"))
            if path == "/api/logout":
                app.web.sessions.pop(key, None)
                return {"ok": True}, "application/json", "; Max-Age=0"
            if path == "/api/password":
                session = app.web.change_password(ip, data.get("username"), data.get("old"), data.get("new"), otp=data.get("otp"))
                log.info("Đã đổi mật khẩu trang quản trị, từ %s", ip)
                return {"ok": True}, "application/json", session + "; Max-Age=43200"
            if path in ("/api/otp-on", "/api/otp-off"):
                session = (app.web.otp_on if path == "/api/otp-on" else app.web.otp_off)(ip, data.get("password"), data.get("otp"))
                log.info("Đã %s xác thực OTP, từ %s", "bật" if path == "/api/otp-on" else "tắt", ip)
                return {"ok": True}, "application/json", session + "; Max-Age=43200"
            if path in ("/api/backup", "/api/restore"):  # All keys leave or change.
                app.web.confirm(data.get("otp"))
                log.info("Trang quản trị (%s): %s", ip, path)
                if path == "/api/backup":
                    return backup.export(app)
                count = backup.restore(app, data.get("data"), app.web.clean)
                threading.Timer(1.5, app.restart).start()  # After this answer.
                return {"clients": count}
            answer = app.web.api(path, data)
            if path != "/api/status" and data:
                log.info("Trang quản trị (%s): %s %s", ip, path, data.get("name") or data.get("mac"))
            return answer

    return Handler


class HttpServer(ThreadingHTTPServer):
    daemon_threads = True
    room = threading.BoundedSemaphore(128)  # Requests at the same time.

    def process_request(self, request, address):
        if not self.room.acquire(timeout=2):
            return self.shutdown_request(request)
        try:
            super().process_request(request, address)
        except BaseException:
            self.room.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.room.release()


def serve(config_path, store=None):
    app = PunchServer(config_path, store=store)
    config = app.config()
    try:
        actual, public = app.puncher.wg.listen_port(), int(config["endpoint"].rpartition(":")[2])
        if actual != public:
            log.warning("WireGuard nghe UDP %d nhưng endpoint là port %d: chỉ đúng khi router chuyển %d → %d",
                        actual, public, public, actual)
    except WgError as exc:
        log.warning("Chưa đọc được interface %s: %s", config["interface"], exc)
    threading.Thread(target=app.phones.watch, daemon=True).start()
    server = HttpServer((config["listen"], config["port"]), make_handler(app))
    log.info("Nghe tại http://%s:%d, sau tunnel %s", config["listen"], config["port"], config["url"])
    server.serve_forever()
