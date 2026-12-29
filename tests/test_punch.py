import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from wgpunch import files
from wgpunch.client import Agent
from wgpunch.http import Api, ApiError
from wgpunch.punch import ATTEMPTS, Puncher
from wgpunch.server import HttpServer, PunchServer, make_handler, token_hash

KEY, SERVER_KEY = "A" * 43 + "=", "B" * 43 + "="
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class FakeWg:
    """Answers after `answer_after` sends; None means never."""
    interface = "wg0"

    def __init__(self, keys, answer_after=1, handshake=0, new_handshake=True):
        self.keys, self.after, self.new = keys, answer_after, new_handshake
        self.handshake, self.received, self.sent, self.endpoints, self.port = handshake, 0, 0, [], 40000

    def peer(self, key):
        return (self.handshake, self.received) if key in self.keys else None

    def set_endpoint(self, key, endpoint):
        self.endpoints.append((key, endpoint))

    def send_now(self, key, keepalive):
        self.sent += 1
        if self.after is not None and self.sent >= self.after:
            self.received += 32
            if self.new:
                self.handshake = int(time.time())

    def listen_port(self):
        return self.port

    def set_listen_port(self, port):
        self.port = port

    def fwmark(self):
        return 0


def puncher(wg):
    return Puncher(wg, pause=lambda seconds: None)


class PuncherTest(unittest.TestCase):
    def test_sets_endpoint_once_and_stops_on_handshake(self):
        wg = FakeWg([KEY], answer_after=3)
        self.assertTrue(puncher(wg).punch("x", KEY, lambda: "8.8.4.4:51821"))
        self.assertEqual((wg.endpoints, wg.sent), ([(KEY, "8.8.4.4:51821")], 3))

    def test_live_session_needs_no_new_handshake(self):
        wg = FakeWg([KEY], handshake=int(time.time()) - 60, new_handshake=False)
        self.assertTrue(puncher(wg).punch("x", KEY, lambda: "8.8.4.4:1"))

    def test_gives_up(self):
        wg = FakeWg([KEY], answer_after=None)
        self.assertFalse(puncher(wg).punch("x", KEY, lambda: "8.8.4.4:1"))
        self.assertEqual(wg.sent, ATTEMPTS)

    def test_unknown_peer_is_not_created(self):
        wg = FakeWg([])
        self.assertFalse(puncher(wg).punch("x", KEY, lambda: "8.8.4.4:1"))
        self.assertEqual((wg.endpoints, wg.sent), ([], 0))


class ServerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "server.json")
        self.config = {"url": "https://punch.example.com", "endpoint": "1.1.1.1:51820", "interface": "wg0",
                       "public_key": SERVER_KEY, "trusted_proxies": ["127.0.0.1"],
                       "clients": {"laptop": {"public_key": KEY, "listen_port": 51821, "token_sha256": token_hash("secret")}}}
        files.save(self.path, self.config)
        self.wg = FakeWg([KEY])
        server = HttpServer(("127.0.0.1", 0), make_handler(PunchServer(self.path, puncher(self.wg))))
        self.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def call(self, ip="8.8.4.4", token="secret", body=None, method="POST", path="/punch"):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Authorization": "Bearer " + token}
        if ip:
            headers["CF-Connecting-IP"] = ip
        connection.request(method, path, json.dumps({"port": 51821} if body is None else body), headers)
        response = connection.getresponse()
        data = json.loads(response.read())
        connection.close()
        return response.status, data

    def wait_for_endpoint(self):
        deadline = time.time() + 3
        while not self.wg.endpoints and time.time() < deadline:
            time.sleep(0.01)
        return self.wg.endpoints

    def test_punches_to_header_ip_and_client_port(self):
        self.assertEqual(self.call(), (200, {"your_endpoint": "8.8.4.4:51821", "server_endpoint": "1.1.1.1:51820"}))
        self.assertEqual(self.wait_for_endpoint(), [(KEY, "8.8.4.4:51821")])

    def test_refusals_never_touch_wireguard(self):
        for status, arguments in ((401, {"token": "wrong"}), (401, {"token": ""}), (400, {"ip": None}),
                                  (400, {"ip": "2606:4700::1111"}), (400, {"ip": "240.1.2.3"}), (400, {"ip": "10.0.0.5"}),
                                  (400, {"ip": "x; reboot"}), (400, {"body": {"port": 0}}), (400, {"body": {"port": "51821"}}),
                                  (400, {"body": {"port": True}}), (400, {"body": []}), (413, {"body": {"a": "x" * 2000}}),
                                  (404, {"path": "/other"})):
            with self.subTest(arguments):
                self.assertEqual(self.call(**arguments)[0], status)
        self.assertEqual(self.wg.endpoints, [])

    def test_untrusted_proxy(self):
        self.config["trusted_proxies"] = ["172.17.0.2"]
        files.save(self.path, self.config)
        self.assertEqual(self.call()[0], 403)

    def test_removed_client_is_refused_without_restart(self):
        self.assertEqual(self.call()[0], 200)
        self.config["clients"] = {}
        before = os.stat(self.path)
        files.save(self.path, self.config)
        os.utime(self.path, ns=(before.st_atime_ns, before.st_mtime_ns))  # Within one tick of the clock.
        self.assertEqual(self.call()[0], 401)

    def test_ip(self):
        self.assertEqual(self.call(method="GET", path="/ip"), (200, {"ip": "8.8.4.4", "vpn": False}))

    def test_real_http_client_reports_errors(self):
        with self.assertRaisesRegex(ApiError, "HTTP 400: CF-Connecting-IP missing"):
            Api("http://127.0.0.1:%d" % self.port, "secret").request("POST", "/punch", {"port": 1})
        self.assertEqual(Api("http://127.0.0.1:%d" % self.port, None).request("GET", "/healthz"), {"ok": True})
        with self.assertRaises(ValueError):
            Api("http://punch.example.com", "secret")


class ClientTest(unittest.TestCase):
    config = {"url": "https://punch.example.com", "name": "laptop", "token": "t", "interface": "wg0",
              "listen_port": 51821, "server_public_key": SERVER_KEY}

    def agent(self, request, **options):
        wg = FakeWg([SERVER_KEY], **options)
        api = type("FakeApi", (), {"request": staticmethod(request)})
        return Agent(self.config, wg, api, puncher(wg)), wg

    def test_connect_fixes_port_before_asking(self):
        def request(method, path, body):
            self.assertEqual((wg.port, body), (51821, {"port": 51821}))
            return {"your_endpoint": "8.8.4.4:51821", "server_endpoint": "1.1.1.1:51820"}
        agent, wg = self.agent(request)
        self.assertTrue(agent.down())
        self.assertTrue(agent.connect())
        self.assertFalse(agent.down())
        self.assertEqual(wg.endpoints, [(SERVER_KEY, "1.1.1.1:51820")])

    def test_tunnel_down_keeps_current_endpoint(self):
        def request(*_):
            raise ApiError("down")
        agent, wg = self.agent(request)
        self.assertTrue(agent.connect())
        self.assertEqual(wg.endpoints, [])

    def test_refused_client_does_not_punch(self):
        def request(*_):
            raise ApiError("unknown", 401)
        agent, wg = self.agent(request)
        self.assertFalse(agent.connect())
        self.assertEqual((wg.sent, agent.refusals), (0, 1))


class CommandTest(unittest.TestCase):
    def test_password_and_list(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "server.json")
            files.save(path, {"url": "https://a.example.com", "admin_password": "x", "clients": {"tuan": {"listen_port": 51821, "public_key": KEY}}})

            def run(*args):
                return subprocess.run([sys.executable, "-m", "wgpunch"] + list(args), cwd=ROOT, capture_output=True,
                                      encoding="utf-8", env=dict(os.environ, STATE_DIR=folder, PYTHONIOENCODING="utf-8"))
            self.assertEqual(run("password").returncode, 1)
            self.assertRegex(run("password", "--reset").stdout, r"https://a\.example\.com/#ma=\d{8}")
            self.assertNotIn("admin_password", files.load(path))
            self.assertIn("tuan", run("list").stdout)


if __name__ == "__main__":
    unittest.main()
