"""Punch for phones, which have no agent: opening /punch/<name> calls that client at the visitor's IP.

A browser on IPv6 names its own IPv4 address, so the visitor has to be known: the code of the client is
entered once and kept in a cookie. A client that is being heard is never touched.
"""
import hmac
import logging
import re
import threading
import time

from .http import ApiError, public_ip
from .server_common import Refused

log = logging.getLogger("phones")

QUIET_SECONDS = 30     # Clients send a keepalive every 25 seconds.
SESSION_SECONDS = 180
EGRESS_SECONDS = 1800
ATTEMPTS = 45          # 90 seconds, enough to go to the WireGuard app; browsers stop pages meanwhile.
WRONG_CODES, WRONG_SECONDS = 10, 15 * 60
WINDOW, PER_VISITOR, CLAIMED = 60, 40, 600


class Phones:
    def __init__(self, app):
        self.app, self.lock = app, threading.Lock()
        self.heard = {}  # public key -> (bytes received, when that number last changed)
        self.calls, self.started = {}, 0
        self.wrong = {}  # visitor -> (until, number of wrong codes)
        self.egress = ""  # The IP that visitors through the VPN have; not always that of the endpoint.

    def limit(self, visitor, claimed):
        with self.lock:
            now = time.monotonic()
            if now - self.started > WINDOW:
                self.calls, self.started = {}, now
            for key, most in ((visitor, PER_VISITOR),) + ((("claimed", CLAIMED),) if claimed else ()):
                self.calls[key] = self.calls.get(key, 0) + 1
                if self.calls[key] > most:
                    raise Refused(429, "Gọi quá nhiều lần, thử lại sau một phút")

    def sample(self):
        wg, now = self.app.puncher.wg, time.monotonic()
        rows = [line.split() for line in wg.run("show", wg.interface, "transfer").splitlines()]
        with self.lock:
            for key, received in ((row[0], int(row[1])) for row in rows):
                old = self.heard.get(key)
                if old is None or old[0] != received:
                    self.heard[key] = received, now if received else float("-inf")

    def watch(self):
        asked = checked = float("-inf")
        while True:
            if time.monotonic() - checked > 20:
                checked = time.monotonic()
                try:
                    self.app.peers.tick()
                except Exception as exc:
                    log.warning("Chưa kiểm tra được giới hạn của các máy: %s", exc)
            if time.monotonic() - asked > EGRESS_SECONDS:
                asked = time.monotonic()
                try:
                    self.egress = public_ip()
                except ApiError as exc:
                    log.warning("Chưa biết IP ra Internet của gateway: %s", exc)
            try:
                self.sample()
            except Exception as exc:  # The interface may be down for a while.
                log.debug("%s", exc)
            time.sleep(5)

    def find(self, who):
        """A client by its name, its VPN address or the last number of that address."""
        clients, states = self.app.config()["clients"], {s["name"]: s for s in self.app.peers.status()}
        name = None
        if isinstance(who, str) and who:
            address = {n: s["address"].split(",")[0].split("/")[0] for n, s in states.items()}
            for match in (lambda n: n == who, lambda n: n.lower() == who.lower(),  # Phone keyboards change the case.
                          lambda n: address.get(n) == who, lambda n: address.get(n, "").rpartition(".")[2] == who):
                found = [n for n in clients if match(n)]
                if len(found) == 1:
                    name = found[0]
                    break
        if name is None or name not in states:
            raise Refused(404, "Không có máy này. Kiểm tra lại cuối địa chỉ.")
        return name, clients[name], states[name]

    def quiet(self, key):
        with self.lock:
            return time.monotonic() - self.heard.get(key, (0, float("-inf")))[1] > QUIET_SECONDS

    def alive(self, key, state):
        return not self.quiet(key) and time.time() - state["handshake"] < SESSION_SECONDS

    def own(self, ip):
        """Whether a visitor with this IP comes out of this gateway, so through the VPN."""
        return ip in (self.app.config()["endpoint"].rpartition(":")[0], self.egress)

    def known(self, name, cookies):
        """Whether this browser has entered the code of this client."""
        found = re.search(r"(?:^|;\s*)__Host-punch-%s=([a-z0-9]+)(?:;|$)" % re.escape(name), cookies or "")
        return bool(found) and hmac.compare_digest(found.group(1), self.app.peers.punch_code(name))

    def admit(self, who, visitor, code, cookies, admin):
        """The name of the client, for a browser that may have it called."""
        name, client, _ = self.find(who)
        if client.get("agent"):
            raise Refused(409, "Máy %s tự punch, không cần trang này." % name)
        if admin or self.known(name, cookies):
            return name
        if not code:
            raise Refused(401, "Nhập mã punch của máy %s. Chỉ cần nhập một lần." % name)
        with self.lock:
            now = time.monotonic()
            self.wrong = {k: v for k, v in self.wrong.items() if v[0] > now}
            count = self.wrong.get(visitor, (0, 0))[1]
            if count >= WRONG_CODES:
                raise Refused(429, "Sai mã quá nhiều lần, thử lại sau 15 phút")
            self.wrong[visitor] = now + WRONG_SECONDS, count + 1
        if not isinstance(code, str) or not hmac.compare_digest(code.strip().lower().encode(), self.app.peers.punch_code(name).encode()):
            raise Refused(401, "Sai mã punch của máy %s." % name)
        with self.lock:
            self.wrong.pop(visitor, None)
        return name

    def cookie(self, name):
        return "__Host-punch-%s=%s; Max-Age=34560000" % (name, self.app.peers.punch_code(name))  # 400 days, the longest that browsers keep.

    def call(self, who, ip):
        name, client, state = self.find(who)
        key = client["public_key"]
        self.sample()
        if not state["active"]:
            raise Refused(403, "Máy %s đang bị tạm khóa, hết hạn hoặc hết dung lượng. Hỏi người quản trị." % name)
        if state["missing"]:
            raise Refused(409, "Máy %s không có trong WireGuard. Hãy xóa và tạo lại trên trang quản trị." % name)
        alive = self.alive(key, state)
        if self.quiet(key) and not self.own(ip):
            self.app.puncher.start(name, key, "%s:%d" % (ip, client["listen_port"]), ATTEMPTS)
        # "vpn": its address in the VPN, which a punch does not change. "via_gateway": "ip" is that of the gateway, not of the visitor.
        # "alive" without a match: it has just changed networks, or its provider uses another IP for UDP.
        # The first turns quiet within 30 seconds, so the page waits a little longer before it believes it.
        own = self.own(ip)
        return {"name": name, "ip": ip, "alive": alive, "connected": alive and (own or state["endpoint"].rpartition(":")[0] == ip),
                "vpn": state["address"].split(",")[0].split("/")[0], "via_gateway": own}

    def where(self, who, ip):
        """For the page that shows the IP. Sends nothing."""
        self.sample()
        clients, found = self.app.config()["clients"], None
        if who:
            try:
                name, client, state = self.find(who)
                found = name if self.alive(client["public_key"], state) else None
            except Refused:
                who = None  # Removed since this browser remembered it.
        if not who:
            for state in self.app.peers.status():
                client = clients.get(state["name"])
                if client and state["endpoint"].rpartition(":")[0] == ip and self.alive(client["public_key"], state):
                    found = ""  # Somebody at this address. Which one is not told to a stranger.
        vpn = self.own(ip)
        return {"ip": ip, "vpn": vpn, "connected": vpn or found is not None, "name": found or ""}
