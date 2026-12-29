"""Clients that reach each other without going through the gateway.

The gateway knows the address of every client. It tells two installed programs about each other at the same
time, both send, and so both NATs open. Until packets arrive from the other side, and as soon as they stop,
the traffic between the two goes through the gateway as before: only the route of WireGuard changes.
"""
import ipaddress
import logging
import re
import threading
import time

from . import wol
from .http import ApiError
from .server_common import Refused
from .wg import WgError

log = logging.getLogger("direct")
KEY = re.compile(r"[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=")
MOST = 32             # Peers per client.

# --- Gateway

FRESH_SECONDS = 60    # A client that asked within this time is there.
TRY_SECONDS = 75      # Both ask every 20 seconds, so they send at the same time for most of this.
AGAIN_SECONDS = 300


def public(endpoint):
    try:
        return ipaddress.IPv4Address(endpoint.rpartition(":")[0]).is_global
    except ValueError:
        return False


def in_lan(address):
    try:
        ip = ipaddress.IPv4Address(address)
    except (ValueError, TypeError):
        return ""
    return str(ip) if ip.is_private and not (ip.is_loopback or ip.is_link_local or ip.is_unspecified) else ""


class Pairs:
    def __init__(self, app):
        self.app, self.lock, self.seen, self.pairs = app, threading.Lock(), {}, {}
        self.cut = {}  # name -> when it last said that it does not reach the Internet through this gateway

    def internet(self, name, works):
        if works is False:
            self.cut[name] = time.monotonic()
        else:
            self.cut.pop(name, None)

    def offline(self, name):
        return time.monotonic() - self.cut.get(name, float("-inf")) < FRESH_SECONDS

    def ask(self, name, ip, lan, live, quick=False):
        """What this client should know about the others now. live: the start of the keys that it hears directly.
        quick: it sends every few seconds, so that the others need not wait long before they call it silent."""
        if not isinstance(live, list) or len(live) > MOST or any(not isinstance(k, str) for k in live):
            raise Refused(400, "invalid live")
        config, now = self.app.config(), time.monotonic()
        states = {s["name"]: s for s in self.app.peers.status()}
        with self.lock:
            self.seen = {n: s for n, s in self.seen.items() if now - s["at"] < FRESH_SECONDS and n in states}
            self.pairs = {p: v for p, v in self.pairs.items() if p <= set(states)}
            if config.get("clients_apart") or name not in states:
                self.seen.pop(name, None)
                return []
            state = states[name]
            # The port that the gateway sees is right even where a NAT gives another one, always the same.
            endpoint = state["endpoint"] if public(state["endpoint"]) else "%s:%d" % (ip, state["port"]) if ip else ""
            self.seen[name] = {"at": now, "endpoint": endpoint, "lan": in_lan(lan), "port": state["port"], "live": set(live), "quick": quick is True}
            result = []
            for other in sorted(states):
                there, key = self.seen.get(other), config["clients"].get(other, {}).get("public_key", "")
                if other == name or not key or not (states[other]["active"] and states[other]["agent"]) or states[other]["missing"]:
                    continue
                if there is None:  # Not heard here, for example because this program has just started. What works goes on.
                    to = states[other]["endpoint"]
                    use = bool(to) and key[:8] in live
                else:
                    to, back = self.between(there, self.seen[name]), self.between(self.seen[name], there)
                    use = to and back and self.now(name, other, config["clients"], tuple(sorted((to, back))), now)
                if use:  # heard: whether the other one hears this one too. A way may close in one direction only.
                    result.append({"name": other, "key": key, "endpoint": to, "quick": there and there["quick"],  # None: not known now.
                                   "address": states[other]["address"].split(",")[0].split("/")[0],
                                   "heard": there is None or config["clients"][name]["public_key"][:8] in there["live"]})
            return result[:MOST]

    @staticmethod
    def between(target, source):
        """Where source finds target. Behind the same router they use the addresses of their own network."""
        if not target["endpoint"] or not source["endpoint"]:
            return ""
        if target["endpoint"].rpartition(":")[0] != source["endpoint"].rpartition(":")[0]:
            return target["endpoint"]
        return "%s:%d" % (target["lan"], target["port"]) if target["lan"] and source["lan"] and target["lan"] != source["lan"] else ""

    def works(self, one, two, clients):
        return any(a in self.seen and clients[b]["public_key"][:8] in self.seen[a]["live"] for a, b in ((one, two), (two, one)))

    def now(self, one, two, clients, endpoints, now):
        """Both get the same answer: while it works, and for a while after something changed."""
        pair = self.pairs.setdefault(frozenset((one, two)), {"endpoints": None, "since": now, "live": False})
        if self.works(one, two, clients):
            pair.update(live=True, endpoints=endpoints)
            return True
        if pair["live"] or pair["endpoints"] != endpoints or now - pair["since"] > AGAIN_SECONDS:
            pair.update(live=False, endpoints=endpoints, since=now)
        return now - pair["since"] < TRY_SECONDS

    def live(self, name):
        """Names of the clients that this one reaches directly, for the admin page."""
        clients, now = self.app.config()["clients"], time.monotonic()
        with self.lock:
            return sorted(o for o in self.seen if o != name and name in self.seen and o in clients and name in clients
                          and max(now - self.seen[o]["at"], now - self.seen[name]["at"]) < FRESH_SECONDS and self.works(name, o, clients))


# --- Client

ASK_SECONDS, TICK_SECONDS = 20, 3
SILENT_SECONDS = 12   # Both sides send at every tick, so silence means that the way is closed. Four packets in a row are not lost by chance.
SLOW_SILENT_SECONDS = 25  # For a program up to 1.7.4, which sends every 10 seconds.
QUIET_SECONDS = 18    # Longer than the other side needs to call this one silent.
SESSION_SECONDS = 180


class Direct:
    def __init__(self, agent, clock=time.monotonic, wall=time.time):
        self.agent, self.wg, self.clock, self.wall = agent, agent.wg, clock, wall
        self.wanted, self.known, self.unheard = {}, {}, {}  # public key -> what the gateway said; what was seen of it here; how often in a row it did not hear this one

    def ask(self):
        config = self.agent.config
        live = [key[:8] for key, seen in self.known.items() if seen["hears"]]
        answer = self.agent.api.request("POST", "/punch/-/peers", {"lan": self.agent.system.local() or "", "live": live, "wol": True, "quick": True, "internet": self.agent.line.internet})
        wol.obey(answer, config["network"])
        before, self.wanted = self.wanted, {p["key"]: p for p in answer.get("peers", []) if self.valid(p, config)}
        for key, peer in self.wanted.items():
            if peer.get("quick") is None:  # The gateway has just started and has not heard the other one yet.
                peer["quick"] = before.get(key, {}).get("quick", False)
        # Once is no proof: its last word may be from just before the way opened.
        self.unheard = {key: 0 if p.get("heard", True) or key[:8] not in live else self.unheard.get(key, 0) + 1 for key, p in self.wanted.items()}

    @staticmethod
    def valid(peer, config):
        """Only an address of the VPN: nothing else is ever sent to another client."""
        try:
            host, _, port = peer["endpoint"].rpartition(":")
            address, network = ipaddress.IPv4Address(peer["address"]), ipaddress.ip_network(config["network"], strict=False)
            ipaddress.IPv4Address(host)
            return bool(KEY.fullmatch(peer["key"]) and 0 < int(port) < 65536 and address in network and peer["key"] != config["server_public_key"]
                        and str(address) not in (config["address"].split("/")[0], config["server_address"]))
        except (KeyError, ValueError, TypeError, AttributeError):
            return False

    def peers(self):
        """public key -> (allowed addresses, last handshake, bytes received) of the other clients."""
        fields = {}
        for field in ("allowed-ips", "latest-handshakes", "transfer"):
            fields[field] = {row[0]: row[1:] for row in (line.split() for line in self.wg.run("show", self.wg.interface, field).splitlines()) if len(row) > 1}
        return {key: ("" if allowed == ["(none)"] else ",".join(allowed), int(fields["latest-handshakes"].get(key, ["0"])[0]), int(fields["transfer"].get(key, ["0"])[0]))
                for key, allowed in fields["allowed-ips"].items() if key != self.agent.key}

    def set(self, key, *words):
        self.wg.run("set", self.wg.interface, "peer", key, *words)

    def tick(self):
        present, now, sending = self.peers(), self.clock(), []
        for key in present:
            if key not in self.wanted:
                self.set(key, "remove")
        for key in [k for k, seen in self.known.items() if k not in self.wanted or (now >= seen["quiet"] if k not in present else False)]:
            self.known.pop(key)  # Also after the tunnel was started again.
        for key, peer in self.wanted.items():
            seen = self.known.get(key)
            if seen and now < seen["quiet"]:
                continue
            if seen is None:  # Without an address for now: nothing goes to a machine that may not answer.
                if key in present:
                    self.set(key, "remove")
                self.set(key, "endpoint", peer["endpoint"], "persistent-keepalive", "25")
                self.known[key] = {"endpoint": peer["endpoint"], "received": 0, "heard": float("-inf"), "quiet": 0, "hears": False, "live": False}
                continue
            allowed, handshake, received = present[key]
            if received > seen["received"]:
                seen["heard"] = now
            seen["received"] = received
            seen["hears"] = now - seen["heard"] <= (SILENT_SECONDS if peer["quick"] else SLOW_SILENT_SECONDS) and self.wall() - handshake < SESSION_SECONDS
            live = seen["hears"] and self.unheard.get(key, 0) < 2
            if live != seen["live"] or bool(allowed) != live:
                self.set(key, "allowed-ips", peer["address"] + "/32" if live else "")
                log.info("%s: %s", peer["name"], "nối thẳng" if live else "không còn nối thẳng, đi qua gateway")
                if seen["live"] and peer["quick"]:
                    # Maybe only one direction closed, and the other one still hears this one and sends straight into nothing. Without
                    # a packet from here it notices as fast. The session goes too: only a new handshake proves that both directions work.
                    self.set(key, "remove")
                    seen.update(live=False, hears=False, quiet=now + QUIET_SECONDS)
                    continue
                seen["live"] = live
            if not live and seen["endpoint"] != peer["endpoint"]:
                self.set(key, "endpoint", peer["endpoint"])
                seen["endpoint"] = peer["endpoint"]
            sending.append(key)
        if sending:
            self.wg.send_each(sending, 25)

    def names(self):
        return sorted(self.wanted[k]["name"] for k, seen in list(self.known.items()) if seen["live"] and k in self.wanted)

    def run(self):
        asked, wait = float("-inf"), ASK_SECONDS
        while True:
            if self.agent.paused or self.agent.removed:
                self.wanted, self.known, asked = {}, {}, float("-inf")
            else:
                if self.clock() - asked >= wait:
                    asked, wait = self.clock(), ASK_SECONDS
                    try:
                        self.ask()
                    except ApiError as exc:  # When the gateway does not answer, what works goes on.
                        if exc.status in (401, 404):
                            self.wanted = {}
                        if exc.status == 404:  # A gateway of an earlier version.
                            wait = AGAIN_SECONDS
                try:
                    self.tick()
                except WgError as exc:  # The tunnel is just being started again.
                    log.debug("%s", exc)
                except Exception:
                    log.exception("Lỗi khi nối thẳng với các máy khác")
            time.sleep(TICK_SECONDS)
