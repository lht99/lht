"""Runs next to WireGuard on each client. Punches through the tunnel hostname when the connection is down."""
import logging
import threading
import time

from . import http
from .direct import Direct
from .http import Api, ApiError, local_ip
from .line import Line
from .punch import Puncher
from .wg import WgError, WireGuard

log = logging.getLogger("client")

STALE_SECONDS = 160    # With keepalive 25 a live connection renews its handshake about every 2 minutes.
CHECK_SECONDS = 5
SETTINGS_SECONDS = 60
RETRY_SECONDS = (5, 10, 20, 40, 60)
REFUSALS = 3           # So often the gateway has to say that it does not know this client.
KEPT = ("url", "name", "token", "interface", "listen_port", "server_public_key", "address", "network", "server_address")


def enroll(url, code, wg):
    """Use a one-time code. The private key is made here and only its public half is sent."""
    private, public = wg.new_keys()
    answer = Api(url, None).request("POST", "/punch/-/enroll", {"code": code, "public_key": public, "app": True})
    config = {key: answer[key] for key in KEPT}
    settings = {"internet": True, "dns": "", "endpoint": answer["endpoint"]}
    try:
        settings = {key: value for key, value in Api(url, answer["token"]).request("POST", "/punch/-/config", {}).items() if key in settings}
    except ApiError as exc:  # Asked again every minute.
        log.warning("Chưa lấy được cấu hình: %s", exc)
    config.update(private_key=private, settings=settings)
    return config


class System:
    """A tunnel that somebody else made: only look at it. Subclasses make their own."""
    manages = False

    def __init__(self, wg):
        self.wg, self.probe = wg, "1.1.1.1"

    def mark(self):
        try:
            return self.wg.fwmark()
        except WgError:
            return 0

    def local(self):
        return local_ip(self.mark(), self.probe)

    def apply(self, config):
        pass


class Agent:
    def __init__(self, config, wg=None, api=None, puncher=None, system=None, save=None):
        self.config, self.key, self.save = config, config["server_public_key"], save
        self.wg = wg or WireGuard(config["interface"])
        self.system = system or System(self.wg)
        self.api = api or Api(config["url"], config["token"], self.system.mark)
        self.puncher = puncher or Puncher(self.wg)
        self.wake, self.paused, self.public, self.note = threading.Event(), False, "", ""
        self.refusals, self.removed = 0, False
        self.direct, self.line, self.started = Direct(self), Line(self), False
        if config.get("addresses"):
            http.KNOWN.setdefault(self.api.host, config["addresses"])

    def ask(self, path, body):
        try:
            answer = self.api.request("POST", path, body)
        except ApiError as exc:
            self.refusals = self.refusals + 1 if exc.status == 401 else self.refusals
            raise
        self.refusals = 0
        return answer

    def leave(self):
        """Removed on the gateway: without this the machine would send everything into a dead tunnel."""
        self.removed, self.note = True, "Máy này đã bị xóa, tạm khóa hoặc hết hạn trên gateway nên VPN đã tắt, mạng dùng như bình thường. Được mở khóa thì tự nối lại; bị xóa thì gỡ rồi cài bằng link mới."
        log.error("%s", self.note)
        self.system.down()

    def fix_port(self):
        """The server punches to this port, so WireGuard must send from it."""
        port, actual = self.config["listen_port"], self.wg.listen_port()
        if port != actual:
            self.wg.set_listen_port(port)
            log.info("Đã đổi ListenPort từ %d sang %d", actual, port)

    def down(self):
        peer = self.wg.peer(self.key)
        if peer is None:
            raise WgError("interface %s chưa có peer của server" % self.wg.interface)
        return time.time() - peer[0] > STALE_SECONDS

    def connect(self):
        self.fix_port()
        endpoint = None  # Without the tunnel, still try the Endpoint that WireGuard has.
        try:
            answer = self.ask("/punch", {"port": self.config["listen_port"]})
            endpoint, self.public = answer["server_endpoint"], answer["your_endpoint"]
            self.system.probe = endpoint.rpartition(":")[0]  # Another VPN may carry 1.1.1.1.
            log.info("Địa chỉ public của máy này: %s", self.public)
            if self.public.rpartition(":")[0] == endpoint.rpartition(":")[0]:
                log.warning("Máy này cùng IP public với server: đang cùng mạng LAN, router phải hỗ trợ hairpin NAT")
        except ApiError as exc:
            self.note = str(exc)
            log.warning("%s", exc)
            if exc.status == 401:  # Not a client of this gateway any more: it would not answer.
                return False
        return self.puncher.punch("server", self.key, lambda: endpoint)

    def pull(self):
        """What the admin page says about this client: everything through the server or not, DNS, endpoint."""
        if not self.system.manages:
            return
        answer = self.ask("/punch/-/config", {})
        settings = {key: answer[key] for key in ("internet", "dns", "endpoint")}
        addresses = http.KNOWN.get(getattr(self.api, "host", ""), self.config.get("addresses"))
        if settings == self.config.get("settings") and addresses == self.config.get("addresses"):
            return
        changed = settings != self.config.get("settings")
        config = dict(self.config, settings=settings, addresses=addresses)
        if changed:
            log.info("Cấu hình mới: %s, DNS %s", "đi hết qua server" if settings["internet"] else "chỉ dải VPN", settings["dns"] or "(không)")
            self.system.apply(config)  # Remembered only when it worked, so that a failure is tried again.
        self.config.update(config)
        if self.save:
            self.save(self.config)

    def run(self):
        log.info("Client %s, interface %s, UDP %d", self.config["name"], self.wg.interface, self.config["listen_port"])
        if self.system.manages and not self.started:
            self.started = True
            threading.Thread(target=self.direct.run, daemon=True).start()
            threading.Thread(target=self.line.run, daemon=True).start()
        network, moved, failures, asked = self.system.local(), False, 0, float("-inf")
        while True:
            pause = CHECK_SECONDS
            if self.paused:
                self.wake.wait(CHECK_SECONDS)
                self.wake.clear()
                continue
            if self.system.manages and self.refusals >= REFUSALS and not self.removed:
                self.leave()
            if self.removed:
                self.wake.wait(SETTINGS_SECONDS)
                self.wake.clear()
                try:
                    self.ask("/punch/-/config", {})
                    self.system.up(self.config)
                    self.removed, self.note = False, ""
                except (ApiError, WgError):
                    pass
                continue
            try:
                if time.monotonic() - asked > SETTINGS_SECONDS:
                    asked = time.monotonic()
                    try:
                        self.pull()
                    except ApiError as exc:
                        log.warning("Chưa lấy được cấu hình: %s", exc)
                        if exc.status == 401:
                            asked = float("-inf")  # Make sure soon.
                current, probe = self.system.local(), self.system.probe
                if current and current != network:
                    log.info("Đổi mạng: %s → %s", network, current)
                    network, moved = current, True
                if moved or self.down():
                    connected = self.connect()
                    if probe != self.system.probe:
                        network = self.system.local()
                    if connected:
                        moved, failures, self.note = False, 0, ""
                    elif self.system.manages and self.refusals:
                        pause = CHECK_SECONDS  # Make sure soon, then give the machine its network back.
                    else:
                        pause = RETRY_SECONDS[min(failures, len(RETRY_SECONDS) - 1)]
                        failures += 1
            except WgError as exc:
                self.note = str(exc)
                log.warning("%s", exc)
                pause = 10
                if self.system.manages:
                    try:
                        self.system.up(self.config)  # Somebody removed the interface.
                    except WgError as again:
                        log.warning("%s", again)
            if self.wake.wait(pause):
                self.wake.clear()
                moved = True
