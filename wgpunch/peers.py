"""Clients: WireGuard peer (running and in the .conf file) together with their punch entry."""
import ipaddress
import logging
import os
import re
import secrets
import threading
import time

from . import files
from .backup import peers_in
from .server_common import Refused, token_hash

log = logging.getLogger("peers")
NAME = re.compile(r"[A-Za-z0-9_-]{1,40}")
KEY = re.compile(r"[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=")


def write_text(path, text):
    """Replace a .conf file at once; it holds the private key, so only root may read it."""
    temp = path + ".wgpunch-tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def without_peer(text, key):
    """The .conf text without the [Peer] section of this key and the comment right above it."""
    sections, current = [], []
    for line in text.splitlines():
        if re.match(r"\s*\[", line):
            lead = []
            while current and current[-1].lstrip().startswith("#"):
                lead.insert(0, current.pop())
            sections.append(current)
            current = lead
        current.append(line)
    sections.append(current)

    def is_peer(section):
        return any(re.match(r"\s*PublicKey\s*=\s*%s\s*$" % re.escape(key), line) for line in section)
    kept = [line for section in sections if not is_peer(section) for line in section]
    return "\n".join(kept).rstrip() + "\n"


class Peers:
    def __init__(self, app, wg, store=None):
        self.app, self.wg, self.lock = app, wg, threading.RLock()
        self.usage = files.load(self.usage_path(), {})  # name -> {"used", "seen", "key"}
        self.store = store  # Windows keeps the .conf file encrypted: something with read() and write(text).

    def conf_path(self):
        config = self.app.config()
        return config.get("wg_conf") or "/etc/wireguard/%s.conf" % config["interface"]

    def save_conf(self, text):
        self.store.write(text) if self.store else write_text(self.conf_path(), text)

    def conf(self):
        if self.store:
            return self.store.read()
        with open(self.conf_path(), encoding="utf-8") as handle:
            return handle.read()

    @staticmethod
    def active(client):
        """Not switched off by the administrator, not past its last day, not over its volume."""
        return not client.get("blocked") and not client.get("spent") and not (client.get("until") and time.time() >= client["until"])

    @staticmethod
    def limits(until, quota):
        """0 means without a limit. until: Unix time; quota: bytes, received and sent together."""
        if any(type(n) is not int or not 0 <= n < 2 ** 60 for n in (until, quota)):
            raise Refused(400, "Hạn dùng hoặc dung lượng không hợp lệ")
        if until and until <= time.time():
            raise Refused(400, "Hạn dùng phải ở tương lai")
        return {"until": until, "quota": quota}

    def usage_path(self):
        return os.path.join(os.path.dirname(os.path.abspath(self.app.config_path)), "usage.json")

    def count(self):
        """Add up the volume of every client: the counters of WireGuard start at 0 with every new tunnel."""
        with self.lock:
            rows = (line.split() for line in self.wg.run("show", self.wg.interface, "transfer").splitlines())
            live = {row[0]: int(row[1]) + int(row[2]) for row in rows if len(row) == 3}
            config, changed, old = files.load(self.app.config_path), False, self.usage
            usage = {}
            for name, client in config["clients"].items():
                entry, now = dict(old.get(name) or {"used": 0, "seen": 0, "key": client["public_key"]}), live.get(client["public_key"])
                if now is not None:
                    seen = entry["seen"] if entry["key"] == client["public_key"] and now >= entry["seen"] else 0
                    entry.update(used=entry["used"] + now - seen, seen=now, key=client["public_key"])
                usage[name] = entry
                spent = bool(client.get("quota")) and entry["used"] >= client["quota"]
                if spent != bool(client.get("spent")):
                    client["spent"], changed = spent, True
            if usage != old:
                self.usage = usage
                files.save(self.usage_path(), usage)
            if changed:
                files.save(self.app.config_path, config)

    def tick(self):
        self.count()
        self.enforce()

    @staticmethod
    def allowed(client):
        return client.get("allowed") or (client["address"] + "/32" if client.get("address") else "")

    def access(self, name, blocked, until, quota=0, reset=False):
        """Switch a client off or on, or limit it. It keeps its key, address and settings."""
        self.lookup(name)
        if type(blocked) is not bool:
            raise Refused(400, "invalid blocked")
        limits = self.limits(until, quota)
        with self.lock:
            self.count()
            if reset is True:
                self.usage[name] = dict(self.usage[name], used=0)
                files.save(self.usage_path(), self.usage)
            config = files.load(self.app.config_path)
            config["clients"][name].update(limits, blocked=blocked)
            files.save(self.app.config_path, config)
            self.tick()

    def enforce(self):
        """WireGuard and its .conf file hold only the clients that may connect now."""
        with self.lock:
            config, text = files.load(self.app.config_path), self.conf()
            present, changed = peers_in(text), False
            for name, client in config["clients"].items():
                key, wanted = client["public_key"], self.active(client)
                if wanted == (key in present):
                    continue
                if wanted:
                    if not self.allowed(client):
                        continue
                    text = text.rstrip() + "\n\n# %s\n[Peer]\nPublicKey = %s\nAllowedIPs = %s\n" % (name, key, self.allowed(client))
                    self.save_conf(text)
                    self.wg.run("set", self.wg.interface, "peer", key, "allowed-ips", self.allowed(client))
                else:
                    client["allowed"], changed = present[key] or self.allowed(client), True
                    files.save(self.app.config_path, config)  # First: without it the address would be lost.
                    text = without_peer(text, key)
                    self.save_conf(text)
                    self.wg.run("set", self.wg.interface, "peer", key, "remove")
                log.info("%s: %s", name, "được kết nối lại" if wanted else "đã ngắt (tạm khóa, hết hạn hoặc hết dung lượng)")
            return changed

    def lookup(self, name):
        client = self.app.config()["clients"].get(name) if isinstance(name, str) else None
        if client is None:
            raise Refused(404, "Không có client này")
        return client

    def punch_code(self, name, new=False):
        """What a phone enters once before the gateway calls it. Made at first use for clients of earlier versions."""
        with self.lock:
            code = self.app.config()["clients"][name].get("punch_code")
            if code and not new:
                return code
            config = files.load(self.app.config_path)
            code = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(8))  # Easy to read and type.
            config["clients"][name]["punch_code"] = code
            files.save(self.app.config_path, config)
            return code

    def install_code(self, name):
        """In the install command of a client. It stays the same until the client is installed or gets a new key."""
        with self.lock:
            config = files.load(self.app.config_path)
            client = config["clients"].get(name) if isinstance(name, str) else None
            if client is None:
                raise Refused(404, "Không có client này")
            if client.get("agent"):
                raise Refused(409, "Máy này đã cài chương trình. Muốn cài lại: xóa rồi thêm mới")
            if not client.get("install_code"):
                client["install_code"] = secrets.token_urlsafe(24)
                files.save(self.app.config_path, config)
            return client["install_code"]

    def network(self):
        """The VPN range of this gateway."""
        found = re.search(r"(?m)^\s*Address\s*=\s*([0-9.]+/[0-9]+)", self.conf())
        if not found:
            raise Refused(500, "File cấu hình WireGuard không có Address IPv4")
        return ipaddress.ip_interface(found.group(1)).network

    def check_name(self, name):
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise Refused(400, "Tên chỉ gồm chữ không dấu, số, '-' và '_', tối đa 40 ký tự")
        if name in self.app.config()["clients"]:
            raise Refused(409, "Tên %s đã có" % name)

    def add(self, name, key, agent=False, app=False, private=None, limits=None):
        """Create the peer and return what the client needs, except its private key."""
        with self.lock:
            if name != "":
                self.check_name(name)
            config = files.load(self.app.config_path)
            if not isinstance(key, str) or not KEY.fullmatch(key):
                raise Refused(400, "Public key không hợp lệ")
            text = self.conf()
            if key == config["public_key"] or key in text or self.wg.peer(key) is not None:
                raise Refused(409, "Public key này đã được dùng")
            found = re.search(r"(?m)^\s*Address\s*=\s*([0-9.]+/[0-9]+)", text)
            if not found:
                raise Refused(500, "File cấu hình WireGuard không có Address IPv4")
            own = ipaddress.ip_interface(found.group(1))
            used = set(re.findall(r"[0-9]+(?:\.[0-9]+){3}", text + " " + self.wg.run("show", self.wg.interface, "allowed-ips") + " " +
                                  " ".join(self.allowed(c) for c in config["clients"].values())))  # Also of clients that are switched off.
            address = next((str(h) for h in own.network.hosts() if h != own.ip and str(h) not in used), None)
            if address is None:
                raise Refused(409, "Dải VPN đã hết địa chỉ")
            if name == "":  # No name given: after its address, as in /punch/3.
                name = "lht_tunnel_" + address.rpartition(".")[2]
                if name in config["clients"]:  # A range larger than /24.
                    name = "lht_tunnel_" + address.replace(".", "_")
                self.check_name(name)
            ports = {c["listen_port"] for c in config["clients"].values()}
            port = next(p for p in range(51821, 65536) if p not in ports)
            token = secrets.token_urlsafe(32)

            self.wg.run("set", self.wg.interface, "peer", key, "allowed-ips", address + "/32")
            try:
                self.save_conf(text.rstrip() + "\n\n# %s\n[Peer]\nPublicKey = %s\nAllowedIPs = %s/32\n" % (name, key, address))
                config["clients"][name] = {"public_key": key, "listen_port": port, "token_sha256": token_hash(token), "address": address, "agent": agent, "app": app}
                config["clients"][name].update(limits or {})
                if private:  # Phones only, so that their QR code can be shown again.
                    config["clients"][name]["private_key"] = private
                files.save(self.app.config_path, config)
            except OSError:
                self.wg.run("set", self.wg.interface, "peer", key, "remove")
                self.save_conf(text)
                raise
            return self.describe(config, name, "%s/%d" % (address, own.network.prefixlen), own, token)

    def describe(self, config, name, address, own, token=None):
        """What a client needs for its configuration, except its private key."""
        client = config["clients"][name]
        return {"name": name, "address": address, "network": str(own.network), "endpoint": config["endpoint"], "url": config["url"],
                "token": token, "interface": self.wg.interface, "listen_port": client["listen_port"],
                "server_public_key": config["public_key"], "server_address": str(own.ip)}

    def replace_key(self, name, key, private=None):
        """Give a client a new key at the same address and port. The device with the old key is cut off."""
        with self.lock:
            config, text = files.load(self.app.config_path), self.conf()
            client = config["clients"].get(name) if isinstance(name, str) else None
            if client is None:
                raise Refused(404, "Không có client này")
            if client.get("agent"):
                raise Refused(409, "Máy này dùng chương trình đã cài. Muốn cài lại: xóa rồi thêm mới")
            if not self.active(client):
                raise Refused(409, "Máy này đang bị khóa, hết hạn hoặc hết dung lượng. Mở lại trước rồi cấp QR mới")
            old = client["public_key"]
            allowed = next((s["address"] for s in self.status() if s["name"] == name), "")
            own = ipaddress.ip_interface(re.search(r"(?m)^\s*Address\s*=\s*([0-9.]+/[0-9]+)", text).group(1))
            if not allowed or text.count(old) != 1:
                raise Refused(409, "Máy này không khớp với cấu hình WireGuard. Hãy xóa rồi thêm lại")
            allowed = ",".join(allowed.replace(",", " ").split())
            address = allowed.split(",")[0].split("/")[0]
            self.save_conf(text.replace(old, key))
            client["public_key"] = key
            client.pop("private_key", None)
            if private:
                client["private_key"] = private
            client.pop("punch_code", None)  # The old device does not keep its access either,
            client.pop("install_code", None)  # and an install command works only once.
            files.save(self.app.config_path, config)
            self.wg.run("set", self.wg.interface, "peer", old, "remove")
            self.wg.run("set", self.wg.interface, "peer", key, "allowed-ips", allowed)
            return self.describe(config, name, "%s/%d" % (address, own.network.prefixlen), own)

    def adopt(self, name, key, app=False):
        """The installed program takes over a client made on the page: same address and limits, a key only that machine has."""
        with self.lock:
            if not isinstance(key, str) or not KEY.fullmatch(key):
                raise Refused(400, "Public key không hợp lệ")
            if key == self.app.config()["public_key"] or key in self.conf() or self.wg.peer(key) is not None:
                raise Refused(409, "Public key này đã được dùng")
            result, token = self.replace_key(name, key), secrets.token_urlsafe(32)
            config = files.load(self.app.config_path)
            client = config["clients"][name]
            client.update(token_sha256=token_hash(token), agent=True, app=app)
            client.pop("share", None)  # There is no QR code to show any more.
            files.save(self.app.config_path, config)
            return dict(result, token=token)

    def forget_key(self, name):
        """The device keeps its key; here nobody can read or show it any more."""
        with self.lock:
            self.lookup(name)
            config = files.load(self.app.config_path)
            client = config["clients"][name]
            if client.pop("private_key", None) is None:
                raise Refused(409, "Gateway không lưu khóa của máy này")
            client.pop("share", None)  # That page shows the QR code.
            files.save(self.app.config_path, config)

    def saved(self, name):
        """(description, private key) of a phone whose key was made here."""
        client = self.lookup(name)
        if not client.get("private_key"):
            raise Refused(409, "Máy này chưa có QR lưu sẵn. Bấm Cấp QR mới một lần để tạo")
        return self.describe_now(name), client["private_key"]

    def describe_now(self, name):
        """The description of a client that exists, at the address that it has in WireGuard."""
        allowed = next((s["address"] for s in self.status() if s["name"] == name), "")
        if not allowed:
            raise Refused(409, "Máy này không có trong WireGuard. Hãy xóa rồi thêm lại")
        found = re.search(r"(?m)^\s*Address\s*=\s*([0-9.]+/[0-9]+)", self.conf())
        own = ipaddress.ip_interface(found.group(1))
        address = allowed.replace(",", " ").split()[0].split("/")[0]
        return self.describe(self.app.config(), name, "%s/%d" % (address, own.network.prefixlen), own)

    def remove(self, name):
        with self.lock:
            config = files.load(self.app.config_path)
            client = config["clients"].pop(name, None) if isinstance(name, str) else None
            if client is None:
                raise Refused(404, "Không có client này")
            files.save(self.app.config_path, config)
            self.save_conf(without_peer(self.conf(), client["public_key"]))
            self.wg.run("set", self.wg.interface, "peer", client["public_key"], "remove")

    def status(self):
        fields = {}
        for field in ("latest-handshakes", "endpoints", "transfer", "allowed-ips"):
            rows = (line.split(None, 1) for line in self.wg.run("show", self.wg.interface, field).splitlines())
            fields[field] = {row[0]: row[1] for row in rows if len(row) == 2}
        result = []
        for name, client in self.app.config()["clients"].items():
            key = client["public_key"]
            received, sent = (int(n) for n in fields["transfer"].get(key, "0 0").split())
            endpoint = fields["endpoints"].get(key, "(none)")
            result.append({"name": name, "address": fields["allowed-ips"].get(key, "") or self.allowed(client), "active": self.active(client),
                           "blocked": bool(client.get("blocked")), "until": client.get("until", 0), "quota": client.get("quota", 0),
                           "spent": bool(client.get("spent")), "used": self.usage.get(name, {}).get("used", 0), "missing": key not in fields["allowed-ips"],
                           "endpoint": "" if endpoint == "(none)" else endpoint, "port": client["listen_port"], "agent": bool(client.get("agent")), "app": bool(client.get("app")),
                           "handshake": int(fields["latest-handshakes"].get(key, 0)), "rx": received, "tx": sent})
        return result


def wireguard_conf(client, private_key, internet=False, dns=""):
    """internet: send everything through the server. ::/0 too, or IPv6 traffic would go around the VPN."""
    lines = ["[Interface]", "PrivateKey = " + private_key, "Address = " + client["address"], "ListenPort = %d" % client["listen_port"]]
    if internet and dns:
        lines.append("DNS = " + dns)
    lines += ["", "[Peer]", "PublicKey = " + client["server_public_key"], "Endpoint = " + client["endpoint"],
              "AllowedIPs = " + ("0.0.0.0/0, ::/0" if internet else client["network"]), "PersistentKeepalive = 25", ""]
    return "\n".join(lines)
