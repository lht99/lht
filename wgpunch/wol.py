"""Wake-on-LAN: machines that are switched off, woken from the admin page.

The packet only counts inside the network of the machine, so the gateway sends it into every network that it
is connected to, and the installed clients do the same in theirs when they ask next.
"""
import ipaddress
import logging
import os
import re
import socket
import threading
import time

from . import files
from .server_common import Refused
from .wg import WgError

log = logging.getLogger("wol")
MOST = 200           # Machines in the list.
PORTS = (9, 7)
KEEP_SECONDS = 60    # The clients ask every 20 seconds.


def mac(text):
    digits = re.sub(r"[:.\s-]", "", text).lower() if isinstance(text, str) and len(text) < 40 else ""
    if not re.fullmatch(r"[0-9a-f]{12}", digits) or int(digits[:2], 16) & 1 or not int(digits, 16):
        raise Refused(400, "Địa chỉ MAC không đúng, ví dụ đúng: 00:11:32:AA:BB:CC")
    return ":".join(digits[i:i + 2] for i in range(0, 12, 2)).upper()


def packet(address):
    return b"\xff" * 6 + bytes.fromhex(address.replace(":", "")) * 16


def interfaces():
    """(address, prefix length) of the cards of this machine that know broadcasts."""
    if os.name == "nt":
        import win_adapters  # Beside the Windows programs.
        return [item for items in win_adapters.addresses().values() for item in items]
    from . import linux
    found = []
    for line in (linux.call("ip", "-o", "-4", "address", "show", "up") or "").splitlines():
        match = re.match(r"\d+:\s+([^\s@]+)\S*\s+inet ([0-9.]+)/(\d+)", line)
        if not match or re.fullmatch(r"docker\d+|br-[0-9a-f]{12}|docker_gwbridge", match.group(1)):
            continue
        try:
            with open("/sys/class/net/%s/flags" % match.group(1)) as handle:
                if int(handle.read(), 16) & 2:  # Not WireGuard.
                    found.append((match.group(2), int(match.group(3))))
        except OSError:  # Gone in the meantime.
            pass
    return found


def networks(skip):
    """broadcast address -> own address, of each private network but the VPN itself."""
    found = {}
    for address, length in interfaces():
        card = ipaddress.IPv4Interface("%s/%d" % (address, length))
        if length < 31 and card.ip.is_private and not card.ip.is_loopback and not card.ip.is_link_local and card.ip not in skip:
            found.setdefault(str(card.network.broadcast_address), address)
    return found


def send(address, skip):
    """Into every network of this machine; the broadcast addresses that worked."""
    data, sent = packet(mac(address)), []
    for target, own in networks(skip).items():
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.bind((own, 0))
                for _ in range(3):  # Nobody confirms it.
                    for port in PORTS:
                        sock.sendto(data, (target, port))
            sent.append(target)
        except OSError as exc:
            log.warning("Không gửi được WOL tới %s: %s", target, exc)
    return sent


def obey(answer, network):
    """On a client: what the gateway wants woken. Anything but a MAC address is ignored."""
    wanted = answer.get("wake", [])
    for address in wanted[:MOST] if isinstance(wanted, list) else []:
        try:
            log.info("WOL %s: %s", mac(address), ", ".join(send(address, ipaddress.ip_network(network, strict=False))) or "máy này không ở trong mạng LAN nào")
        except Exception as exc:  # Never in the way of the connection.
            log.warning("Không gửi được WOL: %s", exc)


def checked(items):
    """A list from a backup."""
    if not isinstance(items, list) or len(items) > MOST:
        raise Refused(400, "File sao lưu không hợp lệ: danh sách WOL")
    found = {}
    for item in items:
        if not isinstance(item, dict):
            raise Refused(400, "File sao lưu không hợp lệ: danh sách WOL")
        found[mac(item.get("mac"))] = clean_name(item.get("name"))
    return [{"name": name, "mac": address} for address, name in found.items()]


def clean_name(name):
    name = name.strip() if isinstance(name, str) else ""
    if not 1 <= len(name) <= 40 or not name.isprintable():
        raise Refused(400, "Hãy đặt tên máy, tối đa 40 ký tự")
    return name


class Wol:
    """On the gateway: the list, and what the clients still have to send."""

    def __init__(self, app):
        self.app, self.lock = app, threading.Lock()
        self.jobs, self.number, self.given, self.seen = [], 0, {}, {}

    def items(self):
        return self.app.config().get("wol", [])

    def change(self, work):
        with self.app.peers.lock:
            config = files.load(self.app.config_path)
            config["wol"] = sorted(work(config.get("wol", [])), key=lambda m: m["name"].lower())
            files.save(self.app.config_path, config)
        return {"machines": config["wol"]}

    def save(self, name, address):
        """A new machine, or another name for a known one."""
        name, address = clean_name(name), mac(address)

        def work(items):
            others = [m for m in items if m["mac"] != address]
            if len(others) >= MOST:
                raise Refused(409, "Danh sách đã đủ %d máy" % MOST)
            return others + [{"name": name, "mac": address}]
        return self.change(work)

    def remove(self, address):
        address = mac(address)
        return self.change(lambda items: [m for m in items if m["mac"] != address])

    def wake(self, address):
        address = mac(address)
        if address not in [m["mac"] for m in self.items()]:
            raise Refused(404, "Không có máy này trong danh sách")
        try:
            sent = send(address, self.app.peers.network())
        except (WgError, OSError) as exc:  # The clients can still do it.
            log.error("Không đọc được card mạng của gateway: %s", exc)
            sent = []
        with self.lock:
            now = time.monotonic()
            clients = sorted(n for n, at in self.seen.items() if now - at < KEEP_SECONDS and n in self.app.config()["clients"])
            if clients:
                self.number += 1
                self.jobs = [j for j in self.jobs if now - j[0] < KEEP_SECONDS] + [(now, self.number, address)]
        if not sent and not clients:
            raise Refused(409, "Gateway này không ở trong mạng LAN nào và chưa có client cài chương trình LHTunnel nào đang kết nối, nên không có nơi để gửi")
        log.info("WOL %s: %s; client: %s", address, ", ".join(sent) or "gateway không có LAN", ", ".join(clients) or "không có")
        return {"networks": sent, "clients": clients}

    def take(self, name):
        """For a client that asks: every request once."""
        with self.lock:
            now, last = time.monotonic(), self.given.get(name, 0)
            self.seen[name], self.given[name] = now, self.number
            return list(dict.fromkeys(a for at, number, a in self.jobs if number > last and now - at < KEEP_SECONDS))
