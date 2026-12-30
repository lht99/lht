import base64
import hashlib
import http.client
import io
import json
import os
import re
import socket
import tarfile
import tempfile
import threading
import time
import unittest
import zipfile
from unittest import mock

from tests.test_punch import KEY, SERVER_KEY, FakeWg, puncher
from wgpunch import files, totp, web
from wgpunch.peers import without_peer
from wgpunch.server import HttpServer, PunchServer, make_handler, token_hash
from wgpunch.web import new_setup_code, password_hash

NEW = "C" * 42 + "A="
CONF = "[Interface]\nAddress = 10.88.88.1/24\nListenPort = 51888\nPrivateKey = HIDDEN\n\n# laptop\n[Peer]\nPublicKey = %s\nAllowedIPs = 10.88.88.2/32\n" % KEY
URL = "https://punch.example.com"


class LiveWg(FakeWg):
    def __init__(self):
        super().__init__([KEY])
        self.allowed = {KEY: "10.88.88.2/32"}

    def run(self, *args, **_):
        if args[0] == "pubkey":
            return base64.b64encode(hashlib.sha256(_["input"].encode()).digest()).decode()
        if args[0] == "show":
            value = {"allowed-ips": None, "transfer": "5\t6", "latest-handshakes": "7", "endpoints": "(none)"}[args[2]]
            return "\n".join("%s\t%s" % (k, value or v) for k, v in self.allowed.items())
        if args[4] == "remove":
            del self.allowed[args[3]]
            self.keys.remove(args[3])
        else:
            self.allowed[args[3]] = args[5]
            self.keys.append(args[3])
        return ""

    def new_keys(self):
        return "PRIVATE", NEW


class WebTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path, self.conf = os.path.join(folder.name, "server.json"), os.path.join(folder.name, "wg88.conf")
        with open(self.conf, "w") as handle:
            handle.write(CONF)
        files.save(self.path, {"url": URL, "endpoint": "1.1.1.1:51888", "interface": "wg88", "public_key": SERVER_KEY, "wg_conf": self.conf,
                               "trusted_proxies": ["127.0.0.1"], "admin_password": password_hash("right"),
                               "clients": {"laptop": {"public_key": KEY, "listen_port": 51821, "token_sha256": token_hash("t")}}})
        self.wg = LiveWg()
        self.app = PunchServer(self.path, puncher(self.wg))
        server = HttpServer(("127.0.0.1", 0), make_handler(self.app))
        self.port, self.cookie = server.server_address[1], None
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def raw(self, method, path, body=None, ip="8.8.4.4", origin=URL, accept="*/*"):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"CF-Connecting-IP": ip, "Origin": origin, "Accept": accept}
        if self.cookie:
            headers["Cookie"] = "a=b; " + self.cookie
        connection.request(method, path, None if body is None else json.dumps(body), headers)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response, data

    def post(self, path, body=None, **options):
        response, data = self.raw("POST", path, body or {}, **options)
        return response.status, json.loads(data)

    def login(self):
        response, _ = self.raw("POST", "/api/login", {"username": "admin", "password": "right"})
        self.assertEqual(response.status, 200)
        self.assertRegex(response.headers["Set-Cookie"], "Secure; HttpOnly; SameSite=Strict")
        self.cookie = response.headers["Set-Cookie"].split(";")[0]

    def text(self):
        with open(self.conf) as handle:
            return handle.read()

    def link(self, name="pc"):
        status, data = self.post("/api/link", {"name": name})
        self.assertEqual(status, 200, data)
        return re.search(r"/i/([^/]+)/", data["windows"]).group(1)

    def test_everything_needs_a_session(self):
        for path in ("status", "link", "phone", "remove", "logout", "other"):
            self.assertEqual(self.post("/api/" + path, {"name": "laptop"})[0], 401)
        self.assertEqual(self.text(), CONF)

    def test_login_origin_limit_and_logout(self):
        self.assertEqual(self.post("/api/login", {"username": "admin", "password": "right"}, origin="https://evil.example")[0], 403)
        for _ in range(5):
            self.assertEqual(self.post("/api/login", {"username": "admin", "password": "wrong"})[0], 403)
        self.assertEqual(self.post("/api/login", {"username": "admin", "password": "right"})[0], 429)
        self.assertEqual(self.post("/api/login", {"username": "admin", "password": ["x"]}, ip="1.0.0.1")[0], 403)
        response, _ = self.raw("POST", "/api/login", {"username": "admin", "password": "right"}, ip="1.0.0.1")
        self.cookie = response.headers["Set-Cookie"].split(";")[0]
        self.assertEqual(self.post("/api/status")[0], 200)
        self.assertEqual(self.post("/api/remove", {"name": "laptop"}, origin="https://evil.example")[0], 403)
        self.assertEqual(self.post("/api/logout")[0], 200)
        self.assertEqual(self.post("/api/status")[0], 401)

    def test_change_password(self):
        new = {"username": "Boss", "old": "right", "new": "a longer one"}
        self.assertEqual(self.post("/api/password", new)[0], 401)
        self.login()
        other = self.cookie
        self.login()
        self.assertEqual(self.post("/api/password", dict(new, old="wrong"))[0], 403)
        self.assertEqual(self.post("/api/password", dict(new, new="short"))[0], 400)
        response, _ = self.raw("POST", "/api/password", new)
        self.assertEqual(response.status, 200)
        self.assertEqual(self.post("/api/status")[0], 401)
        self.cookie = other
        self.assertEqual(self.post("/api/status")[0], 401)
        self.cookie = response.headers["Set-Cookie"].split(";")[0]
        self.assertEqual(self.post("/api/status")[0], 200)
        self.assertEqual(self.post("/api/login", {"username": "admin", "password": "right"})[0], 403)
        self.assertEqual(self.post("/api/login", {"username": "admin", "password": "a longer one"})[0], 403)
        self.assertEqual(self.post("/api/login", {"password": "a longer one"})[0], 403)
        self.assertEqual(self.post("/api/login", {"username": "boss", "password": "a longer one"})[0], 200)
        self.assertEqual(self.post("/api/status")[1]["username"], "Boss")
        self.assertEqual(self.post("/api/first")[1], {"first": False, "username": "", "otp": False})
        for bad in ("", "a b", None, "x" * 65):
            self.assertEqual(self.post("/api/password", dict(new, username=bad, old="a longer one"))[0], 400)
        self.assertIn("laptop", files.load(self.path)["clients"])

    def test_new_password_ends_sessions(self):
        self.login()
        config = files.load(self.path)
        config["admin_password"] = password_hash("other")
        files.save(self.path, config)
        self.assertEqual(self.post("/api/status")[0], 401)

    def test_enroll_once_then_punch_then_remove(self):
        self.login()
        code = self.link()
        response, script = self.raw("GET", "/punch/-/i/%s/windows.ps1" % code)
        self.assertEqual(response.status, 200)
        self.assertIn(code.encode(), script)
        self.assertNotRegex(script, rb"@[A-Z]+@")
        _, archive = self.raw("GET", "/punch/-/i/%s/lht-docker-client.tar.gz" % code)
        names = tarfile.open(fileobj=io.BytesIO(archive)).getnames()
        self.assertIn("lht/wgpunch/client.py", names)
        self.assertIn("lht/.env", names)
        self.assertFalse([n for n in names if n.endswith(".json")])
        self.assertEqual(self.post("/enroll", {"code": code, "public_key": "bad\nPostUp = x"})[0], 400)
        self.assertEqual(self.post("/enroll", {"code": code, "public_key": KEY})[0], 409)
        status, client = self.post("/enroll", {"code": code, "public_key": NEW})
        self.assertEqual((status, client["address"], client["listen_port"]), (200, "10.88.88.3/24", 51822))
        self.assertEqual(self.post("/enroll", {"code": code, "public_key": "D" * 42 + "A="})[0], 404)
        self.assertEqual(self.raw("GET", "/punch/-/i/%s/windows.ps1" % code)[0].status, 404)
        self.assertTrue(self.text().startswith(CONF))
        self.assertIn("PublicKey = %s\nAllowedIPs = 10.88.88.3/32" % NEW, self.text())
        self.assertNotIn(client["token"], json.dumps(files.load(self.path)))
        self.assertEqual([c["name"] for c in self.post("/api/status")[1]["clients"]], ["laptop", "pc"])
        self.assertEqual(self.post("/api/remove", {"name": "pc"})[0], 200)
        self.assertEqual((self.text(), list(self.wg.allowed)), (CONF, [KEY]))

    def test_new_link_replaces_old_and_names_are_checked(self):
        self.login()
        first, second = self.link(), self.link()
        self.assertEqual(self.raw("GET", "/punch/-/i/%s/linux.sh" % first)[0].status, 404)
        self.assertEqual(self.raw("GET", "/punch/-/i/%s/docker.sh" % second)[0].status, 200)
        self.assertEqual(self.raw("GET", "/punch/-/i/%s/server.json" % second)[0].status, 404)
        for name, status in (("laptop", 409), ("a b", 400), ("x\n[Peer]", 400), (None, 400)):
            self.assertEqual(self.post("/api/link", {"name": name})[0], status)

    def test_docker_uses_the_released_image(self):
        self.login()
        for wanted in ({"name": "nas"}, {"mode": "gateway", "domain": "gw2.example.com"}):
            data = self.post("/api/link", wanted)[1]
            code, text = data["docker"].split("/")[6], data["compose"]
            for line in ("    image: lht99/lhtpunch:latest\n", "    pull_policy: always\n", "      - lht-state:/state\n", '      WG_MODE: "%s"\n' % data["mode"]):
                self.assertIn(line, text)
            self.assertNotIn("example.com", text.replace(URL, "").replace("gw2.example.com", ""))
            self.assertNotIn("MA_CAI", text)
            if data["mode"] == "client":
                self.assertIn('PUNCH_URL: "%s"\n      PUNCH_CODE: "%s"\n' % (URL, code), text)
            script = self.raw("GET", "/punch/-/i/%s/docker.sh" % code)[1].decode()
            self.assertIn(text.strip(), script)
            self.assertNotRegex(script, "@[A-Z]+@")
            self.assertNotIn("docker build", script)

    def test_program_takes_over_a_client_made_on_the_page(self):
        self.login()
        self.assertEqual(self.post("/api/link", {"name": "pc", "existing": True})[0], 404)
        self.assertEqual(self.post("/api/phone", {"name": "pc", "quota": 10 ** 9})[0], 200)
        self.assertEqual(self.post("/api/share", {"name": "pc", "user": "guest"})[0], 200)
        data = self.post("/api/link", {"name": "pc", "existing": True})[1]
        code, key = data["docker"].split("/")[6], "D" * 42 + "A="
        self.assertEqual(self.post("/api/link", {"name": "pc", "existing": True})[1], data)  # The same until it is used,
        with mock.patch.object(web.time, "monotonic", lambda now=time.monotonic(): now + 10 ** 7):
            self.assertEqual(self.raw("GET", "/punch/-/i/%s/docker.sh" % code)[0].status, 200)  # for ever,
        self.app.web = web.Web(self.app, self.app.peers)  # and after a restart.
        self.login()
        self.assertNotIn(code, json.dumps(self.post("/api/status")[1]))
        self.post("/api/new-qr", {"name": "pc"})  # Takes the command back.
        self.assertEqual(self.raw("GET", "/punch/-/i/%s/docker.sh" % code)[0].status, 404)
        self.post("/api/share", {"name": "pc", "user": "guest"})
        code = self.post("/api/link", {"name": "pc", "existing": True})[1]["docker"].split("/")[6]
        self.assertTrue(self.post("/api/qr", {"name": "pc"})[0] == 200)  # Nothing changes before the program is installed.
        for bad, status in (("bad", 400), (None, 400), (KEY, 409), (NEW, 409), (SERVER_KEY, 400)):
            self.assertEqual(self.post("/enroll", {"code": code, "public_key": bad})[0], status)
        status, client = self.post("/enroll", {"code": code, "public_key": key})
        self.assertEqual((status, client["address"], client["listen_port"]), (200, "10.88.88.3/24", 51822))
        self.assertEqual(self.wg.allowed, {KEY: "10.88.88.2/32", key: "10.88.88.3/32"})
        saved = files.load(self.path)["clients"]["pc"]
        self.assertEqual((saved["agent"], saved["quota"], saved["token_sha256"]), (True, 10 ** 9, token_hash(client["token"])))
        self.assertFalse({"private_key", "share", "punch_code"} & set(saved))
        self.assertEqual(self.post("/enroll", {"code": code, "public_key": "E" * 42 + "A="})[0], 404)
        self.assertEqual(self.post("/api/link", {"name": "pc", "existing": True})[0], 409)

    def test_name_after_the_address(self):
        self.login()
        keys = iter("DEFG")
        self.wg.new_keys = lambda: ("PRIVATE", next(keys) * 42 + "A=")
        for number in (3, 4):
            status, data = self.post("/api/phone", {"name": ""})
            self.assertEqual((status, data["name"], data["link"].split("#")[0]), (200, "lht_tunnel_%d" % number, URL + "/punch/%d" % number))
        self.assertIn("# lht_tunnel_4\n", self.text())
        self.post("/api/remove", {"name": "lht_tunnel_3"})
        self.assertEqual(self.post("/api/phone", {"name": "lht_tunnel_3"})[0], 200)
        self.post("/api/remove", {"name": "lht_tunnel_4"})
        self.assertEqual(self.post("/api/phone", {"name": ""})[1]["name"], "lht_tunnel_4")
        for bad in (None, " ", 0):
            self.assertEqual(self.post("/api/phone", {"name": bad})[0], 400)

    def test_gateway_compose(self):
        self.assertEqual(self.post("/api/gateway-compose")[0], 401)
        self.login()
        self.assertIn('DOMAIN: "punch.example.com"\n', self.post("/api/gateway-compose")[1]["compose"])

    def test_phone(self):
        self.login()
        status, data = self.post("/api/phone", {"name": "phone"})
        self.assertEqual(status, 200)
        self.assertIn("PrivateKey = PRIVATE\nAddress = 10.88.88.3/24", data["conf"])
        self.assertIn("ListenPort = 51822\nDNS = 1.1.1.1, 9.9.9.9\n\n[Peer]", data["conf"])
        self.assertIn("AllowedIPs = 0.0.0.0/0, ::/0\n", data["conf"])
        self.assertTrue(data["qr"].startswith("<svg"))
        self.assertNotIn("PRIVATE", self.text())
        self.assertRegex(data["link"], "^%s/punch/3#[a-z0-9]{8}$" % re.escape(URL))
        self.assertEqual(self.post("/api/qr", {"name": "phone"}), (200, data))  # The same again, at any time.
        self.assertNotIn("PRIVATE", json.dumps(self.post("/api/status")[1]))
        self.assertEqual({c["name"]: c["qr"] for c in self.post("/api/status")[1]["clients"]}, {"laptop": False, "phone": True})
        self.post("/api/client", {"name": "phone", "internet": False, "dns": ""})
        self.assertIn("AllowedIPs = 10.88.88.0/24", self.post("/api/qr", {"name": "phone"})[1]["conf"])
        self.assertEqual(self.post("/api/qr", {"name": "laptop"})[0], 409)  # From before keys were kept.
        self.assertEqual(self.post("/api/qr", {"name": "nobody"})[0], 404)
        self.cookie = "__Host-punch-phone=" + data["link"].split("#")[1]
        self.assertEqual(self.post("/api/qr", {"name": "phone"})[0], 401)  # The punch code opens nothing else.

    def test_key_is_forgotten_on_request(self):
        self.assertEqual(self.post("/api/forget-key", {"name": "phone"})[0], 401)
        self.login()
        self.post("/api/phone", {"name": "phone"})
        self.post("/api/share", {"name": "phone", "user": "friend"})
        allowed, text = dict(self.wg.allowed), self.text()
        self.assertEqual(self.post("/api/forget-key", {"name": "phone"})[0], 200)
        client = files.load(self.path)["clients"]["phone"]
        self.assertFalse({"private_key", "share"} & set(client))
        self.assertEqual((self.wg.allowed, self.text()), (allowed, text))  # The device goes on.
        self.assertEqual((self.post("/api/qr", {"name": "phone"})[0], self.post("/api/punch-link", {"name": "phone"})[0]), (409, 200))
        self.assertNotIn('"private_key": "PRIVATE"', json.dumps(self.post("/api/backup")[1]["clients"]))
        self.assertEqual([self.post("/api/forget-key", {"name": n})[0] for n in ("phone", "nobody", None)], [409, 404, 404])
        self.assertEqual(self.post("/api/new-qr", {"name": "phone"})[0], 200)

    def test_new_qr_keeps_address_and_cuts_the_old_key(self):
        self.login()
        links = {c["name"]: c["punch"] for c in self.post("/api/status")[1]["clients"]}
        self.assertEqual(links, {"laptop": URL + "/punch/2"})
        status, data = self.post("/api/new-qr", {"name": "laptop"})
        self.assertEqual(status, 200, data)
        self.assertIn("Address = 10.88.88.2/24\nListenPort = 51821", data["conf"])
        self.assertEqual(self.wg.allowed, {NEW: "10.88.88.2/32"})
        self.assertEqual(self.text(), CONF.replace(KEY, NEW))
        config = files.load(self.path)
        self.assertEqual(config["clients"]["laptop"]["public_key"], NEW)
        config["clients"]["laptop"]["agent"] = True
        files.save(self.path, config)
        self.assertEqual(self.post("/api/new-qr", {"name": "laptop"})[0], 409)
        self.assertEqual(self.post("/api/new-qr", {"name": "nobody"})[0], 404)

    def test_settings(self):
        self.assertEqual(self.post("/api/settings")[0], 401)
        self.login()
        good = {"endpoint": "9.9.9.9:51888", "internet": False, "dns": "9.9.9.9 1.1.1.1", "between": False}
        self.assertEqual(self.post("/api/settings")[1], {"endpoint": "1.1.1.1:51888", "internet": True, "dns": "1.1.1.1, 9.9.9.9", "between": True})
        for bad in ({"between": 1}, {"endpoint": "10.0.0.1:5"}, {"endpoint": "9.9.9.9:0"}, {"endpoint": "9.9.9.9:5\nx"}, {"endpoint": None}, {"dns": "x\nPostUp = y"}, {"dns": None}, {"internet": "no"}):
            self.assertEqual(self.post("/api/settings", dict(good, **bad))[0], 400, bad)
        self.assertEqual(self.post("/api/settings", good), (200, dict(good, dns="9.9.9.9, 1.1.1.1")))
        self.assertTrue(files.load(self.path)["clients_apart"])
        conf = self.post("/api/phone", {"name": "phone"})[1]["conf"]
        self.assertIn("Endpoint = 9.9.9.9:51888\nAllowedIPs = 10.88.88.0/24\n", conf)
        self.assertNotIn("DNS", conf)

    def test_gateway_export(self):
        self.login()
        for domain in (None, "", "x", "a b.com", "a.com\nX=1", "https://punch.example.com"):
            self.assertEqual(self.post("/api/link", {"mode": "gateway", "domain": domain})[0], 400, domain)
        data = self.post("/api/link", {"mode": "gateway", "domain": "https://GW2.example.com/"})[1]
        self.assertNotIn("linux", data)
        self.assertIn('DOMAIN: "gw2.example.com"\n', data["compose"])
        code = data["docker"].split("/")[6]
        for _ in range(2):  # Holds no secret: not used up.
            _, archive = self.raw("GET", "/punch/-/i/%s/lht-docker-gateway.tar.gz" % code)
        env = tarfile.open(fileobj=io.BytesIO(archive)).extractfile("lht/.env").read()
        self.assertEqual(env, b"WG_MODE=gateway\nDOMAIN=gw2.example.com\n")
        _, archive = self.raw("GET", data["windows_file"])
        with zipfile.ZipFile(io.BytesIO(archive)) as package:
            self.assertEqual(json.loads(package.read("LHT/punch.json")), {"mode": "gateway", "domain": "gw2.example.com"})
        self.assertEqual(self.post("/enroll", {"code": code, "public_key": NEW})[0], 404)
        self.assertEqual(self.raw("GET", "/punch/-/i/%s/LHT-Windows-client.zip" % code)[0].status, 404)

    def test_first_password_needs_the_code(self):
        self.assertEqual(self.post("/api/first"), (200, {"first": False, "username": "admin", "otp": False}))
        self.assertEqual(self.post("/api/create-password", {"username": "me@home", "code": "12345678", "password": "long enough"})[0], 403)
        config = files.load(self.path)
        code = new_setup_code(config)
        files.save(self.path, config)
        self.assertEqual(self.post("/api/first"), (200, {"first": True, "username": "admin", "otp": False}))
        self.assertEqual(self.post("/api/login", {"username": "admin", "password": "right"})[0], 403)
        self.assertEqual(self.post("/api/create-password", {"username": "me@home", "code": "x", "password": "long enough"})[0], 403)
        response, _ = self.raw("POST", "/api/create-password", {"username": "me@home", "code": code, "password": "long enough"})
        self.assertEqual(response.status, 200)
        self.cookie = response.headers["Set-Cookie"].split(";")[0]
        self.assertEqual(self.post("/api/status")[0], 200)
        self.assertEqual(self.post("/api/create-password", {"username": "me@home", "code": code, "password": "long enough 2"})[0], 403)

    def test_firewall_values(self):
        self.assertEqual(self.post("/api/firewall")[0], 401)
        self.login()
        self.wg.port = 51889
        self.assertEqual(self.post("/api/firewall"), (200, {"udp": 51889, "subnet": "10.88.88.0", "mask": "255.255.255.0"}))

    def test_settings_of_one_client(self):
        self.login()
        wanted = {"internet": False, "dns": "9.9.9.9"}
        self.assertEqual(self.post("/api/client", dict(wanted, name="nobody"))[0], 404)
        self.assertEqual(self.post("/api/client", {"name": "laptop", "internet": True, "dns": "x"})[0], 400)
        self.assertEqual(self.post("/api/client", dict(wanted, name="laptop")), (200, wanted))
        state = self.post("/api/status")[1]["clients"][0]
        self.assertEqual((state["internet"], state["dns"]), (False, "9.9.9.9"))
        self.assertIn("AllowedIPs = 10.88.88.0/24", self.post("/api/new-qr", {"name": "laptop"})[1]["conf"])
        self.wg.new_keys = lambda: ("PRIVATE", "D" * 42 + "A=")
        self.assertIn("AllowedIPs = 0.0.0.0/0, ::/0", self.post("/api/phone", {"name": "phone"})[1]["conf"])

    def test_windows_package_and_its_config(self):
        self.login()
        code = self.link()
        _, data = self.raw("GET", "/punch/-/i/%s/LHT-Windows-client.zip" % code)
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            self.assertEqual(json.loads(package.read("LHT/punch.json")), {"mode": "client", "url": URL, "code": code})
            self.assertIn("LHT/Install.cmd", package.namelist())
            for name in ("windows/app/service.py", "wgpunch/server.py", "docker.sh", "Dockerfile"):
                self.assertIn("LHT/program/" + name, package.namelist())
            self.assertFalse([n for n in package.namelist() if "__pycache__" in n or "/tests/" in n])
        token = self.post("/enroll", {"code": code, "public_key": NEW, "app": True})[1]["token"]
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request("POST", "/config", "{}", {"CF-Connecting-IP": "8.8.4.4", "Authorization": "Bearer " + token})
        self.assertEqual(json.loads(connection.getresponse().read()), {"name": "pc", "internet": True, "dns": "1.1.1.1, 9.9.9.9", "endpoint": "1.1.1.1:51888"})
        connection.close()
        self.assertEqual(self.post("/config")[0], 401)

    def test_phone_page_punches_only_the_named_silent_client(self):
        self.wg.after = None
        self.wg.allowed[NEW] = "10.88.88.3/32"
        self.wg.keys.append(NEW)
        config = files.load(self.path)
        config["clients"]["pc"] = {"public_key": NEW, "listen_port": 51822, "token_sha256": "x", "agent": True}
        files.save(self.path, config)
        now = {"rx": 0, "handshake": 0, "endpoint": "(none)"}
        plain = self.wg.run

        def run(*args, **options):
            if args[0] == "show" and args[2] != "allowed-ips":
                value = {"transfer": "%d\t6" % now["rx"], "latest-handshakes": str(now["handshake"]), "endpoints": now["endpoint"]}[args[2]]
                return "\n".join("%s\t%s" % (key, value) for key in self.wg.allowed)
            return plain(*args, **options)
        self.wg.run = run
        phones = PunchServer(self.path, puncher(self.wg)).phones
        for who in ("laptop", "LAPTOP", "2", "10.88.88.2"):
            self.assertEqual(phones.find(who)[0], "laptop")
        self.assertEqual(self.raw("GET", "/punch/laptop")[0].status, 200)
        self.assertEqual(self.post("/phone", {"name": "laptop"}, origin="https://evil.example")[0], 403)
        for name, status in (("nobody", 404), (None, 404), (["laptop"], 404), ("pc", 409), ("3", 409), ("9", 404), ("", 404), ("laptop", 401)):
            self.assertEqual(self.post("/phone", {"name": name})[0], status)
        code = files.load(self.path)["clients"]["laptop"]["punch_code"] if "punch_code" in files.load(self.path)["clients"]["laptop"] else None
        self.assertIsNone(code)  # Made when it is first needed.
        self.assertEqual(self.post("/phone", {"name": "laptop", "code": "aaaaaaaa"})[0], 401)
        code = files.load(self.path)["clients"]["laptop"]["punch_code"]
        self.assertRegex(code, "^[a-z0-9]{8}$")
        self.cookie = "__Host-punch-laptop=aaaaaaaa"
        self.assertEqual(self.post("/phone", {"name": "laptop"})[0], 401)
        self.assertEqual(self.post("/where", {"name": "laptop"})[1]["name"], "")
        self.cookie = None
        for _ in range(9):
            self.assertEqual(self.post("/phone", {"name": "laptop", "code": "bad"}, ip="1.0.0.3")[0], 401)
        self.assertEqual(self.post("/phone", {"name": "laptop", "code": ["x"]}, ip="1.0.0.3")[0], 401)
        self.assertEqual(self.post("/phone", {"name": "laptop", "code": code}, ip="1.0.0.3")[0], 429)
        self.assertEqual(self.wg.endpoints, [])
        self.wg.after = 1  # Ends this first worker at once.
        response, _ = self.raw("POST", "/phone", {"name": "laptop", "code": code.upper()}, ip="1.0.0.4")
        self.assertEqual(response.status, 200)
        self.assertRegex(response.headers["Set-Cookie"], "^__Host-punch-laptop=%s; Max-Age=34560000; Path=/; Secure; HttpOnly; SameSite=Strict$" % code)
        time.sleep(0.2)
        self.wg.after, self.wg.endpoints[:] = None, []
        self.cookie = "x=y; " + response.headers["Set-Cookie"].split(";")[0]
        self.assertEqual(self.post("/phone", {"name": "Laptop"}), (200, {"name": "laptop", "ip": "8.8.4.4", "alive": False, "connected": False, "vpn": "10.88.88.2", "via_gateway": False}))
        deadline = time.time() + 3
        while not self.wg.endpoints and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.wg.endpoints, [(KEY, "8.8.4.4:51821")])
        time.sleep(0.1)
        now.update(rx=500, handshake=int(time.time()), endpoint="8.8.4.4:51821")
        self.assertEqual(self.post("/phone", {"name": "laptop"})[1], {"name": "laptop", "ip": "8.8.4.4", "alive": True, "connected": True, "vpn": "10.88.88.2", "via_gateway": False})
        self.assertEqual(self.post("/phone", {"name": "laptop"}, ip="1.0.0.1")[1], {"name": "laptop", "ip": "1.0.0.1", "alive": True, "connected": False, "vpn": "10.88.88.2", "via_gateway": False})
        through = self.post("/phone", {"name": "laptop"}, ip="1.1.1.1")[1]  # Through the VPN: the IP is that of the gateway.
        self.assertEqual((through["connected"], through["via_gateway"], through["vpn"]), (True, True, "10.88.88.2"))
        self.app.phones.egress = "1.0.0.9"  # The gateway may go out with another IP than that of its endpoint.
        self.assertTrue(self.post("/phone", {"name": "laptop"}, ip="1.0.0.9")[1]["via_gateway"])
        def where(visitor, **body):
            data = self.post("/where", body, ip=visitor)[1]
            return data["vpn"], data["connected"], data["name"], data["ipv6"]
        self.assertEqual(where("8.8.4.4"), (False, True, "", False))
        self.assertEqual(where("8.8.4.4", name="laptop"), (False, True, "laptop", False))
        self.assertEqual(where("9.9.9.9", name="laptop"), (False, True, "laptop", False))  # Another IP for UDP.
        self.assertEqual(where("9.9.9.9"), (False, False, "", False))
        self.assertEqual(where("1.1.1.1"), (True, True, "", False))
        self.assertEqual(where("2606:4700::1111", ip="1.1.1.1", name="laptop"), (True, True, "laptop", True))
        now["handshake"] = 0
        self.assertEqual(where("8.8.4.4", name="laptop"), (False, False, "", False))
        now["handshake"] = int(time.time())
        self.assertEqual(len(self.wg.endpoints), 1)
        v6 = "2606:4700::1111"
        self.assertIn("IPv6", self.post("/phone", {"name": "laptop"}, ip=v6)[1]["error"])
        for claimed in ("10.0.0.1", "127.0.0.1", "224.0.0.5", "x"):
            self.assertEqual(self.post("/phone", {"name": "laptop", "ip": claimed}, ip=v6)[0], 400)
        self.assertEqual(self.post("/phone", {"name": "laptop", "ip": "9.9.9.9"}, ip=v6)[1]["ip"], "9.9.9.9")
        self.assertEqual(self.post("/phone", {"name": "laptop", "ip": "9.9.9.9"})[1]["ip"], "8.8.4.4")
        self.assertEqual([self.post("/phone", {"name": "laptop"}, ip="1.0.0.2")[0] for _ in range(41)][-2:], [200, 429])

    def test_leftover_bytes_are_never_a_second_request(self):
        inner = "GET /ip HTTP/1.1\r\nHost: x\r\nCF-Connecting-IP: 9.9.9.9\r\n\r\n"
        for first in ("GET /healthz HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n" % len(inner),
                      "GET /healthz HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n", "GET /healthz HTTP/1.1\r\nHost: x\r\n\r\n",
                      "POST /punch HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n"):
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
                sock.sendall((first + inner).encode())
                data = b""
                try:
                    while True:
                        part = sock.recv(65536)
                        if not part:
                            break
                        data += part
                except ConnectionError:
                    pass
            self.assertEqual(data.count(b"HTTP/1.1 "), 1, first)
            self.assertNotIn(b"9.9.9.9", data)

    def otp(self, ahead=0):
        return totp.code(files.load(self.path)["otp_secret"], self.clock // totp.STEP + ahead)

    def test_one_time_codes(self):
        self.clock = int(time.time())  # Stands still, or a new code would begin in the middle of the test.
        clock = mock.patch("wgpunch.totp.time", mock.Mock(time=lambda: self.clock))
        clock.start()
        self.addCleanup(clock.stop)
        self.assertEqual(totp.code(base64.b32encode(b"12345678901234567890").decode(), 59 // 30), "287082")  # RFC 6238
        self.assertEqual(self.post("/api/otp-new")[0], 401)
        self.login()
        other = self.cookie
        self.login()
        shown = self.post("/api/otp-new")[1]
        self.assertTrue(shown["qr"].startswith("<svg"))
        secret, step = shown["secret"].replace(" ", ""), self.clock // totp.STEP
        self.assertEqual(self.post("/api/otp-on", {"password": "right", "otp": "000"})[0], 403)
        self.assertEqual(self.post("/api/otp-on", {"password": "wrong", "otp": totp.code(secret, step)})[0], 403)
        self.assertNotIn("otp_secret", files.load(self.path))
        response, _ = self.raw("POST", "/api/otp-on", {"password": "right", "otp": totp.code(secret, step - 1)})
        self.assertEqual(response.status, 200)
        self.cookie = other
        self.assertEqual(self.post("/api/status")[0], 401)  # Older sessions had no second step.
        self.cookie = response.headers["Set-Cookie"].split(";")[0]
        self.assertTrue(self.post("/api/status")[1]["otp"])
        self.assertEqual(self.post("/api/otp-new")[0], 409)
        self.assertTrue(self.post("/api/first")[1]["otp"])
        sign_in = {"username": "admin", "password": "right"}
        for bad in ({}, {"otp": ""}, {"otp": "123"}, {"otp": 5}, {"otp": totp.code(secret, step - 1)}):  # The last one was used.
            self.assertEqual(self.post("/api/login", dict(sign_in, **bad), ip="1.0.0.%d" % len(str(bad)))[0], 403, bad)
        code = self.otp()
        self.assertEqual(self.post("/api/login", dict(sign_in, password="no", otp=code), ip="1.0.1.1")[0], 403)
        self.assertEqual(self.post("/api/login", dict(sign_in, otp=" %s %s " % (code[:3], code[3:])), ip="1.0.1.1")[0], 200)
        self.assertEqual(self.post("/api/login", dict(sign_in, otp=code), ip="1.0.1.2")[0], 403)  # Once only.
        self.assertEqual(self.post("/api/password", {"username": "admin", "old": "right", "new": "a longer one"}, ip="1.0.1.3")[0], 403)
        self.assertEqual(self.post("/api/otp-off", {"password": "right", "otp": "1"}, ip="1.0.1.3")[0], 403)
        self.assertEqual(self.post("/api/otp-off", {"password": "right", "otp": self.otp(1)}, ip="1.0.1.3")[0], 200)
        self.assertEqual(self.post("/api/login", sign_in, ip="1.0.1.4")[0], 200)
        self.assertNotIn("otp_secret", files.load(self.path))

    def test_codes_cannot_be_guessed_from_many_addresses(self):
        config = files.load(self.path)
        config["otp_secret"] = totp.new_secret()
        files.save(self.path, config)
        with mock.patch("wgpunch.web.GUESSES", 6):
            answers = [self.post("/api/login", {"username": "admin", "password": "right", "otp": "x"}, ip="1.0.%d.1" % n)[0] for n in range(8)]
        self.assertEqual(answers, [403] * 6 + [429] * 2)

    def shared(self, **login):
        return self.post("/punch/-/share", login)

    def test_blocked_and_expired_clients_are_not_in_wireguard(self):
        self.login()
        self.post("/api/phone", {"name": "phone"})
        before = self.text()
        for bad in ({"blocked": 1, "until": 0}, {"blocked": False, "until": "x"}, {"blocked": False, "until": 5}, {"blocked": False, "until": -1}, {"blocked": False, "until": True}):
            self.assertEqual(self.post("/api/access", dict(bad, name="phone"))[0], 400, bad)
        self.assertEqual(self.post("/api/access", {"name": "phone", "blocked": True, "until": 0})[0], 200)
        self.assertEqual((list(self.wg.allowed), self.text()), ([KEY], CONF))
        state = self.post("/api/status")[1]["clients"][1]
        self.assertEqual((state["blocked"], state["active"], state["address"]), (True, False, "10.88.88.3/32"))
        self.assertEqual(self.post("/phone", {"name": "3"})[0], 403)
        self.assertEqual(self.post("/api/new-qr", {"name": "phone"})[0], 409)
        self.wg.new_keys = lambda: ("OTHER", "D" * 42 + "A=")
        self.assertIn("10.88.88.4/24", self.post("/api/phone", {"name": "second"})[1]["conf"])  # The address stays reserved.
        self.post("/api/remove", {"name": "second"})
        self.assertEqual(self.post("/api/access", {"name": "phone", "blocked": False, "until": int(time.time()) + 3600})[0], 200)
        self.assertEqual((self.wg.allowed[NEW], self.text()), ("10.88.88.3/32", before))
        app = PunchServer(self.path, puncher(self.wg))
        app.peers.enforce()
        self.assertIn(NEW, self.wg.allowed)
        config = files.load(self.path)
        config["clients"]["phone"]["until"] = int(time.time()) - 1
        files.save(self.path, config)
        app.peers.enforce()
        self.assertEqual((list(self.wg.allowed), self.text()), ([KEY], CONF))

    def test_volume_is_added_up_and_limited(self):
        self.login()
        raw, plain = {KEY: 5, NEW: 0}, self.wg.run
        self.wg.run = lambda *a, **k: "\n".join("%s\t%d\t%d" % (key, raw[key], 1) for key in self.wg.allowed) if a[:1] + a[2:3] == ("show", "transfer") else plain(*a, **k)
        for bad in ({"quota": -1}, {"quota": 1.5}, {"quota": "1"}, {"until": 5}, {"until": None}):
            self.assertEqual(self.post("/api/phone", dict({"name": "phone"}, **bad))[0], 400, bad)
        until = int(time.time()) + 86400
        self.assertEqual(self.post("/api/phone", {"name": "phone", "until": until, "quota": 1000})[0], 200)

        def phone():
            return next(c for c in self.post("/api/status")[1]["clients"] if c["name"] == "phone")
        peers = self.app.peers
        raw[NEW] = 499
        peers.tick()
        self.assertEqual((phone()["used"], phone()["quota"], phone()["until"], phone()["active"]), (500, 1000, until, True))
        peers.tick()
        self.assertEqual(phone()["used"], 500)
        raw[NEW] = 99  # A new tunnel counts from 0 again.
        peers.tick()
        self.assertEqual(phone()["used"], 600)
        again = PunchServer(self.path, puncher(self.wg)).peers  # So does nothing twice after a restart of the program.
        again.tick()
        self.assertEqual(again.usage["phone"]["used"], 600)
        raw[NEW] = 499
        peers.tick()
        self.assertEqual((phone()["used"], phone()["spent"], phone()["active"]), (1000, True, False))
        self.assertNotIn(NEW, self.wg.allowed)
        self.assertNotIn(NEW, self.text())
        self.assertEqual(self.post("/phone", {"name": "phone"})[0], 403)
        raw[NEW] = 0
        self.post("/api/access", {"name": "phone", "blocked": False, "until": 0, "quota": 2000})
        self.assertEqual((phone()["used"], phone()["active"], NEW in self.wg.allowed), (1000, True, True))
        self.post("/api/access", {"name": "phone", "blocked": False, "until": 0, "quota": 500})
        self.assertFalse(phone()["active"])
        self.post("/api/access", {"name": "phone", "blocked": False, "until": 0, "quota": 500, "reset": True})
        self.assertTrue(phone()["active"])
        self.assertLess(phone()["used"], 10)

    def test_limits_of_an_install_link(self):
        self.login()
        until = int(time.time()) + 86400
        code = re.search(r"/i/([^/]+)/", self.post("/api/link", {"name": "pc", "until": until, "quota": 7})[1]["windows"]).group(1)
        self.assertEqual(self.post("/enroll", {"code": code, "public_key": NEW, "app": True})[0], 200)
        client = files.load(self.path)["clients"]["pc"]
        self.assertEqual((client["until"], client["quota"]), (until, 7))

    def test_blocked_agent_is_told_like_a_removed_one(self):
        self.login()
        self.post("/api/access", {"name": "laptop", "blocked": True, "until": 0})
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request("POST", "/punch", '{"port": 1}', {"CF-Connecting-IP": "8.8.4.4", "Authorization": "Bearer t"})
        response = connection.getresponse()
        self.assertEqual((response.status, self.wg.endpoints), (401, []))
        response.read()
        connection.close()

    def test_shared_account_sees_one_client_only(self):
        self.login()
        self.assertEqual(self.post("/api/share", {"name": "laptop", "user": "ban"})[0], 409)  # No key kept.
        self.post("/api/phone", {"name": "phone"})
        for user in ("admin", "a b", "", None):
            self.assertIn(self.post("/api/share", {"name": "phone", "user": user})[0], (400, 409))
        made = self.post("/api/share", {"name": "phone", "user": "Ban"})[1]
        self.assertEqual(made["url"], URL + "/punch/-/share")
        self.assertNotIn(made["password"], json.dumps(files.load(self.path)))
        self.assertEqual(self.post("/api/status")[1]["clients"][1]["share"], "Ban")
        self.cookie = None
        self.assertEqual(self.raw("GET", "/punch/-/share")[0].status, 200)
        self.assertEqual(self.post("/punch/-/share", {"user": "ban", "password": made["password"]}, origin="https://evil.example")[0], 403)
        response, data = self.raw("POST", "/punch/-/share", {"user": "ban", "password": made["password"]})
        self.assertEqual(response.status, 200)
        self.assertEqual(sorted(json.loads(data)), ["conf", "link", "name", "qr", "quota", "until", "used"])
        self.cookie = response.headers["Set-Cookie"].split(";")[0]
        self.assertTrue(self.cookie.startswith("__Host-punch-phone="))
        self.assertEqual(self.post("/phone", {"name": "phone"})[0], 200)
        for path in ("status", "qr", "access", "backup"):
            self.assertEqual(self.post("/api/" + path, {"name": "phone"})[0], 401)
        self.assertEqual(self.post("/api/login", {"username": "ban", "password": made["password"]}, ip="1.0.0.9")[0], 403)
        for _ in range(5):
            self.assertEqual(self.post("/punch/-/share", {"user": "nobody", "password": "x"}, ip="1.0.0.8")[0], 403)
        self.assertEqual(self.post("/punch/-/share", {"user": "ban", "password": made["password"]}, ip="1.0.0.8")[0], 429)
        self.cookie = None
        self.login()
        self.post("/api/access", {"name": "phone", "blocked": True, "until": 0})
        self.assertIn("hết hạn", self.shared(user="ban", password=made["password"])[1]["error"])
        self.post("/api/access", {"name": "phone", "blocked": False, "until": 0})
        self.post("/api/unshare", {"name": "phone"})
        self.assertEqual(self.shared(user="ban", password=made["password"])[0], 403)

    def test_backup_and_restore(self):
        def key(letter):
            return letter * 42 + "A="
        with open(self.conf, "w") as handle:
            handle.write(CONF.replace("HIDDEN", key("P")).replace("PrivateKey", "PostUp = echo hi\nPrivateKey") + "\n[Peer]\nPublicKey = %s\nAllowedIPs = 10.88.88.50/32\n" % key("X"))
        self.login()
        self.wg.new_keys = lambda: (key("Q"), NEW)
        shown = self.post("/api/phone", {"name": "phone"})[1]
        self.post("/api/share", {"name": "phone", "user": "ban"})
        self.post("/api/access", {"name": "laptop", "blocked": True, "until": 0})
        self.assertEqual(self.post("/api/settings", {"endpoint": "1.1.1.1:51888", "internet": True, "dns": "", "between": False})[0], 200)
        cookie, self.cookie = self.cookie, None
        self.assertEqual((self.post("/api/backup")[0], self.post("/api/restore", {"data": {}})[0]), (401, 401))
        self.cookie = cookie
        plain = files.load(self.path)
        files.save(self.path, dict(plain, otp_secret="A" * 32))  # With one-time codes one is asked for here too.
        self.cookie = "__Host-wgpunch=" + self.app.web.new_session()
        self.assertEqual((self.post("/api/backup")[0], self.post("/api/restore", {"data": {}, "otp": "000"})[0]), (403, 403))
        files.save(self.path, plain)
        self.cookie = cookie
        status, data = self.post("/api/backup")
        self.assertEqual((status, sorted(data["clients"]), data["server"]), (200, ["laptop", "phone"], {"private_key": key("P"), "address": "10.88.88.1/24", "port": 51888}))
        self.assertEqual(data["others"], [{"public_key": key("X"), "allowed": "10.88.88.50/32"}])
        for word in ("admin_password", "PostUp", "otp"):
            self.assertNotIn(word, json.dumps(data))
        # Another gateway: other key and range, its own account.
        restarted = threading.Event()
        self.app.restart = restarted.set
        config = files.load(self.path)
        files.save(self.path, dict(config, clients={}, clients_apart=False, endpoint="9.9.9.9:1234", public_key=SERVER_KEY))
        with open(self.conf, "w") as handle:
            handle.write("[Interface]\nAddress = 10.1.1.1/24\nListenPort = 1234\nPrivateKey = %s\n" % key("Z"))
        kept = self.text()
        data["wol"], data["wol_targets"] = [{"name": "PC", "mac": "00:11:32:AA:BB:CC"}], ["9.9.9.9:9"]

        def broken(change):
            copy = json.loads(json.dumps(data))
            change(copy)
            return copy
        for change in (lambda d: d.update(format="x"), lambda d: d.update(apart=1), lambda d: d.update(wol=[{"name": "x", "mac": "x"}]), lambda d: d.update(wol_targets=["x"]), lambda d: d.update(wol_targets=5), lambda d: d["server"].update(address="10.1.1.1/24\nPostUp = x"), lambda d: d["server"].update(private_key="x"),
                       lambda d: d["server"].update(port=0), lambda d: d["clients"].update({"a\nPostUp = x": d["clients"]["phone"]}),
                       lambda d: d["clients"]["phone"].update(allowed="10.88.88.3/32\nPostUp = x"), lambda d: d["clients"]["phone"].update(public_key=NEW + "\n"),
                       lambda d: d["clients"]["phone"].update(public_key=KEY), lambda d: d["clients"]["phone"].update(dns="x\ny", internet=True),
                       lambda d: d["clients"]["phone"].update(until="1"), lambda d: d["others"].append("x"), lambda d: d["others"][0].update(allowed=""),
                       lambda d: d["clients"]["phone"]["share"].update(user="a\nb"), lambda d: d.update(clients=[]), lambda d: d.update(server=None), lambda d: d["server"].update(address=None)):
            self.assertEqual(self.post("/api/restore", {"data": broken(change)})[0], 400)
        self.assertEqual(self.post("/api/restore", {"data": None})[0], 400)
        self.assertEqual(self.text(), kept)
        self.assertEqual(self.post("/api/restore", {"data": data})[1], {"clients": 2})
        self.assertTrue(restarted.wait(5))
        config = files.load(self.path)
        self.assertEqual((config["endpoint"], config["url"], config["restored"]), ("9.9.9.9:51888", URL, True))
        self.assertIn("admin_password", config)
        self.assertTrue(config["clients_apart"])
        self.assertEqual(config["wol"], [{"name": "PC", "mac": "00:11:32:AA:BB:CC", "auto": True, "targets": ["9.9.9.9:9"]}])
        self.assertEqual(config["public_key"], base64.b64encode(hashlib.sha256((key("P") + "\n").encode()).digest()).decode())
        text = self.text()
        self.assertNotIn("PostUp", text)
        self.assertNotIn(KEY, text)  # Still blocked.
        for part in ("PrivateKey = " + key("P"), "Address = 10.88.88.1/24", "ListenPort = 51888", NEW, key("X")):
            self.assertIn(part, text)
        self.assertEqual(config["clients"]["phone"]["private_key"], key("Q"))
        self.assertEqual(config["clients"]["phone"]["punch_code"], shown["link"].split("#")[1])
        self.assertEqual(files.load(self.path + ".before-restore")["conf"], kept)

    def test_big_bodies_only_for_a_signed_in_restore(self):
        big = {"password": "x", "data": "x" * 5000}
        self.assertEqual(self.post("/api/restore", big)[0], 413)
        self.login()
        self.assertEqual(self.post("/api/restore", big)[0], 400)
        self.assertEqual(self.post("/api/login", dict(big, username="a"))[0], 413)

    def test_config_of_an_installed_machine(self):
        self.login()
        self.post("/enroll", {"code": self.link(), "public_key": NEW, "app": True})
        status, data = self.post("/api/agent-conf", {"name": "pc"})
        self.assertEqual((status, data["name"]), (200, "pc"))
        for part in ("PrivateKey = (chỉ có trên máy đó)", "Address = 10.88.88.3/24", "PublicKey = " + SERVER_KEY, "Endpoint = 1.1.1.1:51888"):
            self.assertIn(part, data["conf"])
        self.assertEqual((self.post("/api/agent-conf", {"name": "laptop"})[0], self.post("/api/agent-conf", {"name": "x"})[0], self.post("/api/qr", {"name": "pc"})[0]), (409, 404, 409))

    def test_punch_code_changes(self):
        self.login()
        state = self.post("/api/status")[1]["clients"][0]
        self.assertEqual(state["punch"], URL + "/punch/2")
        self.assertEqual(self.post("/phone", {"name": "laptop"})[0], 200)  # The signed-in admin needs no code.
        new = self.post("/api/new-code", {"name": "laptop"})[1]["code"]
        self.assertRegex(new, "^[a-z0-9]{8}$")
        self.assertEqual(self.post("/api/new-code", {"name": "nobody"})[0], 404)
        link = self.post("/api/new-qr", {"name": "laptop"})[1]["link"]
        self.assertRegex(link, "^%s/punch/2#[a-z0-9]{8}$" % re.escape(URL))
        self.assertFalse(link.endswith(new))
        self.cookie = "__Host-punch-laptop=" + new
        self.assertEqual(self.post("/phone", {"name": "laptop"})[0], 401)

    def test_the_code_is_told_only_when_the_link_is_asked_for(self):
        self.assertEqual(self.post("/api/punch-link", {"name": "laptop"})[0], 401)
        self.login()
        self.post("/enroll", {"code": self.link(), "public_key": NEW})
        status, data = self.post("/api/punch-link", {"name": "laptop"})
        code = files.load(self.path)["clients"]["laptop"]["punch_code"]
        self.assertEqual((status, data), (200, {"link": "%s/punch/2#%s" % (URL, code)}))
        for client in self.post("/api/status")[1]["clients"]:
            self.assertNotIn("code", client)
        self.assertNotIn(code.encode(), self.raw("POST", "/api/status", {})[1])
        self.assertEqual([self.post("/api/punch-link", {"name": n})[0] for n in ("pc", "nobody", None, ["laptop"])], [409, 404, 404, 404])
        new = self.post("/api/new-code", {"name": "laptop"})[1]["code"]
        self.assertTrue(self.post("/api/punch-link", {"name": "laptop"})[1]["link"].endswith("#" + new))

    def test_reminder_of_the_one_time_code(self):
        self.assertEqual(self.post("/api/otp-reminder", {"off": True})[0], 401)
        self.login()
        self.assertIs(self.post("/api/status")[1]["otp_quiet"], False)
        self.assertEqual(self.post("/api/otp-reminder", {"off": "x"})[0], 400)
        for off in (True, False):
            self.assertEqual(self.post("/api/otp-reminder", {"off": off}), (200, {"off": off}))
            self.assertIs(self.post("/api/status")[1]["otp_quiet"], off)

    def test_version(self):
        self.login()
        with open(os.path.join(web.ROOT, "VERSION")) as handle:
            self.assertEqual(self.post("/api/status")[1]["version"], handle.read().strip())
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(web.version(folder), "")
            for data, found in ((b"2.0.1\r\n", "2.0.1"), (b"", ""), (b"\xff\xfe", ""), (b"<b>1</b>", "")):
                with open(os.path.join(folder, "VERSION"), "wb") as handle:
                    handle.write(data)
                self.assertEqual(web.version(folder), found)
        with zipfile.ZipFile(io.BytesIO(web.windows_package({}))) as package:  # Beside the folder of the program, where it is looked for.
            self.assertIn("LHT/program/VERSION", package.namelist())
            self.assertIn("LHT/program/wgpunch/web.py", package.namelist())

    def test_page_and_headers(self):
        response, page = self.raw("GET", "/")
        self.assertEqual(response.status, 200)
        self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        for path in ("/guide", "/my-ip", "/punch/-/guide", "/punch/-/guide.js", "/punch/-/ip.js", "/punch/-/phone.js", "/punch/-/style.css", "/punch"):
            self.assertEqual(self.raw("GET", path)[0].status, 200)
        self.assertNotIn(b"laptop<", page)

    def test_only_public_things_below_punch(self):
        self.login()
        for path in ("app.js", "", "api/status", "../", "../app.js", "healthz", "my-ip/", "i/x/docker.sh"):
            self.assertEqual(self.raw("GET", "/punch/-/" + path)[0].status, 404, path)
        for path in ("status", "link", "login", "remove"):
            self.assertEqual(self.post("/punch/-/api/" + path, {"name": "laptop"})[0], 404)
        self.assertEqual(self.text(), CONF)
        for page in ("/punch/laptop", "/ip", "/punch/-/guide", "/punch/-/share"):  # Below Access they may load nothing else.
            html = self.raw("GET", page, accept="text/html")[1].decode()
            loaded = re.findall(r'(?:src|stylesheet" href)="([^"]+)"', html)
            self.assertTrue(loaded and all(u.startswith("/punch/-/") for u in loaded), loaded)
            for url in loaded:
                self.assertEqual(self.raw("GET", url)[0].status, 200)

    def test_ipv6_visitors_get_pages_and_can_sign_in(self):
        v6 = "2606:4700::1111"
        for path in ("/", "/punch/laptop?x=1", "/punch/-/phone.js"):
            self.assertEqual(self.raw("GET", path, ip=v6)[0].status, 200)
        for end in range(5):
            self.assertEqual(self.post("/api/login", {"username": "admin", "password": "no"}, ip="2606:4700:0:%d::1" % end)[0], 403)
        self.assertEqual(self.post("/api/login", {"username": "admin", "password": "right"}, ip=v6)[0], 429)  # The same /48.
        self.assertEqual(self.post("/api/login", {"username": "admin", "password": "right"}, ip="2606:4701::1")[0], 200)

    def test_without_peer_keeps_the_rest(self):
        extra = CONF + "\n# other\n[Peer]\nPublicKey = %s\nAllowedIPs = 10.88.88.9/32\n" % NEW
        self.assertEqual(without_peer(extra, KEY), extra.replace(CONF[CONF.index("# laptop"):] + "\n", ""))
        self.assertEqual(without_peer(extra, NEW), CONF)


if __name__ == "__main__":
    unittest.main()
