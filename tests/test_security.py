"""An attacker from the Internet, a guest, a client with a token, and an administrator who sends nonsense."""
import json
import logging
import random
import re
import socket
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

from tests.test_web import NEW, URL, WebTest
from wgpunch import files, rate

SOURCE = "".join(Path(__file__).parent.parent.joinpath("wgpunch", name).read_text(encoding="utf-8") for name in ("web.py", "server.py"))
API = sorted(set(re.findall(r'"(/api/[a-z-]+)"', SOURCE)))
OPEN = {"/api/login", "/api/first", "/api/create-password"}
VALUES = [None, True, 0, -1, 2 ** 70, 1.5, "", " ", "x", "laptop", "../../etc/passwd", "a\nPostUp = id", "$(id)", "`id`", "<script>", "\u0000", "\ud800", "é", "x" * 700,
          [], ["x"], {}, {"a": 1}, "10.88.88.2", "0.0.0.0/0", "8.8.8.8:1", "__proto__"]
FIELDS = ["name", "username", "password", "otp", "code", "old", "new", "mode", "domain", "until", "quota", "internet", "dns", "endpoint", "between", "blocked", "reset", "user", "data",
          "existing", "public_key", "app", "port", "lan", "live", "ip", "mac", "wol", "targets", "auto", "off", "ips"]


class SecurityTest(WebTest):
    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(rate.MOST, {"all": 10 ** 6, "login": 10 ** 6, "install": 10 ** 6})
        patch.start()
        self.addCleanup(patch.stop)
        self.app.restart = lambda: None

    def test_the_admin_api_is_closed(self):
        self.assertGreater(len(API), 20)
        self.login()
        admin = self.cookie
        self.post("/api/phone", {"name": "phone"})
        made = self.post("/api/share", {"name": "phone", "user": "guest"})[1]
        self.cookie = None
        response, _ = self.raw("POST", "/punch/-/share", {"user": "guest", "password": made["password"]})
        guest = response.headers["Set-Cookie"].split(";")[0]
        before = files.load(self.path)
        for path in API:
            if path in OPEN:
                continue
            for cookie in (None, guest, "__Host-wgpunch=", "__Host-wgpunch=" + "A" * 43, "x__Host-wgpunch=" + admin.split("=", 1)[1]):
                self.cookie = cookie
                self.assertEqual(self.post(path, {"name": "laptop"})[0], 401, (path, cookie))
            self.cookie = admin
            for origin in ("https://evil.example", "null", "", URL + ".evil.example", URL.replace("https", "http")):
                self.assertEqual(self.post(path, {"name": "laptop"}, origin=origin)[0], 403, (path, origin))
            self.assertIn(self.raw("GET", path)[0].status, (404,))
            self.assertEqual(self.post("/punch/-" + path, {"name": "laptop"})[0], 404)
        self.assertEqual(files.load(self.path), before)

    def test_what_a_stranger_is_told(self):
        self.login()
        self.post("/api/phone", {"name": "secretname"})
        self.cookie = None
        for path in ("/", "/punch", "/punch/3", "/punch/secretname", "/ip", "/punch/-/guide", "/punch/-/share", "/punch/-/guide.js", "/app.js", "/x", "/state/server.json", "/server.json", "/punch/-/../../server.json",
                     "/%2e%2e/server.json", "/punch/-/i/" + "A" * 32 + "/docker.sh", "/punch/-/i/" + "A" * 32 + "/../../server.json"):
            response, body = self.raw("GET", path)
            self.assertNotIn(response.status, (500,), path)
            for word in (b"secretname", b"PRIVATE", b"admin_password", b"10.88.88"):
                self.assertNotIn(word, body.replace(b"10.88.88.3</p>", b"").replace("ví dụ 10.88.88.3".encode(), b""), path)
        for path, data in (("/punch/-/phone", {"name": "secretname"}), ("/punch/-/where", {"name": "secretname"}), ("/punch/-/enroll", {"code": "A" * 32, "public_key": NEW}), ("/punch/-/config", {}),
                           ("/punch/-/peers", {}), ("/punch", {"port": 5})):
            status, answer = self.post(path, data)
            self.assertLess(status, 500)
            self.assertFalse({"conf", "qr", "token", "peers", "endpoint", "key"} & set(answer), (path, answer))

    def test_nonsense_never_breaks_it(self):
        rng, logger = random.Random(7), logging.getLogger("server")
        self.login()
        admin = self.cookie
        for path in API + ["/punch/-/" + p for p in ("phone", "where", "enroll", "config", "peers", "share")] + ["/punch"]:
            if path == "/api/logout":
                continue
            for number in range(45):
                body = {field: rng.choice(VALUES) for field in rng.sample(FIELDS, rng.randint(1, 8))}
                if len(json.dumps(body)) > 1000:
                    continue
                with self.app.web.lock:
                    self.app.web.failures.clear()
                    self.app.web.guesses = {"setup_code": [], "otp": []}
                self.cookie = admin if path.startswith("/api/") else None
                with mock.patch.object(logger, "exception") as broken:
                    status, answer = self.post(path, body, ip="9.%d.%d.8" % (number, len(path)))
                self.assertFalse(broken.called, (path, body, broken.call_args))
                self.assertIn(status, (200, 400, 401, 403, 404, 409, 429), (path, body, answer))
        text = self.text()
        for word in ("PostUp", "$(id)", "`id`", "/etc/passwd"):
            self.assertNotIn(word, text)
        self.cookie = admin
        self.assertEqual(self.post("/api/status")[0], 200)

    def test_a_client_only_knows_and_changes_itself(self):
        self.login()
        code = self.link()
        token = self.post("/enroll", {"code": code, "public_key": NEW})[1]["token"]
        self.cookie = None
        for path in API:
            if path not in OPEN:
                self.assertEqual(self.bearer(path, token, {"name": "laptop"})[0], 401, path)
        status, answer = self.bearer("/punch/-/peers", token, {"lan": "192.168.1.5", "live": []})
        self.assertEqual((status, answer), (200, {"peers": []}))  # laptop has no program: not told.
        self.assertEqual(self.bearer("/punch/-/config", token, {"name": "laptop"})[1]["name"], "pc")
        for bad in ("", "x", token[:-1], token + "x", token.upper(), "é"):
            self.assertEqual(self.bearer("/punch/-/config", bad, {})[0], 401)

    def bearer(self, path, token, body):
        import http.client
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request("POST", path, json.dumps(body), {"CF-Connecting-IP": "8.8.4.4", "Origin": URL, "Authorization": ("Bearer " + token).encode("utf-8")})
        response = connection.getresponse()
        data = json.loads(response.read())
        connection.close()
        return response.status, data

    def test_strange_requests(self):
        for text in ("GET / HTTP/1.1\r\n\r\n", "BREW / HTTP/1.1\r\n\r\n", "GET\r\n\r\n", "\x00" * 50 + "\r\n\r\n", "GET /" + "a" * 70000 + " HTTP/1.1\r\n\r\n",
                     "POST /punch HTTP/1.1\r\nContent-Length: -5\r\n\r\n", "POST /punch HTTP/1.1\r\nContent-Length: 99999999999999999999\r\n\r\nx",
                     "POST /punch HTTP/1.1\r\nContent-Length: 5\r\nContent-Length: 50\r\n\r\nhello", "GET / HTTP/1.1\r\n" + "A: b\r\n" * 200 + "\r\n",
                     "GET / HTTP/1.1\r\nCF-Connecting-IP: 1.1.1.1, 2.2.2.2\r\n\r\n", "GET / HTTP/1.1\r\nCF-Connecting-IP: ' OR 1=1\r\n\r\n"):
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
                try:
                    sock.sendall(text.encode("latin-1"))
                    sock.shutdown(socket.SHUT_WR)
                    answer = sock.recv(65536)
                except ConnectionError:
                    continue
            self.assertNotIn(b" 200 ", answer.split(b"\r\n")[0], text[:60])
            self.assertNotIn(b"Traceback", answer)
        self.assertEqual(self.raw("GET", "/healthz")[0].status, 200)

    def test_rate_limits(self):
        with mock.patch.dict(rate.MOST, {"all": 30, "login": 8, "install": 5}):
            self.app.rate.calls = {}
            for path, body, most in (("/punch/-/enroll", {"code": "A" * 32, "public_key": NEW}, 5), ("/punch/-/share", {"user": "a", "password": "b"}, 8), ("/punch/-/config", {}, 30)):
                ip = "7.7.7.%d" % most
                seen = [self.post(path, body, ip=ip)[0] for _ in range(most + 3)]
                self.assertNotIn(500, seen)
                self.assertEqual(seen[most:], [429] * 3, path)
                self.assertNotEqual(self.post(path, body, ip="7.7.8.%d" % most)[0], 429)  # Others are not affected.
            seen = [self.raw("GET", "/punch/-/i/%s/docker.sh" % ("A" * 32), ip="7.7.9.9")[0].status for _ in range(7)]
            self.assertEqual(seen, [404] * 5 + [429] * 2)
            seen = [self.raw("GET", "/", ip="2a01:db8:1:%x::1" % n)[0].status for n in range(32)]  # One customer with many networks.
            self.assertEqual(seen, [200] * 30 + [429] * 2)
            self.assertEqual(self.raw("GET", "/healthz", ip="")[0].status, 200)
            self.app.rate.started -= rate.WINDOW + 1
            self.assertEqual(self.post("/punch/-/config", {}, ip="7.7.7.30")[0], 401)

    def test_parallel_guesses_do_not_slip_through(self):
        answers = []

        def guess():
            answers.append(self.post("/api/login", {"username": "admin", "password": "wrong"}, ip="6.6.6.6")[0])
        threads = [threading.Thread(target=guess) for _ in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(answers), [403] * 5 + [429] * 15)

    def test_connections_that_say_nothing(self):
        idle = [socket.create_connection(("127.0.0.1", self.port), timeout=5) for _ in range(60)]
        try:
            started = time.monotonic()
            self.assertEqual(self.raw("GET", "/healthz")[0].status, 200)
            self.assertLess(time.monotonic() - started, 3)
        finally:
            for sock in idle:
                sock.close()


# The tests of the base class run in their own file.
for name in [n for n in dir(WebTest) if n.startswith("test_") and n not in vars(SecurityTest)]:
    setattr(SecurityTest, name, None)
del WebTest

if __name__ == "__main__":
    unittest.main()
