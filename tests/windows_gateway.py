"""A gateway with a real WireGuard tunnel on this Windows computer, for tests/windows.ps1. Needs an administrator.

Client and gateway are on one computer, so the address of the visitor is that of the computer itself."""
import json
from pathlib import Path
import ssl
import sys
import threading

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO / "windows" / "app"), str(REPO)]

import ipaddress

import keep
import service
import win
from wgpunch import files, gateway, server
from wgpunch.http import local_ip
from wgpunch.web import password_hash
from wgpunch.wg import WireGuard

folder, cert, key, host = Path(sys.argv[1]), sys.argv[2], sys.argv[3], local_ip()
folder.mkdir(parents=True)
wg, path = WireGuard("gwtest"), folder / "gwtest.conf"
config, conf, _ = gateway.create("punch.example.com", "%s:51999" % host, wg)
config.update(phone_internet=False, phone_dns="", admin_password=password_hash("right"))
config.pop("setup_code", None)
keep.write_tunnel(path, conf)
files.save(folder / "server.json", config)
problem = win.quick("up", path)
if problem:
    raise SystemExit(problem)
win.allow("gwtest", 51999, "10.88.88.0/24")

server.public_ipv4 = lambda ip, claimed=None: host
app = server.PunchServer(str(folder / "server.json"), store=service.Store(path))
app.phones.own = lambda ip: False
handler = server.make_handler(app)
handler.visitor = lambda self: ipaddress.ip_address("8.8.4.4")


class Test(handler):
    """Two more paths for the script."""

    def do_GET(self):
        if self.path == "/test/new":
            app.web.phone("pc")
            return self.reply(200, {"client": app.web.new_link("pc", "client", "", existing=True), "gateway": app.web.new_link("", "gateway", "gw2.example.com")})
        if self.path == "/test/remove":
            app.peers.remove("pc")
            return self.reply(200, {})
        if self.path == "/test/status":
            return self.reply(200, {"clients": app.web.api("/api/status", {})["clients"]})
        super().do_GET()


threading.Thread(target=app.phones.watch, daemon=True).start()
print("ready", json.dumps({"host": host}), flush=True)
web = server.HttpServer((host, 443), Test)  # The program does not send through loopback, so this is a real address with HTTPS.
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(cert, key)
web.socket = context.wrap_socket(web.socket, server_side=True)
web.serve_forever()
