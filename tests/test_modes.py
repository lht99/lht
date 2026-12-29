"""Both modes on Linux and Windows, with fake system commands and the real punch server."""
import ipaddress
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "windows" / "app"))
from tests.test_punch import SERVER_KEY, FakeWg, puncher
from tests.test_web import CONF, NEW, LiveWg
from wgpunch import client, files, gateway, linux, server, start
from wgpunch.web import new_setup_code
from wgpunch.wg import WgError


class Machine:
    """`ip` and `iptables` as far as linux.py needs them."""

    def __init__(self, legacy=False, conntrack=True):
        self.rules, self.routing, self.commands, self.legacy, self.conntrack = [], [], [], legacy, conntrack

    def call(self, *command, quiet=False):
        words = list(command)
        self.commands.append(" ".join(words))
        if words[0].startswith("iptables"):
            if words[0] == "iptables" and self.legacy:
                return None
            table, rest = words[3], words[4:]
            if rest[0] == "-S":
                return "\n".join(map(str, self.rules))
            key = (table, rest[1], " ".join(rest[2:]))
            if rest[0] == "-C":
                return "" if key in self.rules else None
            if "conntrack" in key[2] and not self.conntrack:
                return None
            self.rules.append(key)
            return ""
        if words[2:4] == ["rule", "del"]:
            found = next((r for r in self.routing if r[0] == words[1] and r[1] == words[5]), None)
            if found is None:
                return None
            self.routing.remove(found)
        elif words[2:4] == ["rule", "add"]:
            self.routing.append((words[1], words[5], " ".join(words[6:])))
        elif words[1:] == ["-4", "route", "show", "default"]:
            return "default via 10.0.0.1 dev ens3 proto dhcp"
        return ""


class LinuxTest(unittest.TestCase):
    def machine(self, **options):
        machine = Machine(**options)
        for name, value in (("call", machine.call), ("exists", lambda name: False), ("switch", lambda name: None)):
            patch = mock.patch.object(linux, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        return machine

    def test_gateway_rules_are_complete_and_added_once(self):
        machine = self.machine()
        rules = linux.gateway_rules("wg88", "10.88.88.0/24", linux.outside(), 51888)
        self.assertEqual(linux.ensure(rules), (8, []))
        self.assertEqual(linux.ensure(rules), (0, []))
        for rule in (("nat", "POSTROUTING", "-s 10.88.88.0/24 -o ens3 -j MASQUERADE"), ("filter", "FORWARD", "-i wg88 -o ens3 -j ACCEPT"),
                     ("filter", "INPUT", "-p udp --dport 51888 -j ACCEPT")):
            self.assertIn(rule, machine.rules)
        machine.rules.pop(1)  # Somebody flushed the NAT.
        self.assertEqual(linux.ensure(rules), (1, []))

    def test_clients_are_kept_apart_on_request(self):
        machine, wanted, seen = self.machine(), [True, False], []
        rule = ("mangle", "FORWARD", "-i wg88 -o wg88 -j DROP")
        plain = machine.call

        def call(*command, quiet=False):
            if command[0].startswith("iptables") and command[4] == "-D":
                key = (command[3], command[5], " ".join(command[6:]))
                return machine.rules.remove(key) or "" if key in machine.rules else None
            return plain(*command, quiet=quiet)

        def wait(_):
            seen.append(rule in machine.rules)
            if not wanted:
                raise KeyboardInterrupt
        with mock.patch.object(linux, "call", call), mock.patch.object(linux.changed, "wait", wait), self.assertRaises(KeyboardInterrupt):
            linux.keep_rules("wg88", "10.88.88.0/24", 51888, lambda: wanted.pop(0))
        self.assertEqual(seen, [True, False])
        self.assertEqual(len(machine.rules), 8)

    def test_old_kernel_of_a_nas(self):
        machine = self.machine(legacy=True, conntrack=False)
        self.assertEqual(linux.ensure(linux.gateway_rules("wg88", "10.88.88.0/24", "eth0", 1)), (8, []))
        self.assertTrue(any("-m state --state RELATED,ESTABLISHED" in r[2] for r in machine.rules))

    def test_client_sends_everything_through_the_gateway_and_cleans_up(self):
        machine = self.machine()
        ran = []
        wg = type("Wg", (), {"interface": "wg88", "run": lambda self, *a, **k: ran.append((a, k)) or ""})()
        system = linux.LinuxClient(wg)
        config = {"private_key": "P", "listen_port": 51822, "server_public_key": "S", "address": "10.88.88.3/24", "network": "10.88.88.0/24",
                  "settings": {"internet": True, "dns": "", "endpoint": "1.1.1.1:51888"}}
        system.up(config)
        self.assertIn("FwMark = 51888", ran[0][1]["input"])
        self.assertIn("AllowedIPs = 0.0.0.0/0, ::/0", ran[0][1]["input"])
        four = sorted(r[1:] for r in machine.routing if r[0] == "-4")
        self.assertEqual(four, [("30880", "table main suppress_prefixlength 0"), ("30881", "not fwmark 51888 table 51888")])
        system.up(config)
        self.assertEqual(len(machine.routing), 4)
        config["settings"]["internet"] = False
        system.apply(config)
        self.assertEqual(machine.routing, [])
        self.assertEqual(ran[-1][0][-1], "10.88.88.0/24")
        config["settings"]["internet"] = True
        system.apply(config)
        system.down()
        self.assertEqual(machine.routing, [])
        self.assertEqual(machine.commands[-1], "ip link del dev wg88")

    def test_start_after_a_restore(self):
        from wgpunch import backup
        with tempfile.TemporaryDirectory() as folder:
            path, conf, calls = folder + "/server.json", [], []
            files.save(path, {"a": 1, "restored": True})
            files.save(path + backup.BEFORE, {"config": {"a": 0}, "conf": "OLD"})
            backup.finish(path, files.load(path), conf.append, lambda: calls.append(1))
            self.assertEqual((files.load(path), calls, conf), ({"a": 1}, [1], []))
            backup.finish(path, files.load(path), conf.append, lambda: calls.append(2))
            self.assertEqual(calls, [1])

            def fails():
                raise WgError("no")
            files.save(path, {"a": 1, "restored": True})
            with self.assertRaises(SystemExit) as end:
                backup.finish(path, files.load(path), conf.append, fails)
            self.assertEqual((end.exception.code, files.load(path), conf), (3, {"a": 0}, ["OLD"]))

    def test_running_gateway_is_renamed(self):
        machine, links = self.machine(), {"wg88"}
        plain = machine.call

        def call(*command, quiet=False):
            if "name" in command:
                links.remove(command[4])
                links.add(command[6])
            if command[0].startswith("iptables") and "-D" in command:
                key = (command[3], command[5], " ".join(command[6:]))
                if key not in machine.rules:
                    return None
                machine.rules.remove(key)
                return ""
            return plain(*command, quiet=quiet)
        rules = linux.gateway_rules("wg88", "10.88.88.0/24", "ens3", 51888)
        with tempfile.TemporaryDirectory() as folder, mock.patch.multiple(start, STATE=folder, SERVER=folder + "/server.json"), \
                mock.patch.object(linux, "call", call), mock.patch.object(linux, "exists", lambda name: name in links), \
                mock.patch.object(start, "WireGuard", lambda name: type("W", (), {"public_key": lambda s: "OTHER"})()):
            linux.ensure(rules)
            text = CONF.replace("PrivateKey", "PostUp = iptables -I FORWARD -i wg88 -o ens3 -j ACCEPT\nPrivateKey") + "# wg88\n"
            Path(folder, "wg88.conf").write_text(text)
            config = {"interface": "wg88", "wg_conf": folder + "/wg88.conf", "public_key": "K", "clients": {"a": {}}}
            links.add("lht")  # Taken by something else: nothing changes.
            self.assertEqual(start.follow_name(config), config)
            self.assertEqual(os.listdir(folder), ["wg88.conf"])
            links.remove("lht")
            new = start.follow_name(config)
            self.assertEqual((new["interface"], new["clients"], links), ("lht", {"a": {}}, {"lht"}))
            self.assertEqual(sorted(os.listdir(folder)), ["lht.conf", "server.json"])
            self.assertEqual(Path(new["wg_conf"]).read_text(), text.replace("-i wg88", "-i lht"))
            self.assertFalse([r for r in machine.rules if "wg88" in r[2].split()])
            self.assertEqual(files.load(folder + "/server.json"), new)
            self.assertEqual(start.follow_name(new), new)

    def test_new_gateway_and_its_code(self):
        self.machine()
        with tempfile.TemporaryDirectory() as folder, mock.patch.multiple(start, STATE=folder, SERVER=folder + "/server.json"), \
                mock.patch.object(start, "public_ip", lambda: "1.1.1.1"), mock.patch.object(start, "serve", lambda path: None), \
                mock.patch.object(start.threading, "Thread"), mock.patch.object(start, "WireGuard", lambda name: type("W", (), {
                    "interface": name, "new_keys": lambda s: ("PRIVATE", NEW), "listen_port": lambda s: 51888})()), \
                mock.patch.dict(os.environ, {"DOMAIN": "gw.example.com"}), mock.patch("builtins.print") as shown:
            start.run_gateway()
            first = shown.call_args[0][0]
            start.run_gateway()
            second = shown.call_args[0][0]
            self.assertRegex(first, r"Mã cài đặt: \d{8}\n.*https://gw\.example\.com/#ma=\d{8}")
            self.assertNotEqual(first, second)
            config = files.load(folder + "/server.json")
            self.assertEqual((config["endpoint"], config["url"], config["port"]), ("1.1.1.1:51888", "https://gw.example.com", 3344))
            conf = Path(folder, "lht.conf").read_text()
            self.assertIn("Address = 10.88.88.1/24\nListenPort = 51888\nMTU = 1420", conf)
            self.assertEqual(str(gateway.network_of(conf)), "10.88.88.0/24")
            config["admin_password"] = "x"
            files.save(folder + "/server.json", config)
            count = shown.call_count
            start.run_gateway()
            self.assertEqual(shown.call_count, count)
            files.save(folder + "/server.json", dict(config, otp_secret="S", otp_last=1))
            for value, left in (("1", False), ("1", True), ("2", False)):
                with mock.patch.dict(os.environ, {"RESET_OTP": value}):
                    start.run_gateway()
                config = files.load(folder + "/server.json")
                self.assertEqual(("otp_secret" in config, config["admin_password"]), (left, "x"))
                files.save(folder + "/server.json", dict(config, otp_secret="S"))
            for value, again in (("1", True), ("1", False), ("2", True)):
                with mock.patch.dict(os.environ, {"RESET_PASSWORD": value}):
                    start.run_gateway()
                config = files.load(folder + "/server.json")
                self.assertEqual("admin_password" not in config, again)
                files.save(folder + "/server.json", dict(config, admin_password="x"))


class Behind:
    """The punch server as Cloudflare shows it."""

    def __init__(self, test):
        folder = tempfile.TemporaryDirectory()
        test.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "server.json")
        Path(folder.name, "wg88.conf").write_text(CONF)
        config = {"endpoint": "1.1.1.1:51888", "interface": "wg88", "public_key": SERVER_KEY, "wg_conf": os.path.join(folder.name, "wg88.conf"),
                  "trusted_proxies": ["127.0.0.1"], "clients": {}, "url": "x"}
        new_setup_code(config)
        files.save(self.path, config)
        self.app = server.PunchServer(self.path, puncher(LiveWg()))
        handler = server.make_handler(self.app)
        handler.visitor = lambda h: ipaddress.ip_address("8.8.4.4")
        web = server.HttpServer(("127.0.0.1", 0), handler)
        self.url = "http://127.0.0.1:%d" % web.server_address[1]
        files.save(self.path, dict(config, url=self.url))
        threading.Thread(target=web.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        test.addCleanup(web.server_close)
        test.addCleanup(web.shutdown)

    def code(self, name="pc"):
        return self.app.web.new_link(name, "client", "")["windows"].split("/i/")[1].split("/")[0]


class ClientWg(FakeWg):
    def __init__(self, interface="wg88"):
        super().__init__([SERVER_KEY])
        self.interface, self.ran = interface, []

    def new_keys(self):
        return "PRIVATE", NEW

    def run(self, *args, **options):
        self.ran.append(args)
        return ""


class EnrollTest(unittest.TestCase):
    def test_enroll_then_follow_the_admin_page(self):
        behind, wg = Behind(self), ClientWg()
        config = client.enroll(behind.url, behind.code(), wg)
        self.assertEqual(config["settings"], {"internet": True, "dns": "1.1.1.1, 9.9.9.9", "endpoint": "1.1.1.1:51888"})
        applied, saved = [], []
        system = client.System(wg)
        system.manages, system.apply = True, lambda c: applied.append(dict(c["settings"]))
        agent = client.Agent(config, wg, puncher=puncher(wg), system=system, save=saved.append)
        agent.pull()
        self.assertEqual(applied, [])
        behind.app.web.save_client("pc", False, "9.9.9.9")
        agent.pull()
        self.assertEqual(applied, [{"internet": False, "dns": "9.9.9.9", "endpoint": "1.1.1.1:51888"}])
        self.assertTrue(saved)
        self.assertTrue(agent.connect())
        self.assertEqual(agent.public, "8.8.4.4:51821")
        agent.direct.ask()  # Nobody else is there.
        self.assertEqual(agent.direct.wanted, {})
        for state, shown in ((False, True), (True, False), (False, True), (None, False)):
            agent.line.internet = state
            agent.direct.ask()
            self.assertEqual(behind.app.pairs.offline("pc"), shown)
        agent.api.token = "x"
        with self.assertRaises(client.ApiError):
            agent.direct.ask()


    def test_removed_client_gets_its_network_back(self):
        behind, wg = Behind(self), ClientWg()
        config = client.enroll(behind.url, behind.code(), wg)
        calls, system = [], client.System(wg)
        system.manages, system.local = True, lambda: "192.168.1.2"
        system.apply, system.down, system.up = (lambda c: calls.append("apply")), (lambda: calls.append("down")), (lambda c: calls.append("up"))
        agent = client.Agent(config, wg, puncher=puncher(wg), system=system)
        config = files.load(behind.path)
        kept = config["clients"].pop("pc")
        files.save(behind.path, config)
        with mock.patch.multiple(client, CHECK_SECONDS=0.01, RETRY_SECONDS=(0.01,)):
            threading.Thread(target=agent.run, daemon=True).start()

            def wait(test):
                end = time.time() + 5
                while not test() and time.time() < end:
                    agent.wake.set()
                    time.sleep(0.02)
                self.assertTrue(test())
            wait(lambda: agent.removed)
            self.assertEqual(calls, ["down"])
            self.assertIn("đã bị xóa", agent.note)
            config["clients"]["pc"] = kept
            files.save(behind.path, config)
            wait(lambda: not agent.removed)
            self.assertEqual(calls, ["down", "up"])
            agent.paused = True

    def test_failed_change_is_tried_again(self):
        behind, wg = Behind(self), ClientWg()
        config = client.enroll(behind.url, behind.code(), wg)
        system, tried = client.System(wg), []

        def apply(new):
            tried.append(new["settings"]["internet"])
            if len(tried) == 1:
                raise WgError("busy")
        system.manages, system.apply = True, apply
        agent = client.Agent(config, wg, puncher=puncher(wg), system=system)
        behind.app.web.save_client("pc", False, "")
        with self.assertRaises(WgError):
            agent.pull()
        agent.pull()
        self.assertEqual((tried, agent.config["settings"]["internet"]), ([False, False], False))


@unittest.skipUnless(os.name == "nt", "Windows only")
class WindowsTest(unittest.TestCase):
    def setUp(self):
        import client_app
        import service
        self.app_module, self.service = client_app, service
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state, self.tunnels = Path(folder.name), []

        def quick(action, path):
            self.tunnels.append(action)
            self.running = [path.stem] if action == "up" else []
            return ""
        self.running = []
        for name, value in (("quick", quick), ("running", lambda: self.running), ("service_exists", lambda name: False), ("allow", lambda *a: True)):
            patch = mock.patch.object(client_app.win, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_client_from_package_to_switch(self):
        behind = Behind(self)
        module = self.app_module
        with mock.patch.object(module, "WireGuard", ClientWg), mock.patch("wgpunch.client.Puncher", lambda wg: puncher(wg)), \
                mock.patch.object(module.WindowsClient, "mark", lambda self: 0):
            app = module.App(self.state, {"mode": "client", "url": behind.url, "code": behind.code()})
            app.start()
            deadline = time.time() + 10
            while not app.status().get("connected") and time.time() < deadline:
                time.sleep(0.05)
            status = app.status()
            self.assertTrue(status["connected"], status)
            self.assertEqual((status["address"], status["internet"], status["on"]), ("10.88.88.3", True, True))
            stored = (self.state / "client.json").read_text()
            self.assertNotIn("PRIVATE", stored)
            self.assertNotIn(app.agent.config["token"], stored)
            self.assertEqual(module.load(self.state / "client.json")["private_key"], "PRIVATE")
            conf = module.keep.read_tunnel(self.state / "wireguard" / "lht.conf")
            self.assertIn("DNS = 1.1.1.1, 9.9.9.9\n", conf)
            self.assertIn("AllowedIPs = 0.0.0.0/1, 128.0.0.0/1, ::/1, 8000::/1\n", conf)
            self.assertFalse(app.call("/api/off", {})["on"])
            self.assertEqual(self.tunnels, ["up", "down"])
            self.assertTrue(app.call("/api/on", {})["on"])
            app.agent.paused = True

    def test_used_code_is_explained_and_a_new_link_works(self):
        behind, module = Behind(self), self.app_module
        with mock.patch.object(module, "WireGuard", ClientWg), mock.patch("wgpunch.client.Puncher", lambda wg: puncher(wg)), \
                mock.patch.object(module.WindowsClient, "mark", lambda self: 0):
            app = module.App(self.state, {"mode": "client", "url": behind.url, "code": "x" * 32})
            app.start()
            self.assertIn("hết hạn", app.status()["message"])
            with self.assertRaises(ValueError):
                app.call("/api/code", {"link": "hello"})

    def test_page_refuses_other_sites(self):
        module = self.app_module
        web = module.ThreadingHTTPServer(("127.0.0.1", 0), None)
        port = web.server_address[1]
        web.RequestHandlerClass = module.handler(module.App(self.state, {}), port)
        threading.Thread(target=web.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(web.server_close)
        self.addCleanup(web.shutdown)

        def ask(path, headers=None, data=None):
            request = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data, headers or {})
            try:
                with urllib.request.urlopen(request, timeout=5) as answer:
                    return answer.status, answer.read()
            except urllib.error.HTTPError as exc:
                return exc.code, exc.read()
        for path in ("/", "/app.js", "/style.css", "/ready"):
            self.assertEqual(ask(path)[0], 200, path)
        self.assertEqual(ask("/", {"Host": "evil.example"})[0], 403)
        self.assertEqual(ask("/api/status", data=b"{}")[0], 403)
        self.assertEqual(ask("/api/status", {"Origin": "https://evil.example"}, b"{}")[0], 403)
        status, body = ask("/api/status", {"Origin": "http://127.0.0.1:%d" % port}, b"{}")
        self.assertEqual((status, json.loads(body)["registered"]), (200, False))

    def test_gateway(self):
        service, served = self.service, []
        with mock.patch.object(service, "public_ip", lambda: "1.1.1.1"), mock.patch.object(service, "serve", lambda *a: served.append(a)), \
                mock.patch.object(service, "share", lambda *a: None), mock.patch.object(service, "WireGuard", ClientWg), mock.patch("builtins.print"):
            service.run_gateway(self.state, {"mode": "gateway", "domain": "gw2.example.com"})
            path, store = served[0]
            self.assertRegex((self.state / "first-code.txt").read_text(), r"^\d{8}$")
            self.assertEqual(files.load(path)["url"], "https://gw2.example.com")
            self.assertIn("Address = 10.88.88.1/24", store.read())
            store.write(store.read() + "# x\n")
            self.assertTrue(store.read().endswith("# x\n"))
            self.assertNotIn(b"Address", (self.state / "wireguard" / "lht.conf.dpapi").read_bytes())
            self.assertEqual(self.tunnels, ["up"])


if __name__ == "__main__":
    unittest.main()
