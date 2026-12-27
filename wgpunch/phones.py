"""Punch for phones, which have no agent: opening /punch/<name> calls that client at the visitor's IP.

The address holds no secret, so a client that is being heard is never touched: a stranger who opens
the page only makes the server send a few handshakes, which nobody without the key can answer.
"""
import logging
import threading
import time

from .http import ApiError, public_ip
from .server_common import Refused

log = logging.getLogger("phones")

QUIET_SECONDS = 30     # Clients send a keepalive every 25 seconds.
SESSION_SECONDS = 180
EGRESS_SECONDS = 1800
ATTEMPTS = 45          # 90 seconds, enough to go to the WireGuard app; browsers stop pages meanwhile.
WINDOW, PER_VISITOR, CLAIMED = 60, 40, 120


class Phones:
    def __init__(self, app):
        self.app, self.lock = app, threading.Lock()
        self.heard = {}  # public key -> (bytes received, when that number last changed)
        self.calls, self.started = {}, 0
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
        asked = float("-inf")
        while True:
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

    def call(self, who, ip):
        name, client, state = self.find(who)
        if client.get("agent"):
            raise Refused(409, "Máy %s tự punch, không cần trang này." % name)
        key = client["public_key"]
        self.sample()
        if state["missing"]:
            raise Refused(409, "Máy %s không có trong WireGuard. Hãy xóa và tạo lại trên trang quản trị." % name)
        alive = self.alive(key, state)
        if self.quiet(key) and not self.own(ip):
            self.app.puncher.start(name, key, "%s:%d" % (ip, client["listen_port"]), ATTEMPTS)
        # "alive" without a match: it has just changed networks, or its provider uses another IP for UDP.
        # The first turns quiet within 30 seconds, so the page waits a little longer before it believes it.
        return {"name": name, "ip": ip, "alive": alive, "connected": alive and (self.own(ip) or state["endpoint"].rpartition(":")[0] == ip)}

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
