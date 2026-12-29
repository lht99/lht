"""Two clients and a gateway in a simulated network with its own clock."""
import types
import unittest
import unittest.mock

from wgpunch import direct
from wgpunch.server_common import Refused

G = "G" * 42 + "A="
KEYS = {"a": "A" * 42 + "A=", "b": "B" * 42 + "A=", "c": "C" * 42 + "A="}
ADDRESS = {"a": "10.88.88.2", "b": "10.88.88.3", "c": "10.88.88.4"}


class World:
    def __init__(self, names="ab"):
        self.oneway, self.time, self.open, self.answers, self.configs = False, 1000.0, True, True, {"clients": {n: {"public_key": KEYS[n]} for n in names}}
        self.endpoint = {"a": "8.8.4.4:51821", "b": "8.8.8.8:51822", "c": "9.9.9.9:51823"}
        self.lan = {"a": "192.168.1.5", "b": "192.168.1.6", "c": "10.1.1.1"}
        self.active, self.agent = {n: True for n in names}, {n: True for n in names}
        self.app = types.SimpleNamespace(config=lambda: self.configs, peers=types.SimpleNamespace(status=self.status))
        self.pairs = direct.Pairs(self.app)
        self.nodes = {n: Node(self, n) for n in names}

    def status(self):
        return [{"name": n, "address": ADDRESS[n] + "/32", "active": self.active[n], "agent": self.agent[n], "missing": False,
                 "endpoint": self.endpoint[n], "port": 51820} for n in self.configs["clients"]]

    def run(self, seconds, only=None):
        """The loops of the programs, three seconds at a time."""
        for _ in range(int(seconds // direct.TICK_SECONDS)):
            self.time += direct.TICK_SECONDS
            with unittest.mock.patch.object(direct.time, "monotonic", lambda: self.time):
                for node in self.nodes.values():
                    if only is None or node.name in only:
                        node.step()
            self.send(only)

    def send(self, only):
        for node in self.nodes.values():
            for key, peer in node.table.items():
                other = next((n for n in self.nodes.values() if KEYS[n.name] == key), None)
                back = other and other.table.get(KEYS[node.name])
                there = only is None or (node.name in only and other and other.name in only)
                if back and there and self.open and node.on and other.on and self.time - peer["sent"] < 5:
                    if not self.oneway or node.name == "b":
                        back["received"] += 100
                    if not self.oneway:
                        peer["received"] += 100
                        peer["handshake"] = back["handshake"] = self.time


class Node:
    def __init__(self, world, name):
        self.world, self.name, self.table, self.on, self.interface = world, name, {}, True, "lht"
        agent = types.SimpleNamespace(wg=self, key=G, paused=False, removed=False, api=self, line=types.SimpleNamespace(internet=None), system=types.SimpleNamespace(local=lambda: world.lan[name]),
                                      config={"network": "10.88.88.0/24", "address": ADDRESS[name] + "/24", "server_public_key": G, "server_address": "10.88.88.1"})
        self.direct = direct.Direct(agent, lambda: world.time, lambda: world.time)
        self.asked, self.quick = 0, True

    def request(self, method, path, body):
        if not self.world.answers:
            raise direct.ApiError("away")
        return {"peers": self.world.pairs.ask(self.name, "", body["lan"], body["live"], body["quick"] and self.quick)}

    def step(self):
        if self.world.time - self.asked >= direct.ASK_SECONDS:
            self.asked = self.world.time
            try:
                self.direct.ask()
            except direct.ApiError:
                pass
        self.direct.tick()

    def run(self, *args):
        if args[0] == "show":
            field = {"allowed-ips": lambda p: p["allowed"] or "(none)", "latest-handshakes": lambda p: "%d" % p["handshake"], "transfer": lambda p: "%d 0" % p["received"]}[args[2]]
            return "\n".join([G + "\t0.0.0.0/0 ::/0" if args[2] == "allowed-ips" else G + "\t1 1"] + ["%s\t%s" % (k, field(p)) for k, p in self.table.items()])
        key, words = args[3], list(args[4:])
        if words == ["remove"]:
            del self.table[key]
            return ""
        peer = self.table.setdefault(key, {"allowed": "", "handshake": 0, "received": 0, "sent": self.world.time, "endpoint": ""})
        for word, value in zip(words[::2], words[1::2]):
            if word == "allowed-ips":
                peer["allowed"] = value
            elif word == "endpoint":
                peer["endpoint"] = value
        return ""

    def send_each(self, keys, keepalive):
        for key in keys:
            self.table[key]["sent"] = self.world.time

    def routes(self):
        return sorted(p["allowed"] for p in self.table.values() if p["allowed"])


class DirectTest(unittest.TestCase):
    def check(self, world, a, b):
        self.assertEqual((world.nodes["a"].routes(), world.nodes["b"].routes()), (["10.88.88.3/32"] if a else [], ["10.88.88.2/32"] if b else []))

    def test_both_reach_each_other_and_come_back(self):
        world = World()
        world.run(60)
        self.check(world, True, True)
        self.assertEqual(world.nodes["a"].table[KEYS["b"]]["endpoint"], "8.8.8.8:51822")
        with unittest.mock.patch.object(direct.time, "monotonic", lambda: world.time):
            self.assertEqual((world.pairs.live("a"), world.nodes["a"].direct.names()), (["b"], ["b"]))
        world.run(3600)
        self.check(world, True, True)
        world.answers = False  # The gateway is away: what works goes on.
        world.run(1200)
        self.check(world, True, True)
        world.answers, world.open = True, False
        world.run(30)
        self.check(world, False, False)
        world.open = True
        world.run(60)
        self.check(world, True, True)

    def test_one_direction_closes(self):
        world = World()
        world.run(60)
        world.oneway = True
        world.run(39)
        self.check(world, False, False)
        world.run(600)  # A way in one direction only is never used.
        self.check(world, False, False)
        world.oneway = False
        world.run(320)
        self.check(world, True, True)

    def test_fast_whenever_it_closes(self):
        for oneway in (False, True):
            for offset in range(0, 21, 3):
                world = World()
                world.run(offset, only="a")
                world.run(60)
                self.check(world, True, True)
                world.oneway, world.open = oneway, oneway
                world.run(33 if oneway else 18)
                self.check(world, False, False)
                world.oneway, world.open = False, True
                world.run(75)
                self.check(world, True, True)

    def test_a_few_lost_packets_change_nothing(self):
        world = World()
        world.run(60)
        for _ in range(20):
            world.open = False
            world.run(9)
            world.open = True
            world.run(3)
            self.check(world, True, True)

    def test_an_older_program_is_given_more_time(self):
        world = World()
        world.nodes["b"].quick = False
        world.run(60)
        world.open = False
        world.run(21)
        self.assertEqual(world.nodes["a"].routes(), ["10.88.88.3/32"])
        world.run(12)
        self.assertEqual(world.nodes["a"].routes(), [])
        world.open = True
        world.run(60)
        self.check(world, True, True)

    def test_never_both_ways_wrong_at_the_start(self):
        """While the way opens, both change over within a few seconds of each other."""
        for offset in range(0, 21, 3):
            world, apart = World(), 0
            world.run(offset, only="a")
            for _ in range(80):
                world.run(3)
                apart += len(world.nodes["a"].routes()) != len(world.nodes["b"].routes())
            self.check(world, True, True)
            self.assertLessEqual(apart, 1)

    def test_never_open_uses_the_gateway_and_tries_again_later(self):
        world = World()
        world.open = False
        world.run(120)
        self.check(world, False, False)
        self.assertEqual((world.nodes["a"].table, world.nodes["b"].table), ({}, {}))
        world.open = True
        world.run(700)
        self.check(world, True, True)

    def test_a_new_address_starts_a_new_try(self):
        world = World()
        world.open = False
        world.run(150)
        world.endpoint["b"], world.open = "1.0.0.1:51822", True
        world.run(60)
        self.check(world, True, True)
        self.assertEqual(world.nodes["a"].table[KEYS["b"]]["endpoint"], "1.0.0.1:51822")

    def test_who_is_not_told(self):
        for change in (lambda w: w.active.update(b=False), lambda w: w.agent.update(b=False), lambda w: w.configs.update(clients_apart=True),
                       lambda w: w.configs["clients"].pop("b")):
            world = World()
            world.run(60)
            self.check(world, True, True)
            change(world)
            world.run(60, only="a")
            self.assertEqual(world.nodes["a"].table, {})

    def test_the_other_machine_is_switched_off(self):
        world = World()
        world.run(60)
        world.run(30, only="a")
        self.assertEqual(world.nodes["a"].routes(), [])
        world.run(60, only="a")
        self.assertEqual(world.nodes["a"].table, {})
        world.run(90)
        self.check(world, True, True)

    def test_same_router_uses_the_local_address(self):
        world = World()
        world.endpoint["b"] = "8.8.4.4:40000"
        world.run(60)
        self.assertEqual(world.nodes["a"].table[KEYS["b"]]["endpoint"], "192.168.1.6:51820")
        for lan in ("127.0.0.1", "8.8.8.8", "169.254.169.254", None, "x", "192.168.1.5"):
            world = World()
            world.endpoint["b"], world.lan["b"] = "8.8.4.4:40000", lan
            world.run(60)
            self.assertEqual(world.nodes["a"].table, {}, lan)

    def test_the_gateway_starts_again(self):
        world = World()
        world.run(60)
        for _ in range(3):
            world.pairs = direct.Pairs(world.app)
            for _ in range(20):
                world.run(3)
                self.check(world, True, True)

    def test_three(self):
        world = World("abc")
        world.run(90)
        self.assertEqual(world.nodes["a"].routes(), ["10.88.88.3/32", "10.88.88.4/32"])

    def test_tunnel_started_again(self):
        world = World()
        world.run(60)
        world.nodes["a"].table.clear()
        world.run(60)
        self.check(world, True, True)

    def test_wrong_answers_and_requests(self):
        config = World().nodes["a"].direct.agent.config
        good = {"key": KEYS["b"], "endpoint": "8.8.8.8:1", "address": "10.88.88.3", "name": "b"}
        self.assertTrue(direct.Direct.valid(good, config))
        for bad in ({"key": G}, {"key": "x"}, {"endpoint": "8.8.8.8:0"}, {"endpoint": "x:1"}, {"endpoint": None}, {"address": "8.8.8.8"}, {"address": "10.88.88.1"},
                    {"address": "10.88.88.2"}, {"address": "0.0.0.0/0"}, {"address": None}):
            self.assertFalse(direct.Direct.valid(dict(good, **bad), config), bad)
        self.assertFalse(direct.Direct.valid(None, config))
        for bad in (None, "x", [1], ["x"] * 33):
            with self.assertRaises(Refused):
                World().pairs.ask("a", "", "", bad)


if __name__ == "__main__":
    unittest.main()
