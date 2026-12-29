"""Wake-on-LAN: the packet, the list on the page, and what the clients are told to send."""
import ipaddress
import socket
import unittest
from unittest import mock

from tests.test_security import SecurityTest
from tests.test_web import NEW, WebTest
from wgpunch import files, wol
from wgpunch.server_common import Refused

MAC, OTHER = "00:11:32:AA:BB:CC", "02:00:00:00:00:01"
VPN = ipaddress.ip_network("10.88.88.0/24")


class WolTest(WebTest):
    bearer = SecurityTest.bearer

    def setUp(self):
        super().setUp()
        self.cards = [("192.168.1.5", 24)]
        for patch in (mock.patch.object(wol, "interfaces", lambda: self.cards), mock.patch.object(wol, "send", side_effect=lambda mac, skip, public=(): list(wol.networks(skip, public)))):
            sent = patch.start()
            self.addCleanup(patch.stop)
        self.sent = sent

    def test_addresses(self):
        for text in (MAC, "00-11-32-aa-bb-cc", "001132aabbcc", " 0011.32aa.bbcc "):
            self.assertEqual(wol.mac(text), MAC)
        for text in (None, 5, "", "00:11:32:AA:BB", MAC + ":00", "FF:FF:FF:FF:FF:FF", "00:00:00:00:00:00", "01:00:5e:00:00:01", "0011 32aabbcg", "0" * 100):
            self.assertRaises(Refused, wol.mac, text)

    def test_only_private_networks_and_not_the_vpn(self):
        self.cards = [("192.168.1.5", 24), ("192.168.1.6", 24), ("10.88.88.1", 24), ("8.8.8.8", 24), ("127.0.0.1", 8), ("169.254.1.1", 16), ("10.0.0.1", 32), ("172.20.5.1", 22)]
        self.assertEqual(wol.networks(VPN), {"192.168.1.255": "192.168.1.5", "172.20.7.255": "172.20.5.1"})

    def test_a_lan_with_addresses_of_the_internet(self):
        self.cards = [("11.11.11.12", 24), ("192.168.1.5", 24)]
        self.assertEqual(wol.networks(VPN, ("1.1.1.1", "")), {"11.11.11.255": "11.11.11.12", "192.168.1.255": "192.168.1.5"})
        self.assertEqual(wol.networks(VPN, ("", "x")), {"192.168.1.255": "192.168.1.5"})  # Not known from where it is seen.
        for public in ("8.8.8.8", "8.8.8.9"):  # A VPS: this is the Internet, not a LAN.
            self.cards = [("8.8.8.8", 24)]
            self.assertEqual(wol.networks(VPN, ("1.1.1.1", public)), {})
        self.cards = [("100.64.0.5", 24), ("224.0.0.5", 24), ("11.11.11.12", 32)]
        self.assertEqual(wol.networks(VPN, ("1.1.1.1",)), {})

    def test_the_gateway_and_a_client_find_such_a_lan(self):
        self.login()
        self.post("/api/wol-save", {"name": "PC", "mac": MAC})
        self.cards = [("11.11.11.12", 24)]
        self.assertEqual(self.post("/api/wol")[1]["networks"], ["11.11.11.255"])
        self.assertEqual(self.post("/api/wol-wake", {"mac": MAC})[1]["networks"], ["11.11.11.255"])
        self.cards = [("1.1.1.1", 24)]  # The IP of the endpoint.
        self.assertEqual(self.post("/api/wol")[1]["networks"], [])
        self.sent.reset_mock()
        wol.obey({"wake": [MAC], "public": "8.8.4.4"}, "10.88.88.0/24")
        wol.obey({"wake": [MAC], "public": ["x"]}, "10.88.88.0/24")
        self.assertEqual([c[0] for c in self.sent.call_args_list], [(MAC, VPN, ["8.8.4.4"]), (MAC, VPN, [])])

    def test_targets(self):
        for text, found in (("", []), ("9.9.9.9", ["9.9.9.9"]), (" 9.9.9.9:9,9.9.9.9:9\n192.168.5.7/24", ["9.9.9.9:9", "192.168.5.0/24"]), ("11.11.11.255", ["11.11.11.255"])):
            self.assertEqual(wol.targets(text), found)
        for text in (None, 5, ["9.9.9.9"], "x", "vpn.example.com", "9.9.9.9:0", "9.9.9.9:70000", "9.9.9.9:9/24", "9.9.9.999", "127.0.0.1", "0.0.0.0", "169.254.169.254", "224.0.0.1", "255.255.255.255",
                     "10.0.0.0/8", "0.0.0.0/0", "10.0.0.0/33", "::1", "9.9.9.9; id", " ".join("9.9.9.%d" % n for n in range(11))):
            self.assertRaises(Refused, wol.targets, text)
        self.assertEqual(self.post("/api/wol-targets", {"targets": "9.9.9.9"})[0], 401)
        self.login()
        self.post("/api/wol-save", {"name": "PC", "mac": MAC})
        self.assertEqual(self.post("/api/wol-targets", {"targets": "9.9.9.9:4000, 192.168.5.0/24, 9.9.9.8"}), (200, {"targets": ["9.9.9.9:4000", "192.168.5.0/24", "9.9.9.8"]}))
        self.assertEqual(self.post("/api/wol-targets", {"targets": "x"})[0], 400)
        self.cards = []
        with mock.patch.object(wol, "shout") as shout:
            self.assertEqual(self.post("/api/wol-wake", {"mac": MAC})[1], {"networks": [], "targets": ["9.9.9.9:4000", "192.168.5.0/24", "9.9.9.8"], "clients": []})
            self.assertEqual([c[0][1:] for c in shout.call_args_list], [("9.9.9.9", (4000,)), ("192.168.5.255", wol.PORTS), ("9.9.9.8", wol.PORTS)])
            shout.side_effect = OSError("x")
            self.assertEqual(self.post("/api/wol-wake", {"mac": MAC})[0], 409)

    def test_list_and_wake(self):
        for path in ("wol", "wol-save", "wol-remove", "wol-wake"):
            self.assertEqual(self.post("/api/" + path, {"name": "PC", "mac": MAC})[0], 401)
        self.login()
        self.assertEqual(self.post("/api/wol")[1], {"machines": [], "networks": ["192.168.1.255"], "targets": []})
        self.assertEqual(self.post("/api/wol-wake", {"mac": MAC})[0], 404)  # Only what is in the list.
        self.assertEqual(self.post("/api/wol-save", {"name": "Máy bàn", "mac": "00-11-32-aa-bb-cc"})[1], {"machines": [{"name": "Máy bàn", "mac": MAC}]})
        self.assertEqual(len(self.post("/api/wol-save", {"name": "A", "mac": OTHER})[1]["machines"]), 2)
        self.assertEqual(self.post("/api/wol-save", {"name": "NAS", "mac": MAC})[1]["machines"], [{"name": "A", "mac": OTHER}, {"name": "NAS", "mac": MAC}])
        for name, mac in (("", MAC), ("a\nb", MAC), ("x" * 41, MAC), (None, MAC), ("x", "x")):
            self.assertEqual(self.post("/api/wol-save", {"name": name, "mac": mac})[0], 400)
        self.assertEqual(self.post("/api/wol-wake", {"mac": MAC})[1], {"networks": ["192.168.1.255"], "targets": [], "clients": []})
        self.assertEqual(self.sent.call_args[0], (MAC, VPN, ("1.1.1.1", "")))
        with mock.patch.object(wol, "send", side_effect=OSError("x")):
            self.assertEqual(self.post("/api/wol-wake", {"mac": MAC})[0], 409)
        self.cards = []  # A VPS without clients.
        self.assertEqual(self.post("/api/wol-wake", {"mac": MAC})[0], 409)
        self.assertEqual(self.post("/api/wol-remove", {"mac": MAC})[1], {"machines": [{"name": "A", "mac": OTHER}]})
        with mock.patch.object(wol, "MOST", 1):
            self.assertEqual(self.post("/api/wol-save", {"name": "B", "mac": MAC})[0], 409)

    def test_clients_send_it_once(self):
        self.login()
        self.post("/api/wol-save", {"name": "PC", "mac": MAC})
        token = self.post("/enroll", {"code": self.link(), "public_key": NEW})[1]["token"]
        ask = lambda **more: self.bearer("/punch/-/peers", token, dict({"lan": "192.168.9.5", "live": []}, **more))[1]
        self.assertEqual(ask(), {"peers": []})  # A program from before 1.6.
        self.assertEqual(self.post("/api/wol-wake", {"mac": MAC})[1]["clients"], [])
        self.assertEqual(ask(wol=True), {"peers": []})
        self.cards = []
        for _ in range(2):
            self.assertEqual(self.post("/api/wol-wake", {"mac": MAC})[1], {"networks": [], "targets": [], "clients": ["pc"]})
        self.assertEqual((ask(wol=True), ask(wol=True)), ({"peers": [], "wake": [MAC], "public": "8.8.4.4"}, {"peers": []}))
        self.post("/api/wol-wake", {"mac": MAC})
        self.app.wol.jobs = [(at - wol.KEEP_SECONDS, *rest) for at, *rest in self.app.wol.jobs]
        self.assertEqual(ask(wol=True), {"peers": []})  # Too late: nothing wakes long after the click.

    def test_client_ignores_anything_else(self):
        for wanted in ("x", None, {}, 5):
            wol.obey({"wake": wanted}, "10.88.88.0/24")
        wol.obey({}, "10.88.88.0/24")
        self.sent.assert_not_called()
        self.sent.side_effect = OSError("x")
        wol.obey({"wake": [None, "$(id)", MAC, OTHER]}, "10.88.88.1/24")
        self.assertEqual([c[0] for c in self.sent.call_args_list], [(MAC, VPN, []), (OTHER, VPN, [])])

    def test_backup(self):
        self.login()
        self.post("/api/wol-save", {"name": "PC", "mac": MAC})
        self.assertEqual(wol.checked(files.load(self.path)["wol"]), [{"name": "PC", "mac": MAC}])
        for bad in (None, {}, ["x"], [{"name": "PC"}], [{"name": "a\nb", "mac": MAC}], [{}] * 201):
            self.assertRaises(Refused, wol.checked, bad)


class PacketTest(unittest.TestCase):
    def test_what_is_sent(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 0))
            sock.settimeout(5)
            with mock.patch.object(wol, "networks", lambda skip, public: {"127.0.0.1": "127.0.0.1"}), mock.patch.object(wol, "PORTS", (sock.getsockname()[1],)):
                self.assertEqual(wol.send(MAC, VPN), ["127.0.0.1"])
            self.assertEqual(sock.recv(500), b"\xff" * 6 + bytes.fromhex("001132aabbcc") * 16)
            self.assertEqual(wol.send_to(MAC, ["127.0.0.1:%d" % sock.getsockname()[1]]), ["127.0.0.1:%d" % sock.getsockname()[1]])


for name in [n for n in dir(WebTest) if n.startswith("test_") and n not in vars(WolTest)]:
    setattr(WolTest, name, None)
del WebTest, SecurityTest

if __name__ == "__main__":
    unittest.main()
