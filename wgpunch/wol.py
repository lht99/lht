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
MOST_TARGETS = 10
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


def is_lan(card, public):
    """Some LANs use addresses that belong to the Internet, such as 11.11.11.0/24. Then this machine is seen
    from outside with another IP, one of `public`; a card on the Internet itself has that IP or its network."""
    if card.ip.is_loopback or card.ip.is_link_local or card.ip.is_multicast:
        return False
    return card.ip.is_private or bool(card.ip.is_global and public and not any(ip in card.network for ip in public))


def networks(skip, public=()):
    """broadcast address -> own address, of each LAN but the VPN itself. public: the IPs that others see this machine with."""
    found, public = {}, addresses(public)
    for address, length in interfaces():
        card = ipaddress.IPv4Interface("%s/%d" % (address, length))
        if length < 31 and card.ip not in skip and is_lan(card, public):
            found.setdefault(str(card.network.broadcast_address), address)
    return found


def addresses(items):
    """Those that are IPv4 addresses."""
    found = []
    for item in items:
        try:
            found.append(ipaddress.IPv4Address(item))
        except ValueError:
            pass
    return found


def shout(data, target, ports, own=""):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind((own, 0))
        for _ in range(3):  # Nobody confirms it.
            for port in ports:
                sock.sendto(data, (target, port))


def send(address, skip, public=()):
    """Into every network of this machine; the broadcast addresses that worked."""
    data, sent = packet(mac(address)), []
    for target, own in networks(skip, public).items():
        try:
            shout(data, target, PORTS, own)
            sent.append(target)
        except OSError as exc:
            log.warning("Không gửi được WOL tới %s: %s", target, exc)
    return sent


def targets(text):
    """Where the owner also wants it sent: "IP", "IP:port" or "network/length", as a clean list."""
    found, wrong = [], Refused(400, "Nơi gửi phải là IP, IP:port hoặc mạng, ví dụ 113.20.10.5:9 hoặc 192.168.5.0/24, cách nhau bằng dấu phẩy")
    if not isinstance(text, str) or len(text) > 500:
        raise wrong
    for item in text.replace(",", " ").split():
        match = re.fullmatch(r"([0-9.]{7,15})(?::([0-9]{1,5})|/([0-9]{1,2}))?", item)
        try:
            ip = ipaddress.IPv4Address(match.group(1))
            if match.group(3):
                network = ipaddress.ip_network("%s/%s" % (ip, match.group(3)), strict=False)
                if not 16 <= network.prefixlen <= 30:
                    raise ValueError
                item, ip = str(network), network.broadcast_address
            elif match.group(2):
                if not 1 <= int(match.group(2)) <= 65535:
                    raise ValueError
                item = "%s:%d" % (ip, int(match.group(2)))
        except (AttributeError, ValueError):
            raise wrong
        if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
            raise wrong
        if item not in found:
            found.append(item)
    if len(found) > MOST_TARGETS:
        raise Refused(400, "Tối đa %d nơi gửi" % MOST_TARGETS)
    return found


def send_to(address, items):
    """To the places that the owner entered; those that worked."""
    data, sent = packet(mac(address)), []
    for item in items:
        host, _, port = item.partition(":")
        try:
            shout(data, str(ipaddress.ip_network(host).broadcast_address), (int(port),) if port else PORTS)  # Of one IP: the IP itself.
            sent.append(item)
        except (OSError, ValueError) as exc:
            log.warning("Không gửi được WOL tới %s: %s", item, exc)
    return sent


def obey(answer, network):
    """On a client: what the gateway wants woken. Anything but a MAC address is ignored."""
    wanted, public = answer.get("wake", []), answer.get("public")
    for address in wanted[:MOST] if isinstance(wanted, list) else []:
        try:
            address = mac(address)
            sent = send(address, ipaddress.ip_network(network, strict=False), [public] if isinstance(public, str) else [])
            log.info("WOL %s: %s", address, ", ".join(sent) or "máy này không ở trong mạng LAN nào")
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

    def places(self):
        """For the page: the machines, the LANs of this gateway and what the owner entered."""
        try:
            lans = list(networks(self.app.peers.network(), self.public()))
        except Exception as exc:  # The list is shown all the same.
            log.error("Không đọc được card mạng của gateway: %s", exc)
            lans = []
        return {"machines": self.items(), "networks": lans, "targets": self.app.config().get("wol_targets", [])}

    def public(self):
        return self.app.config()["endpoint"].rpartition(":")[0], self.app.phones.egress

    def save_targets(self, text):
        found = targets(text)
        with self.app.peers.lock:
            config = files.load(self.app.config_path)
            config["wol_targets"] = found
            files.save(self.app.config_path, config)
        return {"targets": found}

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
            sent = send(address, self.app.peers.network(), self.public())
        except (WgError, OSError) as exc:  # The clients can still do it.
            log.error("Không đọc được card mạng của gateway: %s", exc)
            sent = []
        extra = send_to(address, self.app.config().get("wol_targets", []))
        with self.lock:
            now = time.monotonic()
            clients = sorted(n for n, at in self.seen.items() if now - at < KEEP_SECONDS and n in self.app.config()["clients"])
            if clients:
                self.number += 1
                self.jobs = [j for j in self.jobs if now - j[0] < KEEP_SECONDS] + [(now, self.number, address)]
        if not sent and not extra and not clients:
            raise Refused(409, "Gateway này không ở trong mạng LAN nào và chưa có client cài chương trình LHTunnel nào đang kết nối, nên không có nơi để gửi. Hãy nhập mạng hoặc IP ở mục Nơi gửi lệnh")
        log.info("WOL %s: %s; client: %s", address, ", ".join(sent + extra) or "gateway không có LAN", ", ".join(clients) or "không có")
        return {"networks": sent, "targets": extra, "clients": clients}

    def take(self, name):
        """For a client that asks: every request once."""
        with self.lock:
            now, last = time.monotonic(), self.given.get(name, 0)
            self.seen[name], self.given[name] = now, self.number
            return list(dict.fromkeys(a for at, number, a in self.jobs if number > last and now - at < KEEP_SECONDS))
