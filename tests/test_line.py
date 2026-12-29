"""The pings of a client, with answers made up here."""
import threading
import types
import unittest

from wgpunch import line

GATEWAY = "10.88.88.1"
ALL = {GATEWAY, *line.INTERNET}


class LineTest(unittest.TestCase):
    def setUp(self):
        self.up, self.asked, self.received = set(ALL), [], 0
        config = {"server_address": GATEWAY, "settings": {"internet": True}}
        self.agent = types.SimpleNamespace(config=config, key="k", wake=threading.Event(), wg=types.SimpleNamespace(peer=lambda key: (1, self.received)))
        self.line = line.Line(self.agent, self.ping)

    def ping(self, addresses):
        self.asked.append(addresses)
        return addresses & self.up

    def look(self, rounds):
        for _ in range(rounds):
            self.line.look()

    def test_silent_gateway_is_connected_again_once(self):
        self.look(3)
        self.up = set()
        self.look(line.MISSES - 1)
        self.assertFalse(self.line.lost or self.agent.wake.is_set())
        self.look(1)
        self.assertTrue(self.line.lost and self.agent.wake.is_set())
        self.agent.wake.clear()
        self.look(50)
        self.assertFalse(self.agent.wake.is_set())  # The program itself tries again, further and further apart.
        self.assertIsNot(self.line.internet, False)  # Not to blame here.
        self.up = set(ALL)
        self.look(1)
        self.assertFalse(self.line.lost)

    def test_a_gateway_that_never_answers_pings(self):
        self.up = set()
        self.look(50)
        self.assertFalse(self.line.lost or self.agent.wake.is_set())
        self.assertIsNone(self.line.internet)

    def test_other_packets_count(self):
        self.look(1)
        self.up = set()
        for _ in range(50):
            self.received += 1
            self.look(1)
        self.assertFalse(self.line.lost)

    def test_internet_of_the_gateway(self):
        self.look(1)
        self.assertTrue(self.line.internet)
        self.up = {GATEWAY, "8.8.8.8"}
        self.look(50)
        self.assertTrue(self.line.internet)
        self.up = {GATEWAY}
        self.look(line.INTERNET_ROUNDS + line.MISSES)
        self.assertIs(self.line.internet, False)
        self.assertFalse(self.line.lost)
        self.up = set(ALL)
        self.look(1)
        self.assertTrue(self.line.internet)

    def test_only_the_vpn_goes_through_the_gateway(self):
        self.agent.config["settings"]["internet"] = False
        self.look(20)
        self.assertEqual(set().union(*self.asked), {GATEWAY})
        self.assertIsNone(self.line.internet)

    def test_internet_is_asked_less_often(self):
        self.look(20)
        self.assertEqual(sum(len(a) > 1 for a in self.asked), 20 // line.INTERNET_ROUNDS)


if __name__ == "__main__":
    unittest.main()
