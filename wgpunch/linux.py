"""Routes and firewall rules on Linux, for both modes."""
import logging
import os
import re
import subprocess
import threading

from .client import System
from .wg import WgError

log = logging.getLogger("linux")
MARK = TABLE = "51888"
RULES = ("30880", "30881")  # Priorities of the two routing rules of a client.


def call(*command, quiet=False):
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    if result.returncode and not quiet:
        raise WgError("%s: %s" % (" ".join(command[:4]), result.stderr.strip()))
    return None if result.returncode else result.stdout.strip()


def exists(interface):
    return os.path.exists("/sys/class/net/" + interface)


def switch(name):
    """A kernel setting. A container may only read it; docker.sh sets it on the host."""
    path = "/proc/sys/" + name
    try:
        with open(path) as handle:
            if handle.read().strip() == "1":
                return
        with open(path, "w") as handle:
            handle.write("1")
    except OSError:
        log.warning("Chưa bật được %s. Chạy trên máy chủ: sudo sysctl -w %s=1", name, name.replace("/", "."))


# --- Gateway

def gateway_rules(interface, network, card, udp):
    """(table, chain, how to add, rule): devices come in, reach each other and the Internet."""
    clamp = "-p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu"
    return [("filter", "INPUT", "-I", "-p udp --dport %s -j ACCEPT" % udp),
            ("nat", "POSTROUTING", "-A", "-s %s -o %s -j MASQUERADE" % (network, card)),
            ("filter", "FORWARD", "-I", "-i %s -o %s -j ACCEPT" % (interface, card)),
            ("filter", "FORWARD", "-I", "-i %s -o %s -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT" % (card, interface)),
            ("filter", "FORWARD", "-I", "-i %s -o %s -j ACCEPT" % (interface, interface)),
            # The metadata service of a cloud machine gives its credentials to whoever asks from inside.
            ("mangle", "PREROUTING", "-A", "-i %s -d 169.254.0.0/16 -j DROP" % interface),
            ("mangle", "FORWARD", "-A", "-o %s %s" % (interface, clamp)),
            ("mangle", "FORWARD", "-A", "-i %s %s" % (interface, clamp))]


def apart_rule(interface):
    """Clients do not reach each other. This table is asked before the one where forwarding is allowed."""
    return "mangle", "FORWARD", "-I", "-i %s -o %s -j DROP" % (interface, interface)


changed = threading.Event()  # Set by the settings page: the rules follow at once.


def firewall():
    """The iptables of this machine: old kernels and NAS systems only know the legacy one."""
    works = [name for name in ("iptables", "iptables-legacy") if call(name, "-w", "-t", "nat", "-S", quiet=True) is not None]
    if not works:
        raise WgError("iptables không chạy được trên máy này")
    return next((name for name in works if "DOCKER" in call(name, "-w", "-t", "nat", "-S")), works[0])


def ensure(rules):
    """Add what is missing: (how many were added, what this kernel refused)."""
    program, added, refused = firewall(), 0, []
    for table, chain, how, rule in rules:
        base, forms = [program, "-w", "-t", table], [rule, rule.replace("-m conntrack --ctstate", "-m state --state")]
        if any(call(*(base + ["-C", chain] + form.split()), quiet=True) is not None for form in forms):
            continue
        if any(call(*(base + [how, chain] + form.split()), quiet=True) is not None for form in forms):
            added += 1
        else:
            refused.append("%s %s" % (chain, rule))
    return added, refused


def remove(rules):
    program = firewall()
    for table, chain, _, rule in rules:
        for form in {rule, rule.replace("-m conntrack --ctstate", "-m state --state")}:
            for _ in range(20):
                if call(*([program, "-w", "-t", table, "-D", chain] + form.split()), quiet=True) is None:
                    break


def rename(old, new, network, udp):
    """The running tunnel gets another name; its key, port and peers stay. Devices reconnect by themselves."""
    if exists(old):
        call("ip", "link", "set", "dev", old, "down")
        try:
            call("ip", "link", "set", "dev", old, "name", new)
        except WgError:
            call("ip", "link", "set", "dev", old, "up")
            raise
        call("ip", "link", "set", "dev", new, "up")
    try:
        remove([r for r in gateway_rules(old, network, outside(), udp) + [apart_rule(old)] if old in r[3].split()])
    except WgError:
        return  # keep_rules reports it.


def outside():
    found = re.search(r"\bdev (\S+)", call("ip", "-4", "route", "show", "default"))
    if not found:
        raise WgError("không tìm thấy card mạng ra Internet")
    return found.group(1)


def keep_rules(interface, network, udp, apart):
    """For ever: another program may flush the firewall, or the network card may change. apart(): whether clients must not reach each other."""
    failed = ""
    while True:
        changed.clear()
        try:
            refused = []
            if apart():  # First, so that nothing passes between the clients at the start.
                refused = ensure([apart_rule(interface)])[1]
            else:
                remove([apart_rule(interface)])
            added, more = ensure(gateway_rules(interface, network, outside(), udp))
            refused += more
            if added:
                log.info("Đã thêm %d rule chuyển tiếp cho %s", added, interface)
            if refused and str(refused) != failed:
                log.error("Máy này không nhận các rule: %s", "; ".join(refused))
            failed = str(refused) if refused else ""
        except (WgError, OSError) as exc:
            if str(exc) != failed:
                log.error("Chưa đặt được rule chuyển tiếp: %s", exc)
            failed = str(exc)
        changed.wait(30)


# --- Client

class LinuxClient(System):
    """Its own interface; with "internet" everything leaves through it, except its own packets and the LAN."""
    manages = True

    def up(self, config):
        name, settings = self.wg.interface, config["settings"]
        if not exists(name):
            call("ip", "link", "add", "dev", name, "type", "wireguard")
        self.wg.run("setconf", name, "/dev/stdin", input=(
            "[Interface]\nPrivateKey = %s\nListenPort = %d\nFwMark = %s\n[Peer]\nPublicKey = %s\nEndpoint = %s\nAllowedIPs = %s\nPersistentKeepalive = 25\n" % (
                config["private_key"], config["listen_port"], MARK, config["server_public_key"], settings["endpoint"], self.allowed(config))))
        call("ip", "-4", "address", "replace", config["address"], "dev", name)
        call("ip", "link", "set", "mtu", "1420", "up", "dev", name)
        self.routes(settings["internet"])

    @staticmethod
    def allowed(config):
        return "0.0.0.0/0, ::/0" if config["settings"]["internet"] else config["network"]

    def apply(self, config):
        self.wg.run("set", self.wg.interface, "peer", config["server_public_key"], "endpoint", config["settings"]["endpoint"],
                    "allowed-ips", self.allowed(config).replace(" ", ""))
        self.routes(config["settings"]["internet"])

    def routes(self, internet):
        for family in ("-4", "-6"):
            for number in RULES:
                while call("ip", family, "rule", "del", "pref", number, quiet=True) is not None:
                    pass
            if not internet:
                continue
            try:
                call("ip", family, "route", "replace", "default", "dev", self.wg.interface, "table", TABLE)
                call("ip", family, "rule", "add", "pref", RULES[1], "not", "fwmark", MARK, "table", TABLE)
                call("ip", family, "rule", "add", "pref", RULES[0], "table", "main", "suppress_prefixlength", "0")
            except WgError as exc:
                if family == "-4":
                    raise
                log.info("Máy này không có IPv6: %s", exc)
        if internet:
            switch("net/ipv4/conf/all/src_valid_mark")

    def down(self):
        self.routes(False)
        call("ip", "link", "del", "dev", self.wg.interface, quiet=True)
