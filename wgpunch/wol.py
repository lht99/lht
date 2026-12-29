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
from .awake import Watch
from .server_common import Refused

log = logging.getLogger("wol")
MOST = 200           # Machines in the list.
MOST_TARGETS = 10    # Of one machine.
LOOKUP_SECONDS = 4
EVERYBODY = "255.255.255.255"  # Never passes a router, and leaves through the card whose address the socket has.
PORTS = (9, 7)
KEEP_SECONDS = 60    # The clients ask every 20 seconds.


def mac(text):
    digits = re.sub(r"[:.\s-]", "", text).lower() if isinstance(text, str) and len(text) < 40 else ""
    if not re.fullmatch(r"[0-9a-f]{12}", digits) or int(digits[:2], 16) & 1 or not int(digits, 16):
        raise Refused(400, "Địa chỉ MAC không đúng, ví dụ đúng: 00:11:32:AA:BB:CC")
    return ":".join(digits[i:i + 2] for i in range(0, 12, 2)).upper()


def packet(address):
    """AMD's Magic Packet: six times FF, the MAC address sixteen times, 102 bytes."""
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
        if not match or re.fullmatch(r"docker\d+|br-[0-9a-f]{12}|docker_gwbridge|docker-[0-9a-f]+|veth.*", match.group(1)):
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


def cards(skip, public=()):
    """The cards of this machine in a LAN, but the VPN itself. public: the IPs that others see this machine with."""
    public, found = addresses(public), [ipaddress.IPv4Interface("%s/%d" % item) for item in interfaces()]
    return [c for c in found if c.network.prefixlen < 31 and c.ip not in skip and is_lan(c, public)]


def networks(skip, public=()):
    """broadcast address -> own address, of each LAN."""
    found = {}
    for card in cards(skip, public):
        found.setdefault(str(card.network.broadcast_address), str(card.ip))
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


def usable(ip):
    return not (ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved)


def targets(text):
    """What the owner entered, as a clean list: "IP", "name", either with ":port", or "network/length"."""
    found, wrong = [], Refused(400, "Nơi gửi phải là IP, tên miền DDNS (thêm :port nếu cần) hoặc mạng, ví dụ 113.20.10.5:9, nha.ddns.net:9, 192.168.5.0/24, cách nhau bằng dấu phẩy")
    if not isinstance(text, str) or len(text) > 500:
        raise wrong
    for item in text.replace(",", " ").split():
        match = re.fullmatch(r"([A-Za-z0-9.-]{1,253})(?::([0-9]{1,5})|/([0-9]{1,2}))?", item)
        if not match:
            raise wrong
        host, port, length = match.group(1).lower(), match.group(2), match.group(3)
        try:
            if re.fullmatch(r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]", host) and not length:
                ip = None  # Looked up at every sending: the address of such a name changes.
            else:
                ip = ipaddress.IPv4Address(host)
            if length:
                network = ipaddress.ip_network("%s/%s" % (ip, length), strict=False)
                host, ip = str(network), network.broadcast_address
                if not 16 <= network.prefixlen <= 30:
                    raise ValueError
            if port and not 1 <= int(port) <= 65535:
                raise ValueError
        except ValueError:
            raise wrong
        if ip is not None and not usable(ip) and host != EVERYBODY:
            raise wrong
        item = "%s:%d" % (host, int(port)) if port else host
        if item not in found:
            found.append(item)
    if len(found) > MOST_TARGETS:
        raise Refused(400, "Tối đa %d nơi gửi cho một máy" % MOST_TARGETS)
    return found


def lookup(name):
    """The IPv4 address of a name now. The system may take very long to say that there is none."""
    found = []

    def ask():
        try:
            found.extend(row[4][0] for row in socket.getaddrinfo(name, None, socket.AF_INET, socket.SOCK_DGRAM))
        except (OSError, UnicodeError):
            pass
    thread = threading.Thread(target=ask, daemon=True)
    thread.start()
    thread.join(LOOKUP_SECONDS)
    good = [ip for ip in list(found) if usable(ipaddress.IPv4Address(ip))]
    if not good:
        raise OSError("không tìm được IPv4 của tên miền")
    return good[0]


def send_to(address, items, lans=(), alone=False):
    """To the places that the owner entered: [{"to", "ip", "times", "ping", "near"}], times 0 where it failed.
    ping: the IP to ask whether the machine is on, empty for a whole network. near: that is the machine itself; elsewhere it may be the router.
    lans: the cards of this machine in its LANs. alone: nothing else goes into these LANs."""
    data, result = packet(mac(address)), []
    for item in items:
        host, _, port = item.partition(":")
        place, ports = {"to": item, "ip": "", "times": 0, "ping": "", "near": False}, (int(port),) if port else PORTS
        try:
            if re.fullmatch(r"[0-9./]+", host):
                target = str(ipaddress.ip_network(host).broadcast_address)  # Of one IP: the IP itself.
            else:
                target = place["ip"] = lookup(host)
            ip = ipaddress.IPv4Address(target)
            home = next((c for c in lans if ip in c.network), None)
            if "/" not in host and not target.endswith(".255") and not (home and ip == home.network.broadcast_address):  # Never a broadcast address.
                place.update(ping=target, near=bool(home) or ip.is_private)
            for card in lans if target == EVERYBODY and lans else (None,):
                shout(data, target, ports, str(card.ip) if card else "")
            if home and alone and place["ping"]:  # Nobody finds the IP of a machine that is off: its whole LAN has to hear it.
                shout(data, str(home.network.broadcast_address), ports, str(home.ip))
            place["times"] = 1
        except (OSError, ValueError) as exc:
            log.warning("Không gửi được WOL tới %s: %s", item, exc)
        result.append(place)
    return result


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


def machine(name, address, auto=True, places=""):
    """One of the list. auto: into the LANs of the gateway and of the clients; places: what the owner entered, which is pinged too."""
    if type(auto) is not bool:
        raise Refused(400, "invalid auto")
    places = targets(places)
    if not auto and not places:
        raise Refused(400, "Hãy chọn IP tự nhận hoặc nhập IP máy muốn bật")
    return {"name": clean_name(name), "mac": mac(address), "auto": auto, "targets": places}


def joined(places, ips):
    """1.7.3 had the IPs to ping apart from the places."""
    known = [p.partition(":")[0] for p in places]
    return (places + [ip for ip in ips if ip not in known])[:MOST_TARGETS]


def checked(items, common=""):
    """A list from a backup. common: the places that 1.7.2 kept for all machines together."""
    bad = Refused(400, "File sao lưu không hợp lệ: danh sách WOL")
    if not isinstance(items, list) or len(items) > MOST:
        raise bad
    found = {}
    for item in items:
        if not isinstance(item, dict):
            raise bad
        places, ips = item.get("targets", []), item.get("ips", [])
        if not all(isinstance(part, list) and all(isinstance(p, str) for p in part) for part in (places, ips)):
            raise bad
        new = machine(item.get("name"), item.get("mac"), item.get("auto", True), " ".join(joined(places, ips)) if "targets" in item else common)
        found[new["mac"]] = new
    return list(found.values())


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
        self.watch = Watch(os.path.dirname(os.path.abspath(app.config_path)))

    def items(self):
        return self.complete(self.app.config())

    @staticmethod
    def complete(config):
        """Machines of earlier versions in the form of today."""
        return [{"name": m["name"], "mac": m["mac"], "auto": m.get("auto", True), "targets": joined(m.get("targets", config.get("wol_targets", [])), m.get("ips", []))} for m in config.get("wol", [])]

    def lans(self):
        try:
            return cards(self.app.peers.network(), self.public())
        except Exception as exc:  # The rest works all the same.
            log.error("Không đọc được card mạng của gateway: %s", exc)
            return []

    def places(self):
        """For the page: the machines, the LANs of this gateway and what was sent."""
        return {"machines": self.items(), "networks": sorted({str(c.network.broadcast_address) for c in self.lans()}), "history": self.watch.items(), "now": int(time.time())}

    def public(self):
        return self.app.config()["endpoint"].rpartition(":")[0], self.app.phones.egress

    def change(self, work):
        with self.app.peers.lock:
            config = files.load(self.app.config_path)
            config["wol"] = sorted(work(self.complete(config)), key=lambda m: m["name"].lower())
            config.pop("wol_targets", None)  # Now with each machine.
            files.save(self.app.config_path, config)
        return {"machines": config["wol"]}

    def save(self, name, address, auto=True, places="", old=None):
        """A new machine, or a changed one: the one with this MAC address, or with `old` when the address itself changes."""
        new = machine(name, address, auto, places)
        gone = {new["mac"]} | ({mac(old)} if old else set())

        def work(items):
            others = [m for m in items if m["mac"] not in gone]
            if len(others) >= MOST:
                raise Refused(409, "Danh sách đã đủ %d máy" % MOST)
            return others + [new]
        return self.change(work)

    def remove(self, address):
        address = mac(address)
        return self.change(lambda items: [m for m in items if m["mac"] != address])

    def wake(self, address):
        """One click: to every place of this machine."""
        address = mac(address)
        found = next((m for m in self.items() if m["mac"] == address), None)
        if found is None:
            raise Refused(404, "Không có máy này trong danh sách")
        places = self.fire(found)
        done = [p for p in places if p["times"]]
        if not done:
            raise Refused(409, "Không gửi được tới nơi nào. Bấm Sửa, kiểm tra IP hoặc tên miền để gửi" if places else
                          "Không có nơi nào để gửi: gateway này không ở trong mạng LAN và không có client nào đang kết nối. Bấm Sửa rồi nhập IP để gửi")
        log.info("WOL %s: %s", address, ", ".join(p["to"] for p in done))
        entry = self.watch.add(found, places, lambda: self.fire(found))
        return {"networks": [p["to"] for p in done if p.get("lan")], "clients": [p["to"] for p in done if p.get("client")], "entry": entry}

    def fire(self, found):
        """Once to every place of a machine: [{"to", "ip", "times", "lan" or "client" or as in send_to}]."""
        address, places = found["mac"], []
        if found["auto"]:
            try:
                places = [{"to": to, "ip": "", "times": 1, "lan": True} for to in send(address, self.app.peers.network(), self.public())]
            except Exception as exc:  # The clients can still do it.
                log.error("Không đọc được card mạng của gateway: %s", exc)
            with self.lock:
                now = time.monotonic()
                clients = sorted(n for n, at in self.seen.items() if now - at < KEEP_SECONDS and n in self.app.config()["clients"])
                if clients:
                    self.number += 1
                    self.jobs = [j for j in self.jobs if now - j[0] < KEEP_SECONDS] + [(now, self.number, address)]
            places += [{"to": name, "ip": "", "times": 1, "client": True} for name in clients]
        return places + send_to(address, found["targets"], self.lans(), not found["auto"])

    def take(self, name):
        """For a client that asks: every request once."""
        with self.lock:
            now, last = time.monotonic(), self.given.get(name, 0)
            self.seen[name], self.given[name] = now, self.number
            return list(dict.fromkeys(a for at, number, a in self.jobs if number > last and now - at < KEEP_SECONDS))
