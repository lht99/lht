"""Admin page and one-time install links, served through the same tunnel as the punch call."""
import hashlib
import hmac
import io
import ipaddress
import json
import os
import re
import secrets
import tarfile
import threading
import time
import zipfile

from . import files, qr
from .peers import wireguard_conf
from .server_common import Refused, token_hash

HERE = os.path.dirname(os.path.abspath(__file__))
SESSION_SECONDS, LINK_SECONDS = 12 * 3600, 30 * 60
TRIES, TRY_SECONDS = 5, 15 * 60
PAGES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"), "/style.css": ("style.css", "text/css"),
         "/guide": ("guide.html", "text/html"), "/ip": ("ip.html", "text/html"), "/my-ip": ("ip.html", "text/html"), "/ip.js": ("ip.js", "text/javascript"),
         "/punch": ("phone.html", "text/html"), "/phone.js": ("phone.js", "text/javascript")}
ROOT = os.path.dirname(HERE)
PARTS = ("wgpunch", "deploy", "windows", "Dockerfile", ".dockerignore", "compose.yml", "healthcheck.py", "docker.sh", "README.md", "HUONG-DAN-DOCKER.md", "VERSION", "LICENSE", "release.sh", ".gitignore", ".gitattributes")
SCRIPTS = {"windows.ps1", "docker.sh", "linux.sh"}


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1).hex()
    return "%s$%s" % (salt, digest)


def new_setup_code(config):
    """No password yet: whoever has this code chooses it on the page. The page is open to the Internet."""
    code = "%08d" % secrets.randbelow(10 ** 8)
    config.pop("admin_password", None)
    config["setup_code"] = password_hash(code)
    return code


def asset(name):
    with open(os.path.join(HERE, "web", name), encoding="utf-8") as handle:
        return handle.read()


def tree():
    """(name, path) of the whole program without data: every export carries the same files."""
    for part in PARTS:
        top = os.path.join(ROOT, part)
        if os.path.isfile(top):
            yield part, top
        for folder, folders, names in os.walk(top):
            folders[:] = sorted(f for f in folders if f not in ("__pycache__", "tests"))
            for name in sorted(names):
                path = os.path.join(folder, name)
                yield os.path.relpath(path, ROOT).replace(os.sep, "/"), path


def tar_package(settings):
    """For Docker and for the Linux client service, with the settings in .env."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, path in tree():
            archive.add(path, "lht/" + name, filter=plain)
        data = "".join("%s=%s\n" % item for item in settings.items()).encode("utf-8")
        info = tarfile.TarInfo("lht/.env")
        info.size, info.mode = len(data), 0o600
        archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def plain(info):
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    info.mode = 0o644
    return info


def windows_package(settings):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, path in tree():
            archive.write(path, "LHT/program/" + name)
            if re.fullmatch(r"windows/[^/]+\.(cmd|ps1)", name):
                archive.write(path, "LHT/" + name.split("/")[1])
        archive.writestr("LHT/punch.json", json.dumps(settings))
    return buffer.getvalue()


class Web:
    def __init__(self, app, peers):
        self.app, self.peers, self.lock = app, peers, threading.Lock()
        self.sessions, self.links, self.failures = {}, {}, {}
        self.hashing = threading.Semaphore(2)  # One check takes 16 MB.

    def _clean(self):
        now = time.monotonic()
        for table in (self.sessions, self.links, self.failures):
            for key in [k for k, value in table.items() if value[0] < now]:
                del table[key]

    # Sign in

    def username(self):
        return self.app.config().get("admin_user", "admin")

    @staticmethod
    def clean_username(name):
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9._@-]{1,64}", name):
            raise Refused(400, "Tên đăng nhập chỉ gồm chữ không dấu, số và . _ - @")
        return name

    def check(self, ip, password, field="admin_password", username=None):
        """The stored hash when the password (or the code for the first password) is right."""
        with self.lock:
            self._clean()
            until, count = self.failures.get(ip, (0, 0))
            if count >= TRIES:
                raise Refused(429, "Sai quá nhiều lần, thử lại sau 15 phút")
            # Counted before the check, so that parallel guesses do not slip through.
            self.failures[ip] = (time.monotonic() + TRY_SECONDS, count + 1)
        stored = self.app.config().get(field)
        if not stored:
            raise Refused(403, "Chưa tạo mật khẩu" if field == "admin_password" else "Mật khẩu đã được tạo, hãy đăng nhập")
        with self.hashing:
            good = isinstance(password, str) and hmac.compare_digest(password_hash(password, stored.split("$")[0]), stored)
        if username is not None:  # Checked together, so that nobody learns which one was wrong.
            same = isinstance(username, str) and username.strip().lower() == self.username().lower()
            if not (good and same):
                raise Refused(403, "Sai tên đăng nhập hoặc mật khẩu")
        if not good:
            raise Refused(403, "Sai mật khẩu" if field == "admin_password" else "Sai mã cài đặt")
        with self.lock:
            self.failures.pop(ip, None)
        return stored

    def new_session(self, stored):
        session = secrets.token_urlsafe(32)
        with self.lock:
            self.sessions[token_hash(session)] = (time.monotonic() + SESSION_SECONDS, stored)
        return session

    def login(self, ip, username, password):
        return self.new_session(self.check(ip, password, username=username))

    def change_password(self, ip, username, old, new, field="admin_password"):
        """Name and password. Every session ends; the caller gets a new one. The first time `old` is the code."""
        username = self.clean_username(username)
        if not isinstance(new, str) or not 10 <= len(new) <= 200:
            raise Refused(400, "Mật khẩu mới phải từ 10 ký tự")
        self.check(ip, old, field)
        with self.hashing:
            stored = password_hash(new)
        with self.peers.lock:
            config = files.load(self.app.config_path)
            config.update(admin_user=username, admin_password=stored)
            config.pop("setup_code", None)
            files.save(self.app.config_path, config)
        return self.new_session(stored)

    def signed_in(self, cookie):
        try:
            return bool(self.session(cookie))
        except Refused:
            return False

    def session(self, cookie):
        found = re.search(r"(?:^|;\s*)__Host-wgpunch=([A-Za-z0-9_-]+)", cookie or "")
        key = token_hash(found.group(1)) if found else ""
        with self.lock:
            self._clean()
            entry = self.sessions.get(key)
        # A new password ends every session.
        if entry is None or entry[1] != self.app.config().get("admin_password"):
            raise Refused(401, "Hãy đăng nhập")
        return key

    # Install links

    def new_link(self, name, mode, domain):
        """Mode client: a machine that uses this gateway. Mode gateway: another gateway with its own hostname."""
        if mode == "client":
            self.peers.check_name(name)
            domain = ""
        elif mode == "gateway":
            domain = domain.strip().lower() if isinstance(domain, str) else ""
            domain = re.sub(r"^https://|/$", "", domain)
            if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", domain):
                raise Refused(400, "Gateway cần tên miền riêng trên Cloudflare Tunnel, ví dụ gw2.example.com")
            if "https://" + domain == self.app.config()["url"]:
                raise Refused(400, "Tên miền này đang dùng cho gateway hiện tại. Hãy dùng tên miền khác")
            name = ""
        else:
            raise Refused(400, "invalid mode")
        code = secrets.token_urlsafe(24)
        with self.lock:
            self._clean()
            for old in [k for k, value in self.links.items() if value[1:] == (name, mode, domain)]:
                del self.links[old]
            self.links[token_hash(code)] = (time.monotonic() + LINK_SECONDS, name, mode, domain)
        base = "%s/punch/-/i/%s" % (self.app.config()["url"], code)
        answer = {"mode": mode, "name": name or domain, "minutes": LINK_SECONDS // 60,
                  "windows": "irm %s/windows.ps1 | iex" % base, "windows_file": "/punch/-/i/%s/LHT-Windows-%s.zip" % (code, mode),
                  "docker": "curl -4fsSL %s/docker.sh | sudo bash" % base, "docker_file": "/punch/-/i/%s/lht-docker-%s.tar.gz" % (code, mode)}
        if mode == "client":
            answer["env"] = 'PUNCH_URL: "%s"\nPUNCH_CODE: "%s"' % (self.app.config()["url"], code)
            answer["linux"] = "curl -4fsSL %s/linux.sh | sudo bash" % base
        return answer

    def download(self, code, name):
        with self.lock:
            self._clean()
            entry = self.links.get(token_hash(code))
        if entry is None:
            raise Refused(404, "Link cài đã dùng hoặc hết hạn; hãy tạo link mới")
        url, mode, domain = self.app.config()["url"], entry[2], entry[3]
        if name == "LHT-Windows-%s.zip" % mode:
            return windows_package({"mode": mode, "domain": domain} if mode == "gateway" else {"mode": mode, "url": url, "code": code}), "application/zip"
        if name == "lht-docker-%s.tar.gz" % mode:
            return tar_package({"WG_MODE": mode, "DOMAIN": domain} if mode == "gateway" else
                               {"WG_MODE": mode, "PUNCH_URL": url, "PUNCH_CODE": code}), "application/gzip"
        if name not in SCRIPTS or (name == "linux.sh" and mode != "client"):
            raise Refused(404, "not found")
        text = asset(name).replace("@URL@", url).replace("@CODE@", code).replace("@MODE@", mode)
        return text.encode("utf-8"), "text/plain; charset=utf-8"

    def enroll(self, code, key, app=False):
        if not isinstance(code, str):
            raise Refused(400, "code missing")
        with self.lock:
            self._clean()
            entry = self.links.get(token_hash(code))
            if entry is not None and entry[2] == "client":
                del self.links[token_hash(code)]  # Taken now: two callers cannot both use it.
        if entry is None or entry[2] != "client":
            raise Refused(404, "Link cài đã dùng hoặc hết hạn; hãy tạo link mới")
        try:
            return self.peers.add(entry[1], key, agent=True, app=app is True)
        except Exception:
            with self.lock:
                self.links[token_hash(code)] = entry
            raise

    def phone(self, name, again=False):
        """Phones have no agent: the key is made here, shown once and not kept."""
        if not again:
            self.peers.check_name(name)
        private, public = self.peers.wg.new_keys()
        client = (self.peers.replace_key if again else self.peers.add)(name, public)
        settings = self.settings(name)
        conf = wireguard_conf(client, private, settings["internet"], settings["dns"])
        return {"name": name, "conf": conf, "qr": self.draw(conf), "link": "%s#%s" % (self.punch_link(client["address"]), self.peers.punch_code(name))}

    def punch_link(self, address):
        return "%s/punch/%s" % (self.app.config()["url"], address.split(",")[0].split("/")[0].rpartition(".")[2])

    def settings(self, name=None):
        """For new clients, or those of one client."""
        config = self.app.config()
        own = config["clients"].get(name, {}) if name else {}
        return {"endpoint": config["endpoint"], "internet": own.get("internet", config.get("phone_internet", True)),
                "dns": own.get("dns", config.get("phone_dns", "1.1.1.1, 9.9.9.9"))}

    @staticmethod
    def clean(internet, dns):
        try:
            dns = ", ".join(str(ipaddress.ip_address(item)) for item in dns.replace(",", " ").split())
        except (AttributeError, ValueError):
            raise Refused(400, "DNS phải là địa chỉ IP, cách nhau bằng dấu phẩy")
        if type(internet) is not bool:
            raise Refused(400, "invalid internet")
        return internet, dns

    def save_client(self, name, internet, dns):
        internet, dns = self.clean(internet, dns)
        with self.peers.lock:
            config = files.load(self.app.config_path)
            client = config["clients"].get(name) if isinstance(name, str) else None
            if client is None:
                raise Refused(404, "Không có client này")
            client.update(internet=internet, dns=dns)
            files.save(self.app.config_path, config)
        return {"internet": internet, "dns": dns}

    def client_config(self, name):
        """What the Windows application asks for with its own token."""
        client, settings = self.app.config()["clients"][name], self.settings(name)
        return {"name": name, "internet": settings["internet"] if client.get("app") else False, "dns": settings["dns"], "endpoint": settings["endpoint"]}

    def save_settings(self, data):
        endpoint, internet, dns = data.get("endpoint"), data.get("internet"), data.get("dns")
        try:
            host, _, port = endpoint.rpartition(":")
            if not (ipaddress.IPv4Address(host).is_global and re.fullmatch(r"[0-9]{1,5}", port) and 1 <= int(port) <= 65535):
                raise ValueError
        except (AttributeError, ValueError):
            raise Refused(400, "Địa chỉ server phải có dạng IPv4-public:port")
        internet, dns = self.clean(internet, dns)
        with self.peers.lock:
            config = files.load(self.app.config_path)
            config.update(endpoint=endpoint, phone_internet=internet, phone_dns=dns)
            files.save(self.app.config_path, config)
        return self.settings()

    @staticmethod
    def draw(text):
        size, path = qr.path(text)
        return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d"><path fill="#fff" d="M0 0h%dv%dH0z"/><path d="%s"/></svg>' % (size, size, size, size, path))

    # Requests of the page

    def api(self, path, data):
        if path == "/api/status":
            config = self.app.config()
            clients = self.peers.status()
            for client in clients:
                own = self.settings(client["name"])
                client.update(internet=own["internet"], dns=own["dns"])
                client["punch"] = None if client["agent"] or client["missing"] else self.punch_link(client["address"])
                client["code"] = self.peers.punch_code(client["name"]) if client["punch"] else None
            return {"interface": config["interface"], "endpoint": config["endpoint"], "username": self.username(), "now": int(time.time()), "clients": clients}
        if path == "/api/link":
            return self.new_link(data.get("name"), data.get("mode", "client"), data.get("domain"))
        if path == "/api/phone":
            return self.phone(data.get("name"))
        if path == "/api/client":
            return self.save_client(data.get("name"), data.get("internet"), data.get("dns"))
        if path == "/api/new-code":
            self.peers.lookup(data.get("name"))
            return {"code": self.peers.punch_code(data["name"], new=True)}
        if path == "/api/new-qr":
            return self.phone(data.get("name"), again=True)
        if path == "/api/firewall":
            network = self.peers.network()
            return {"udp": self.peers.wg.listen_port(), "subnet": str(network.network_address), "mask": str(network.netmask)}
        if path == "/api/settings":
            return self.save_settings(data) if data else self.settings()
        if path == "/api/remove":
            self.peers.remove(data.get("name"))
            return {"ok": True}
        raise Refused(404, "not found")
