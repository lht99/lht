"""Client on Windows: its own tunnel, everything through the gateway, and a page on 127.0.0.1."""
import ctypes
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import re
import threading
import time

import keep
import win
import win_adapters
from wgpunch import files
from wgpunch.client import Agent, System, enroll
from wgpunch.http import ApiError
from wgpunch.wg import WgError, WireGuard

log = logging.getLogger("client")
PAGE = Path(__file__).resolve().parent / "page"
WEB = PAGE.parents[2] / "wgpunch" / "web"
NAME = "lht"


class Row(ctypes.Structure):
    _fields_ = [(n, wintypes.DWORD) for n in ("dest", "mask", "policy", "hop", "index", "type", "proto", "age", "next_as", "m1", "m2", "m3", "m4", "m5")]


def cards():
    """Index of every network card with a default route, the best first."""
    call, size = ctypes.WinDLL("iphlpapi").GetIpForwardTable, wintypes.ULONG(0)
    call(None, ctypes.byref(size), False)
    buffer = ctypes.create_string_buffer(size.value + 4096)
    size.value = len(buffer)
    if call(buffer, ctypes.byref(size), False):
        return []
    count = wintypes.DWORD.from_buffer(buffer).value
    rows = (Row * count).from_buffer(buffer, 4)
    return [r.index for r in sorted((r for r in rows if r.dest == 0 and r.mask == 0), key=lambda r: r.m1)]


def tunnel_conf(config):
    """Halves instead of 0.0.0.0/0: that one makes WireGuard block all other traffic, also the punch call."""
    settings, full = config["settings"], "0.0.0.0/1, 128.0.0.0/1, ::/1, 8000::/1"
    dns = "DNS = %s\n" % settings["dns"] if settings["internet"] and settings["dns"] else ""
    return "[Interface]\nPrivateKey = %s\nAddress = %s\nListenPort = %d\n%s\n[Peer]\nPublicKey = %s\nEndpoint = %s\nAllowedIPs = %s\nPersistentKeepalive = 25\n" % (
        config["private_key"], config["address"], config["listen_port"], dns, config["server_public_key"], settings["endpoint"],
        full if settings["internet"] else config["network"])


class WindowsClient(System):
    manages = True

    def __init__(self, wg, folder):
        super().__init__(wg)
        self.path, self.known, self.lock = folder / (wg.interface + ".conf"), (float("-inf"), 0), threading.RLock()

    def mark(self):
        if time.monotonic() - self.known[0] > 3:
            own = win_adapters.indexes().get(self.wg.interface)
            self.known = time.monotonic(), next((i for i in cards() if i != own), 0)
        return self.known[1]

    def local(self):
        card = self.mark()
        return next((items[0][0] for index, items in win_adapters.adapters().values() if index == card and items), None)

    def up(self, config):
        with self.lock:
            keep.write_tunnel(self.path, tunnel_conf(config))
            if self.wg.interface not in win.running():
                reason = win.quick("up", self.path)
                if reason:
                    raise WgError(reason)

    def down(self):
        with self.lock:
            reason = win.quick("down", self.path)
            if reason:
                raise WgError(reason)

    def apply(self, config):
        self.down()  # Routes and DNS are read when the tunnel starts.
        self.up(config)


def load(path):
    data = files.load(str(path))
    return dict({k: v for k, v in data.items() if k != "sealed"}, **keep.unpack(data))


def save(path, config):
    secret = {k: config[k] for k in ("private_key", "token")}
    files.save(str(path), dict({k: v for k, v in config.items() if k not in secret}, **keep.pack(secret)))


class App:
    def __init__(self, state, setup):
        self.state, self.setup, self.path = state, setup, state / "client.json"
        self.agent, self.message, self.lock = None, "", threading.Lock()

    def start(self):
        """Enrol at the first start, then run."""
        if self.path.exists():
            self.launch(load(self.path))
        elif self.setup.get("code"):
            self.enroll(self.setup.get("url"), self.setup["code"])
        else:
            self.message = "Chưa đăng ký. Dán link cài từ trang quản trị."

    def enroll(self, url, code):
        with self.lock:
            if self.agent:
                return
            if NAME in win.running() or win.service_exists(NAME):
                self.message = "Máy này đã có tunnel %s. Xóa nó trong ứng dụng WireGuard rồi thử lại." % NAME
                return
            try:
                config = dict(enroll(url, code, WireGuard(NAME)), interface=NAME, enabled=True)
            except (ApiError, WgError, ValueError) as exc:
                self.message = str(exc)
                log.error("Chưa đăng ký được: %s", exc)
                return
            save(self.path, config)
            log.info("Đã đăng ký với %s", url)
        self.launch(config)

    def launch(self, config):
        wg = WireGuard(config["interface"])
        system = WindowsClient(wg, self.state / "wireguard")
        agent = Agent(config, wg, system=system, save=lambda new: save(self.path, new))
        agent.paused = not config.get("enabled", True)
        self.agent, self.message = agent, ""

        def work():
            while True:
                try:
                    if not agent.paused:
                        system.up(config)
                    agent.run()
                except Exception as exc:
                    agent.note = str(exc)
                    log.exception("Lỗi, thử lại sau 15 giây: %s", exc)
                    time.sleep(15)
        threading.Thread(target=work, daemon=True).start()

    def switch(self, on):
        agent = self.agent
        if on:
            agent.system.up(agent.config)
        else:
            agent.paused = True
            agent.system.down()
        agent.config["enabled"] = on
        save(self.path, agent.config)
        agent.paused = not on
        agent.wake.set()

    def status(self):
        agent = self.agent
        if agent is None:
            return {"registered": False, "message": self.message}
        config, peer = agent.config, None
        if not agent.paused:
            try:
                peer = agent.wg.peer(agent.key)
            except WgError:
                pass
        age = int(time.time()) - peer[0] if peer and peer[0] else None
        return {"registered": True, "name": config["name"], "gateway": config["url"], "address": config["address"].split("/")[0],
                "internet": config["settings"]["internet"], "dns": config["settings"]["dns"], "public": agent.public, "on": not agent.paused,
                "age": age, "connected": age is not None and age < 180 and not agent.line.lost, "offline": agent.line.internet is False, "received": peer[1] if peer else 0, "message": agent.note, "direct": agent.direct.names()}

    def call(self, path, data):
        if path == "/api/status":
            return self.status()
        if path == "/api/code" and self.agent is None:
            found = re.search(r"(https://[A-Za-z0-9.-]+)(?:/punch/-)?/i/([A-Za-z0-9_-]{32})(?:/|\s|$)", str(data.get("link")))
            if not found:
                raise ValueError("Link không đúng. Chép cả lệnh hoặc link cài từ trang quản trị.")
            self.enroll(*found.groups())
            return self.status()
        if self.agent and path in ("/api/on", "/api/off"):
            with self.lock:
                self.switch(path == "/api/on")
            return self.status()
        if self.agent and path == "/api/punch":
            self.agent.wake.set()
            return self.status()
        raise ValueError("not found")


def handler(app, port):
    pages = {"/": (PAGE / "index.html", "text/html"), "/app.js": (PAGE / "app.js", "text/javascript"), "/style.css": (WEB / "style.css", "text/css")}
    hosts = {"127.0.0.1:%d" % port, "localhost:%d" % port}

    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def log_message(self, *args):
            pass

        def reply(self, status, body, kind="application/json"):
            body = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            self.send_response(status)
            for name, value in (("Content-Type", kind + "; charset=utf-8"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                                ("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'")):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host") not in hosts:  # Another site whose name points here.
                self.reply(403, {"error": "wrong host"})
            elif self.path == "/ready":
                self.reply(200, {"ok": True})
            elif self.path in pages:
                self.reply(200, pages[self.path][0].read_bytes(), pages[self.path][1])
            else:
                self.reply(404, {"error": "not found"})

        def do_POST(self):
            host, length = self.headers.get("Host"), self.headers.get("Content-Length", "")
            body = self.rfile.read(min(int(length), 65536)) if length.isdigit() else b""  # First: closing with unread data can lose the answer.
            if host not in hosts or self.headers.get("Origin") != "http://" + host:
                return self.reply(403, {"error": "Yêu cầu không đến từ trang này"})
            if not length.isdigit() or int(length) > 4096:
                return self.reply(413, {"error": "too large"})
            try:
                data = json.loads(body or b"{}")
                self.reply(200, app.call(self.path, data if isinstance(data, dict) else {}))
            except (ValueError, WgError) as exc:
                self.reply(400, {"error": str(exc)})
    return Handler


def run(state, setup, port):
    app = App(state, setup)
    threading.Thread(target=app.start, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", port), handler(app, port))
    server.daemon_threads = True
    server.serve_forever()
