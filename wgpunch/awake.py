"""Whether a machine came up after Wake-on-LAN, and the list of what was sent.

The gateway pings it for five minutes. Without a given IP it is looked for by its MAC address in the LANs of the
gateway. Many computers do not answer a ping, but every one that is on answers ARP, so that counts as well.
While it does not answer, the packet is sent again: a few times and far apart, never as a flood.
"""
import copy
import logging
import os
import re
import secrets
import select
import socket
import struct
import subprocess
import threading
import time

from . import files

log = logging.getLogger("wol")
CHECK_SECONDS, ROUND_SECONDS = 300, 5
AGAIN = (20, 60, 120, 200)  # Seconds after the click.
SWEEP_ROUNDS = 4     # Looking for a MAC address in the whole LAN: not in every round.
SWEEP_MOST = 256     # Addresses of one LAN; the table of the kernel only holds about a thousand.
KEPT = 50
ENDED = {"waiting": "unknown", "blind": "unseen"}  # After a restart nobody looks any more.


def checksum(data):
    total = sum(struct.unpack("!%dH" % (len(data) // 2), data))
    total = (total >> 16) + (total & 0xffff)
    return ~(total + (total >> 16)) & 0xffff


def ping(addresses, seconds=1.5):
    """Those that answer, all asked at the same time."""
    addresses = set(addresses)
    if not addresses:
        return set()
    if os.name == "nt":
        jobs = {a: subprocess.Popen(["ping.exe", "-n", "1", "-w", str(int(seconds * 1000)), a], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW) for a in addresses}
        return {a for a, job in jobs.items() if b"TTL=" in job.communicate()[0]}  # "Unreachable" also ends with 0.
    found, number = set(), secrets.randbits(16)
    head = struct.pack("!BBHHH", 8, 0, 0, number, 1)
    packet = struct.pack("!BBHHH", 8, 0, checksum(head + b"lhtunnel"), number, 1) + b"lhtunnel"
    with socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP) as sock:
        for address in addresses:
            try:
                sock.sendto(packet, (address, 0))
            except OSError:  # No way there now.
                pass
        end = time.monotonic() + seconds
        while found != addresses:
            left = end - time.monotonic()
            if left <= 0 or not select.select([sock], [], [], left)[0]:
                break
            data, source = sock.recvfrom(1500)
            start = (data[0] & 15) * 4
            if source[0] in addresses and data[start:start + 1] == b"\0" and data[start + 4:start + 6] == struct.pack("!H", number):
                found.add(source[0])
    return found


def neighbours():
    """MAC address -> {IP: whether it answered just now}, as this machine knows them."""
    found = {}
    if os.name == "nt":  # Windows does not say how old they are.
        text = subprocess.run(["arp.exe", "-a"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW).stdout.decode("ascii", "ignore")
        rows = [(ip, mac.replace("-", ":"), False) for ip, mac in re.findall(r"(?m)^\s+([0-9.]+)\s+((?:[0-9a-f]{2}-){5}[0-9a-f]{2})\s", text)]
    else:
        from . import linux
        rows = [(ip, mac, state == "REACHABLE") for ip, mac, state in
                re.findall(r"(?m)^([0-9.]+) .*?lladdr ([0-9a-f:]{17}).* ([A-Z]+)\s*$", linux.call("ip", "-4", "neigh", "show", quiet=True) or "")]
    for ip, mac, fresh in rows:
        found.setdefault(mac.upper(), {})[ip] = fresh
    return found


def sweep(networks):
    """One empty packet to every address of these LANs, so that the machine asks for their MAC addresses."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        for network in networks:
            for address in network.hosts() if network.num_addresses <= SWEEP_MOST else ():
                try:
                    sock.sendto(b"", (str(address), 9))
                except OSError:
                    pass


class Watch:
    """The list of what was sent, with what became of it: waiting, on, already, silent, again, unknown;
    blind and then unseen for a machine that this gateway cannot ask."""

    def __init__(self, folder):
        self.path, self.lock, self.pending, self.running = os.path.join(folder, "wol-history.json"), threading.RLock(), [], False
        saved = files.load(self.path, [])
        self.history = [dict(e, state=ENDED.get(e.get("state"), e.get("state"))) for e in saved if isinstance(e, dict)] if isinstance(saved, list) else []

    def items(self):
        with self.lock:
            return copy.deepcopy(self.history[::-1])

    def finish(self, job, state, ip=""):
        with self.lock:
            if job not in self.pending:
                return
            self.pending.remove(job)
            job["entry"].update(state=state, ip=ip or job["entry"]["ip"], seconds=int(time.monotonic() - job["start"]))
            files.save(self.path, self.history)
        log.info("WOL %s: %s %s", job["entry"]["mac"], state, ip)

    def add(self, machine, places, networks, again):
        """networks: the LANs of this gateway, to look for the machine when its IP was not given. again: sends once more and says where."""
        entry = {"id": max([e.get("id", 0) for e in self.history], default=0) + 1, "at": int(time.time()), "name": machine["name"], "mac": machine["mac"],
                 "places": places, "state": "waiting" if machine["ip"] or networks else "blind", "ip": machine["ip"], "seconds": 0}
        with self.lock:
            for job in [j for j in self.pending if j["entry"]["mac"] == entry["mac"]]:
                self.finish(job, "again")
            self.history = (self.history + [entry])[-KEPT:]
            files.save(self.path, self.history)
            self.pending.append({"entry": entry, "start": time.monotonic(), "round": 0, "trust": False, "given": machine["ip"], "networks": networks, "again": again, "due": list(AGAIN)})
            if not self.running:
                self.running = True
                threading.Thread(target=self.run, daemon=True).start()
            return copy.deepcopy(entry)

    def run(self):
        while True:
            began = time.monotonic()
            with self.lock:
                jobs = list(self.pending)
                if not jobs:
                    self.running = False
                    return
            try:
                self.look([j for j in jobs if j["entry"]["state"] == "waiting"])
            except Exception as exc:  # The next round tries again; the end comes all the same.
                log.warning("Chưa kiểm tra được máy đã bật: %s", exc)
            for job in jobs:
                self.repeat(job)
            time.sleep(max(0.2, ROUND_SECONDS - (time.monotonic() - began)))

    def repeat(self, job):
        """Another packet when it is time and nothing answered yet; the end after five minutes."""
        after, blind = time.monotonic() - job["start"], job["entry"]["state"] == "blind"
        if after > CHECK_SECONDS or (blind and not job["due"]):
            return self.finish(job, "unseen" if blind else "silent")
        if job not in self.pending or not job["due"] or after < job["due"][0]:
            return
        job["due"].pop(0)
        try:
            places = job["again"]()
        except Exception as exc:
            log.warning("Chưa gửi lại được WOL: %s", exc)
            return
        with self.lock:
            known = {p["to"]: p for p in job["entry"]["places"]}
            for place in places:
                old = known.get(place["to"])
                if old:
                    old.update(times=old["times"] + place["times"], ip=place["ip"] or old["ip"])
                else:
                    job["entry"]["places"].append(place)
            files.save(self.path, self.history)

    def look(self, jobs):
        """One round for all that wait."""
        if not jobs:
            return
        table = neighbours()
        lost = [j for j in jobs if not j["given"] and j["round"] % SWEEP_ROUNDS == 0]
        if lost:
            sweep({n for j in lost for n in j["networks"]})
            time.sleep(1)
            table = neighbours()
        where = [{j["given"]} if j["given"] else set(table.get(j["entry"]["mac"], {})) for j in jobs]
        alive = ping({ip for ips in where for ip in ips})
        table = neighbours()
        for job, ips in zip(jobs, where):
            answered = sorted(ips & alive)
            fresh = [ip for ip, now in table.get(job["entry"]["mac"], {}).items() if now]
            first, job["round"] = job["round"] == 0, job["round"] + 1
            if answered:  # Nothing starts within the first seconds.
                self.finish(job, "already" if first else "on", answered[0])
            elif not fresh:
                job["trust"] = True
            elif job["trust"]:  # A card that answers ARP while its machine sleeps was there from the start.
                self.finish(job, "on", fresh[0])
