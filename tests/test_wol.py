"""Wake-on-LAN: the packet, the list on the page, and what the clients are told to send."""
import ipaddress
import os
import socket
import tempfile
import time
import unittest
from unittest import mock

from tests.test_security import SecurityTest
from tests.test_web import NEW, WebTest
from wgpunch import awake, files, wol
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
        patch = mock.patch.object(awake.Watch, "run", lambda self: None)  # Pings nobody here.
        patch.start()
        self.addCleanup(patch.stop)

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
        for text, found in (("", []), ("9.9.9.9", ["9.9.9.9"]), (" 9.9.9.9:9,9.9.9.9:9\n192.168.5.7/24", ["9.9.9.9:9", "192.168.5.0/24"]), ("11.11.11.255 255.255.255.255:7", ["11.11.11.255", "255.255.255.255:7"]),
                            ("Nha.DDNS.net:9 my-home.synology.me", ["nha.ddns.net:9", "my-home.synology.me"])):
            self.assertEqual(wol.targets(text), found)
        for text in (None, 5, ["9.9.9.9"], "x", "localhost", "9.9.9.9:0", "9.9.9.9:70000", "9.9.9.9:9/24", "9.9.9.999", "9.9.9", "127.0.0.1", "0.0.0.0", "169.254.169.254", "224.0.0.1", "240.0.0.1",
                     "10.0.0.0/8", "0.0.0.0/0", "10.0.0.0/33", "a.net/24", "a..net", "-a.net", "a_b.net", "a.net:99999", "http://a.net", "$(id).net", "::1", "9.9.9.9; id", " ".join("9.9.9.%d" % n for n in range(11))):
            self.assertRaises(Refused, wol.targets, text)

    def test_names_are_looked_up_at_every_sending(self):
        now = ["9.9.9.9"]
        with mock.patch.object(wol.socket, "getaddrinfo", lambda *_: [(2, 2, 17, "", (ip, 0)) for ip in now]), mock.patch.object(wol, "shout") as shout:
            self.assertEqual(wol.send_to(MAC, ["nha.ddns.net:9"]), [{"to": "nha.ddns.net:9", "ip": "9.9.9.9", "times": 1, "ping": "9.9.9.9", "near": False}])
            now[0] = "9.9.9.8"
            wol.send_to(MAC, ["nha.ddns.net"])
            self.assertEqual([c[0][1:] for c in shout.call_args_list], [("9.9.9.9", (9,), ""), ("9.9.9.8", wol.PORTS, "")])
            for bad in ("127.0.0.1", "169.254.169.254"):
                now[0] = bad
                self.assertEqual([(p["times"], p["ping"]) for p in wol.send_to(MAC, ["nha.ddns.net", "9.9.9.7"])], [(0, ""), (1, "9.9.9.7")])
        with mock.patch.object(wol.socket, "getaddrinfo", lambda *_: time.sleep(1)), mock.patch.object(wol, "LOOKUP_SECONDS", 0.05):
            self.assertRaises(OSError, wol.lookup, "nha.ddns.net")

    def test_everybody(self):
        self.login()
        self.post("/api/wol-save", {"name": "PC", "mac": MAC, "auto": False, "targets": "255.255.255.255"})
        self.cards = [("192.168.1.5", 24), ("11.11.11.12", 26), ("10.88.88.1", 24)]
        with mock.patch.object(wol, "shout") as shout:
            self.assertEqual([p["to"] for p in self.post("/api/wol-wake", {"mac": MAC})[1]["entry"]["places"]], ["255.255.255.255"])
            self.assertEqual([c[0][1:] for c in shout.call_args_list], [("255.255.255.255", wol.PORTS, own) for own in ("192.168.1.5", "11.11.11.12")])

    def test_the_ip_of_the_machine_is_sent_to_and_pinged(self):
        self.login()
        self.cards = [("11.11.11.12", 26)]
        with mock.patch.object(wol, "shout") as shout:
            for auto, more in ((True, []), (False, [("11.11.11.63", (9,), "11.11.11.12")])):  # Off, it has no IP: the LAN has to hear it.
                shout.reset_mock()
                self.post("/api/wol-save", {"name": "PC", "mac": MAC, "auto": auto, "targets": "11.11.11.20:9, 11.11.11.63, 9.9.9.9, 10.5.5.5"})
                entry = self.post("/api/wol-wake", {"mac": MAC})[1]["entry"]
                self.assertEqual([c[0][1:] for c in shout.call_args_list], [("11.11.11.20", (9,), "")] + more + [(ip, wol.PORTS, "") for ip in ("11.11.11.63", "9.9.9.9", "10.5.5.5")])
                self.assertEqual([(p["ping"], p["near"]) for p in entry["places"] if "ping" in p], [("11.11.11.20", True), ("", False), ("9.9.9.9", False), ("10.5.5.5", True)])
                self.assertEqual(entry["state"], "waiting")

    def test_no_broadcast_address_is_pinged(self):
        with mock.patch.object(wol, "shout"):
            places = wol.send_to(MAC, ["11.11.11.63", "192.168.5.255", "192.168.5.0/24", "255.255.255.255", "255.255.255.255:9", "192.168.5.20"], [ipaddress.IPv4Interface("11.11.11.12/26")])
        self.assertEqual([p["ping"] for p in places], ["", "", "", "", "", "192.168.5.20"])

    def test_every_machine_has_its_own_places(self):
        self.login()
        save = lambda **more: self.post("/api/wol-save", dict({"name": "PC", "mac": MAC}, **more))
        for bad in ({"auto": "x"}, {"auto": False}, {"targets": "x"}, {"targets": 5}, {"old": "x"}):
            self.assertEqual(save(**bad)[0], 400, bad)
        self.assertEqual(self.post("/api/wol")[1]["machines"], [])
        save(auto=False, targets="9.9.9.9:4000, 192.168.5.0/24")
        self.assertEqual(self.post("/api/wol-save", {"name": "NAS", "mac": OTHER})[0], 200)
        with mock.patch.object(wol, "shout") as shout:
            data = self.post("/api/wol-wake", {"mac": MAC})[1]
            self.assertEqual([c[0][1:] for c in shout.call_args_list], [("9.9.9.9", (4000,), ""), ("192.168.5.255", wol.PORTS, "")])
            self.sent.assert_not_called()
            self.assertEqual(([p["to"] for p in data["entry"]["places"]], data["networks"], [p["ping"] for p in data["entry"]["places"]]), (["9.9.9.9:4000", "192.168.5.0/24"], [], ["9.9.9.9", ""]))
            save(auto=True, targets="9.9.9.8")
            self.assertEqual([p["to"] for p in self.post("/api/wol-wake", {"mac": MAC})[1]["entry"]["places"]], ["192.168.1.255", "9.9.9.8"])  # Both with one click.
            save(auto=False, targets="9.9.9.8")
            shout.side_effect = OSError("x")
            self.assertEqual(self.post("/api/wol-wake", {"mac": MAC})[0], 409)
        new = "00:11:32:00:00:09"
        machines = save(name="PC 2", mac=new, old=MAC)[1]["machines"]  # Changed in place, also its MAC address.
        self.assertEqual([(m["name"], m["mac"]) for m in machines], [("NAS", OTHER), ("PC 2", new)])

    def test_places_of_the_version_before(self):
        config = files.load(self.path)
        config.update(wol=[{"name": "PC", "mac": MAC}], wol_targets=["9.9.9.9:9"])
        files.save(self.path, config)
        self.login()
        whole = {"name": "PC", "mac": MAC, "auto": True, "targets": ["9.9.9.9:9"]}
        self.assertEqual(self.post("/api/wol")[1]["machines"], [whole])
        self.post("/api/wol-save", {"name": "NAS", "mac": OTHER})
        config = files.load(self.path)
        self.assertEqual((config["wol"][1], config["wol"][0]["targets"], "wol_targets" in config), (whole, [], False))
        self.assertEqual(wol.checked([{"name": "PC", "mac": MAC}], "9.9.9.9:9"), [whole])
        self.assertEqual(wol.checked(config["wol"], "9.9.9.8"), config["wol"])
        config["wol"] = [{"name": "PC", "mac": MAC, "auto": True, "targets": ["9.9.9.9:9"], "ips": ["11.11.11.20", "9.9.9.9"]}]  # 1.7.3
        files.save(self.path, config)
        whole["targets"].append("11.11.11.20")
        self.assertEqual(self.post("/api/wol")[1]["machines"], [whole])
        self.assertEqual(wol.checked(config["wol"]), [whole])

    def test_list_and_wake(self):
        for path in ("wol", "wol-save", "wol-remove", "wol-wake"):
            self.assertEqual(self.post("/api/" + path, {"name": "PC", "mac": MAC})[0], 401)
        self.login()
        names = lambda answer: [(m["name"], m["mac"]) for m in answer[1]["machines"]]
        first = self.post("/api/wol")[1]
        self.assertEqual((first["machines"], first["networks"], first["history"]), ([], ["192.168.1.255"], []))
        self.assertEqual(self.post("/api/wol-wake", {"mac": MAC})[0], 404)  # Only what is in the list.
        self.assertEqual(names(self.post("/api/wol-save", {"name": "Máy bàn", "mac": "00-11-32-aa-bb-cc"})), [("Máy bàn", MAC)])
        self.assertEqual(len(self.post("/api/wol-save", {"name": "A", "mac": OTHER})[1]["machines"]), 2)
        self.assertEqual(names(self.post("/api/wol-save", {"name": "NAS", "mac": MAC})), [("A", OTHER), ("NAS", MAC)])
        for name, mac in (("", MAC), ("a\nb", MAC), ("x" * 41, MAC), (None, MAC), ("x", "x")):
            self.assertEqual(self.post("/api/wol-save", {"name": name, "mac": mac})[0], 400)
        data = self.post("/api/wol-wake", {"mac": MAC})[1]
        self.assertEqual((data["networks"], data["clients"], data["entry"]["state"]), (["192.168.1.255"], [], "blind"))
        self.assertEqual(self.sent.call_args[0], (MAC, VPN, ("1.1.1.1", "")))
        with mock.patch.object(wol, "send", side_effect=OSError("x")):
            self.assertEqual(self.post("/api/wol-wake", {"mac": MAC})[0], 409)
        self.cards = []  # A VPS without clients.
        self.assertEqual(self.post("/api/wol-wake", {"mac": MAC})[0], 409)
        self.assertEqual(names(self.post("/api/wol-remove", {"mac": MAC})), [("A", OTHER)])
        self.assertEqual([h["name"] for h in self.post("/api/wol")[1]["history"]], ["NAS"])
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
            data = self.post("/api/wol-wake", {"mac": MAC})[1]
            self.assertEqual((data["networks"], data["clients"], data["entry"]["state"]), ([], ["pc"], "blind"))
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
        self.assertEqual(wol.checked(files.load(self.path)["wol"]), [{"name": "PC", "mac": MAC, "auto": True, "targets": []}])
        for bad in (None, {}, ["x"], [{"name": "PC"}], [{"name": "a\nb", "mac": MAC}], [{}] * 201, [{"name": "a", "mac": MAC, "targets": "x"}], [{"name": "a", "mac": MAC, "targets": [5]}], [{"name": "a", "mac": MAC, "targets": [], "ips": "x"}], [{"name": "a", "mac": MAC, "targets": [], "ips": ["x"]}]):
            self.assertRaises(Refused, wol.checked, bad)


class PacketTest(unittest.TestCase):
    def test_what_is_sent(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 0))
            sock.settimeout(5)
            with mock.patch.object(wol, "networks", lambda skip, public: {"127.0.0.1": "127.0.0.1"}), mock.patch.object(wol, "PORTS", (sock.getsockname()[1],)):
                self.assertEqual(wol.send(MAC, VPN), ["127.0.0.1"])
            self.assertEqual(sock.recv(500), b"\xff" * 6 + bytes.fromhex("001132aabbcc") * 16)
            self.assertEqual(wol.send_to(MAC, ["127.0.0.1:%d" % sock.getsockname()[1]])[0]["times"], 1)


class WatchTest(unittest.TestCase):
    """The rounds one by one, with a network that is made up."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.alive, self.clock = folder.name, set(), 0.0
        for patch in (mock.patch.object(awake, "ping", lambda ips: set(ips) & self.alive),
                      mock.patch.object(awake.time, "monotonic", lambda: self.clock), mock.patch.object(awake.Watch, "run", lambda _: None)):
            patch.start()
            self.addCleanup(patch.stop)
        self.watch, self.more = awake.Watch(self.folder), 0

    def again(self):
        self.more += 1
        return self.sent()

    def sent(self):
        return [{"to": "11.11.11.63", "ip": "", "times": 1}] + [{"to": ip, "ip": "", "times": 1, "ping": ip, "near": near} for ip, near in self.ips.items()]

    def add(self, ips=None, mac=MAC):
        self.ips = {"10.88.88.5": True, "11.11.11.20": True} if ips is None else ips
        self.watch.add({"name": "PC", "mac": mac}, self.sent(), self.again)
        return self.watch.pending[-1]

    def round(self, after=5.0):
        """As Watch.run does it."""
        jobs = list(self.watch.pending)
        self.watch.look([j for j in jobs if j["entry"]["state"] == "waiting"])
        for job in jobs:
            self.watch.repeat(job)
        self.clock += after
        return self.watch.items()[0]

    def test_ping(self):
        self.add()
        self.assertEqual(self.round()["state"], "waiting")
        self.alive = {"11.11.11.20"}
        last = self.round()
        self.assertEqual((last["state"], last["ip"], last["seconds"]), ("on", "11.11.11.20", 5))
        self.assertEqual((self.watch.pending, self.more), ([], 0))
        self.add()
        self.assertEqual(self.round()["state"], "already")

    def test_sent_again_a_few_times_then_the_end(self):
        self.add()
        for _ in range(63):
            last = self.round()
        self.assertEqual((last["state"], self.more), ("silent", len(awake.AGAIN)))
        self.assertEqual([p["times"] for p in last["places"]], [5, 5, 5])
        self.round()
        self.assertEqual(self.more, 4)

    def test_a_machine_that_cannot_be_asked(self):
        self.add({})
        self.assertEqual(self.round()["state"], "blind")
        for _ in range(42):
            last = self.round()
        self.assertEqual((last["state"], self.more), ("unseen", 4))

    def test_a_router_that_always_answers(self):
        self.alive = {"9.9.9.9"}
        self.add({"9.9.9.9": False, "11.11.11.20": True})
        self.assertEqual(self.round()["state"], "waiting")
        self.alive.add("11.11.11.20")
        self.assertEqual((self.round()["state"], self.watch.items()[0]["ip"]), ("on", "11.11.11.20"))
        self.add({"9.9.9.9": False})  # Nothing else to ask: sent a few times, and no wrong "on".
        self.assertEqual((self.round()["state"], self.watch.items()[0]["router"]), ("blind", True))
        for _ in range(42):
            last = self.round()
        self.assertEqual((last["state"], self.more), ("unseen", 4))
        self.alive = set()
        self.add({"9.9.9.9": False})
        self.round()
        self.alive = {"9.9.9.9"}  # Silent at first: this is the machine.
        self.assertEqual(self.round()["state"], "on")
        self.alive = {"9.9.9.8"}
        self.add({"9.9.9.9": False})
        self.round()
        self.ips = {"9.9.9.8": False}  # The name has another address now.
        self.watch.pending[0]["entry"]["places"][1]["ping"] = "9.9.9.8"
        self.assertEqual(self.round()["state"], "blind")

    def test_history(self):
        first = self.add()
        self.add(mac=OTHER)
        self.add()
        self.assertEqual([(h["id"], h["state"]) for h in self.watch.items()], [(3, "waiting"), (2, "waiting"), (1, "again")])
        self.watch.finish(first, "on")  # Too late.
        self.assertEqual(self.watch.items()[2]["state"], "again")
        self.assertEqual([h["state"] for h in awake.Watch(self.folder).items()], ["unknown", "unknown", "again"])
        for _ in range(60):
            self.add()
        self.assertEqual((len(self.watch.items()), len(self.watch.pending)), (awake.KEPT, 2))
        files.save(os.path.join(self.folder, "wol-history.json"), {"x": 1})
        self.assertEqual(awake.Watch(self.folder).items(), [])


for name in [n for n in dir(WebTest) if n.startswith("test_") and n not in vars(WolTest)]:
    setattr(WolTest, name, None)
del WebTest, SecurityTest

if __name__ == "__main__":
    unittest.main()
