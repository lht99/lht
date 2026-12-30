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

from . import files, linux, qr, totp
from .peers import wireguard_conf
from .server_common import Refused, token_hash

HERE = os.path.dirname(os.path.abspath(__file__))
SESSION_SECONDS, LINK_SECONDS = 12 * 3600, 30 * 60
TRIES, TRY_SECONDS = 5, 15 * 60
GUESSES = 30  # Wrong setup codes or one-time codes from all addresses together, in the same time: these are short.
PAGES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"), "/style.css": ("style.css", "text/css"),
         "/guide": ("guide.html", "text/html"), "/ip": ("ip.html", "text/html"), "/my-ip": ("ip.html", "text/html"), "/ip.js": ("ip.js", "text/javascript"),
         "/punch": ("phone.html", "text/html"), "/guide.js": ("guide.js", "text/javascript"), "/phone.js": ("phone.js", "text/javascript"),
         "/share": ("share.html", "text/html"), "/share.js": ("share.js", "text/javascript"), "/common.js": ("common.js", "text/javascript")}
ROOT = os.path.dirname(HERE)
PARTS = ("wgpunch", "deploy", "windows", "Dockerfile", ".dockerignore", "compose.yml", "healthcheck.py", "docker.sh", "README.md", "HUONG-DAN-DOCKER.md", "VERSION", "LICENSE", "release.sh", ".gitignore", ".gitattributes")
SCRIPTS = {"windows.ps1", "docker.sh", "linux.sh"}


def version(root=ROOT):
    """The number of this release; empty when the file is missing or damaged."""
    try:
        with open(os.path.join(root, "VERSION"), encoding="utf-8") as handle:
            text = handle.read(100).strip()
    except (OSError, UnicodeError):
        return ""
    return text if re.fullmatch(r"[0-9A-Za-z.+-]{1,30}", text) else ""


VERSION = version()  # Once: an upgrade starts the program again.


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1).hex()
    return "%s$%s" % (salt, digest)


def new_setup_code(config):
    """No password yet: whoever has this code chooses it on the page. The page is open to the Internet."""
    code = "%08d" % secrets.randbelow(10 ** 8)
    for key in ("admin_password", "otp_secret", "otp_last"):
        config.pop(key, None)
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


def compose(mode, **settings):
    """The compose file of the released image, filled in and without the notes for people who edit it by hand."""
    with open(os.path.join(ROOT, "deploy", "compose.%s.yml" % mode), encoding="utf-8") as handle:
        text = handle.read()
    text = re.sub(r"(?m)^(\s*[^#\s].*?)\s+#.*$", r"\1", text)
    for key, value in settings.items():
        text = re.sub(r"(?m)^(\s*%s:).*$" % key, lambda line: '%s "%s"' % (line.group(1), value), text)
    return text


class Web:
    def __init__(self, app, peers):
        self.app, self.peers, self.lock = app, peers, threading.Lock()
        self.sessions, self.links, self.failures = {}, {}, {}
        self.guesses, self.otp_new = {"setup_code": [], "otp": []}, ("", 0)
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

    def guess(self, kind, right):
        """Count wrong guesses of a short code; refuse all of them after too many."""
        with self.lock:
            now = time.monotonic()
            self.guesses[kind] = [t for t in self.guesses[kind] if now - t < TRY_SECONDS]
            if len(self.guesses[kind]) >= GUESSES:
                raise Refused(429, "Có quá nhiều lần nhập sai mã, thử lại sau 15 phút")
            if not right:
                self.guesses[kind].append(now)

    def use_otp(self, text):
        """Whether this one-time code is right. It cannot be used a second time."""
        with self.peers.lock:
            config = files.load(self.app.config_path)
            step = totp.matching_step(config["otp_secret"], text, config.get("otp_last", 0))
            self.guess("otp", step is not None)
            if step is None:
                return False
            config["otp_last"] = step
            files.save(self.app.config_path, config)
            return True

    def check(self, ip, password, field="admin_password", username=None, otp=None):
        """Refuses unless the password (or the setup code), and the one-time code where it is on, are right."""
        with self.lock:
            self._clean()
            until, count = self.failures.get(ip, (0, 0))
            if count >= TRIES:
                raise Refused(429, "Sai quá nhiều lần, thử lại sau 15 phút")
            # Counted before the check, so that parallel guesses do not slip through.
            self.failures[ip] = (time.monotonic() + TRY_SECONDS, count + 1)
        config = self.app.config()
        stored = config.get(field)
        if not stored:
            raise Refused(403, "Chưa tạo mật khẩu" if field == "admin_password" else "Mật khẩu đã được tạo, hãy đăng nhập")
        with self.hashing:
            good = isinstance(password, str) and hmac.compare_digest(password_hash(password, stored.split("$")[0]), stored)
        if field == "setup_code":
            self.guess("setup_code", good)
        if username is not None:
            good = good and isinstance(username, str) and username.strip().lower() == self.username().lower()
        second = field == "admin_password" and bool(config.get("otp_secret"))
        if second:
            good = good and self.use_otp(otp)
        if not good:  # Nobody learns which part was wrong.
            what = "Sai mã cài đặt" if field == "setup_code" else "Sai tên đăng nhập, mật khẩu" if username is not None and second else \
                "Sai tên đăng nhập hoặc mật khẩu" if username is not None else "Sai mật khẩu"
            raise Refused(403, what + (" hoặc mã OTP" if second else ""))
        with self.lock:
            self.failures.pop(ip, None)

    def confirm(self, otp):
        """For what a session alone may not do. Asks for the one-time code only where that is on."""
        if self.app.config().get("otp_secret") and not self.use_otp(otp):
            raise Refused(403, "Sai mã OTP")

    def stamp(self):
        """Changes with the password and with the second step, which ends every session."""
        config = self.app.config()
        return config.get("admin_password"), config.get("otp_secret")

    def new_session(self):
        session = secrets.token_urlsafe(32)
        with self.lock:
            self.sessions[token_hash(session)] = (time.monotonic() + SESSION_SECONDS, self.stamp())
        return session

    def login(self, ip, username, password, otp=None):
        self.check(ip, password, username=username, otp=otp)
        return self.new_session()

    def change_password(self, ip, username, old, new, field="admin_password", otp=None):
        """Name and password. Every session ends; the caller gets a new one. The first time `old` is the code."""
        username = self.clean_username(username)
        if not isinstance(new, str) or not 10 <= len(new) <= 200:
            raise Refused(400, "Mật khẩu mới phải từ 10 ký tự")
        self.check(ip, old, field, otp=otp)
        with self.hashing:
            stored = password_hash(new)
        with self.peers.lock:
            config = files.load(self.app.config_path)
            config.update(admin_user=username, admin_password=stored)
            config.pop("setup_code", None)
            files.save(self.app.config_path, config)
        return self.new_session()

    def otp_start(self):
        """A secret to scan. It counts only after a code made with it was entered."""
        if self.app.config().get("otp_secret"):
            raise Refused(409, "OTP đang bật. Tắt trước rồi mới tạo mã mới được")
        secret = totp.new_secret()
        self.otp_new = secret, time.monotonic() + 600
        text = totp.uri(secret, self.username(), self.app.config()["url"].split("://")[1])
        return {"qr": self.draw(text), "secret": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))}

    def otp_on(self, ip, password, code):
        secret, until = self.otp_new
        if not secret or time.monotonic() > until or self.app.config().get("otp_secret"):
            raise Refused(409, "Mã QR đã hết hạn, hãy tạo lại")
        self.check(ip, password)
        step = totp.matching_step(secret, code)
        self.guess("otp", step is not None)
        if step is None:
            raise Refused(403, "Sai mã OTP. Kiểm tra giờ trên điện thoại rồi nhập mã mới nhất")
        with self.peers.lock:
            config = files.load(self.app.config_path)
            config.update(otp_secret=secret, otp_last=step)
            files.save(self.app.config_path, config)
        self.otp_new = "", 0
        return self.new_session()

    def otp_off(self, ip, password, code):
        self.check(ip, password, otp=code)
        with self.peers.lock:
            config = files.load(self.app.config_path)
            config.pop("otp_secret", None)
            config.pop("otp_last", None)
            files.save(self.app.config_path, config)
        return self.new_session()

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
        if entry is None or not self.app.config().get("admin_password") or entry[1] != self.stamp():
            raise Refused(401, "Hãy đăng nhập")
        return key

    # Install links

    def new_link(self, name, mode, domain, limits=None, existing=False):
        """Mode client: a machine that uses this gateway; existing: the program takes over a client made on the page. Mode gateway: another gateway with its own hostname."""
        if mode == "client":
            if existing:
                return self.commands(self.peers.install_code(name), name, mode, "", 0)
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
            for old in [k for k, value in self.links.items() if value[1:4] == (name, mode, domain)]:
                del self.links[old]
            self.links[token_hash(code)] = (time.monotonic() + LINK_SECONDS, name, mode, domain, limits)
        return self.commands(code, name, mode, domain, LINK_SECONDS // 60)

    def link(self, code):
        """(name, mode, domain, limits, whether the client exists already) of an install code."""
        with self.lock:
            self._clean()
            entry = self.links.get(token_hash(code))
        if entry is not None:
            return entry[1:] + (False,)
        for name, client in self.app.config()["clients"].items():
            if client.get("install_code") and hmac.compare_digest(client["install_code"].encode(), code.encode()):
                return name, "client", "", None, True
        raise Refused(404, "Link cài đã dùng hoặc hết hạn; hãy tạo link mới")

    def commands(self, code, name, mode, domain, minutes):
        """minutes: how long the code works; 0 when it does so until the client is installed."""
        base = "%s/punch/-/i/%s" % (self.app.config()["url"], code)
        answer = {"mode": mode, "name": name or domain, "minutes": minutes,
                  "windows": "irm %s/windows.ps1 | iex" % base, "windows_file": "/punch/-/i/%s/LHT-Windows-%s.zip" % (code, mode),
                  "docker": "curl -4fsSL %s/docker.sh | sudo bash" % base, "compose": self.compose(mode, domain, code)}
        if mode == "client":
            answer["linux"] = "curl -4fsSL %s/linux.sh | sudo bash" % base
        return answer

    def compose(self, mode, domain, code):
        return compose(mode, DOMAIN=domain) if mode == "gateway" else compose(mode, PUNCH_URL=self.app.config()["url"], PUNCH_CODE=code)

    def download(self, code, name):
        _, mode, domain, _, _ = self.link(code)
        url = self.app.config()["url"]
        if name == "LHT-Windows-%s.zip" % mode:
            return windows_package({"mode": mode, "domain": domain} if mode == "gateway" else {"mode": mode, "url": url, "code": code}), "application/zip"
        if name == "lht-docker-%s.tar.gz" % mode:
            return tar_package({"WG_MODE": mode, "DOMAIN": domain} if mode == "gateway" else
                               {"WG_MODE": mode, "PUNCH_URL": url, "PUNCH_CODE": code}), "application/gzip"
        if name not in SCRIPTS or (name == "linux.sh" and mode != "client"):
            raise Refused(404, "not found")
        text = asset(name).replace("@URL@", url).replace("@CODE@", code).replace("@MODE@", mode)
        if name == "docker.sh":
            text = text.replace("@COMPOSE@", self.compose(mode, domain, code).strip())
        return text.encode("utf-8"), "text/plain; charset=utf-8"

    def enroll(self, code, key, app=False):
        if not isinstance(code, str):
            raise Refused(400, "code missing")
        name, _, _, _, existing = self.link(code)
        if existing:  # Two callers cannot both use it: the second finds an installed client.
            return self.peers.adopt(name, key, app=app is True)
        with self.lock:
            entry = self.links.get(token_hash(code))
            if entry is not None and entry[2] == "client":
                del self.links[token_hash(code)]  # Taken now: two callers cannot both use it.
        if entry is None or entry[2] != "client":
            raise Refused(404, "Link cài đã dùng hoặc hết hạn; hãy tạo link mới")
        try:
            return self.peers.add(entry[1], key, agent=True, app=app is True, limits=entry[4])
        except Exception:
            with self.lock:
                self.links[token_hash(code)] = entry
            raise

    def phone(self, name, again=False, limits=None):
        """Phones have no agent: the key is made here and kept, so that the QR code can be shown at any time."""
        if not again and name != "":
            self.peers.check_name(name)
        private, public = self.peers.wg.new_keys()
        if again:
            self.peers.replace_key(name, public, private=private)
        else:
            name = self.peers.add(name, public, private=private, limits=limits)["name"]
        return self.show(name)

    def show(self, name):
        """Drawn from the current settings at every request; no image is stored."""
        client, private = self.peers.saved(name)
        settings = self.settings(name)
        conf = wireguard_conf(client, private, settings["internet"], settings["dns"])
        return {"name": name, "conf": conf, "qr": self.draw(conf), "link": self.coded_link(name)}

    def outline(self, name):
        """The configuration of a machine with the installed program. Its private key is only there."""
        if not self.peers.lookup(name).get("agent"):
            raise Refused(409, "Máy này không cài chương trình, hãy tải file .conf đầy đủ")
        settings = self.settings(name)
        return {"name": name, "conf": wireguard_conf(self.peers.describe_now(name), "(chỉ có trên máy đó)", settings["internet"], settings["dns"])}

    def share(self, name, user):
        """A sign-in for somebody else that shows this one client and nothing more. The password is told once."""
        user, client = self.clean_username(user), self.peers.lookup(name)
        if not client.get("private_key"):
            raise Refused(409, "Chỉ chia sẻ được máy có QR lưu sẵn. Bấm Cấp QR mới trước")
        password = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(12))
        stored = password_hash(password)
        with self.peers.lock:
            config = files.load(self.app.config_path)
            taken = [n for n, c in config["clients"].items() if n != name and c.get("share", {}).get("user", "").lower() == user.lower()]
            if taken or user.lower() == self.username().lower():
                raise Refused(409, "Tên đăng nhập này đã dùng")
            config["clients"][name]["share"] = {"user": user, "password": stored}
            files.save(self.app.config_path, config)
        return {"url": self.app.config()["url"] + "/punch/-/share", "user": user, "password": password}

    def unshare(self, name):
        self.peers.lookup(name)
        with self.peers.lock:
            config = files.load(self.app.config_path)
            config["clients"][name].pop("share", None)
            files.save(self.app.config_path, config)

    def guest(self, ip, user, password):
        """The QR code and punch link of a shared client."""
        key = "share " + ip
        with self.lock:
            self._clean()
            _, count = self.failures.get(key, (0, 0))
            if count >= TRIES:
                raise Refused(429, "Sai quá nhiều lần, thử lại sau 15 phút")
            self.failures[key] = (time.monotonic() + TRY_SECONDS, count + 1)
        user = user.strip().lower() if isinstance(user, str) else ""
        name, client = next(((n, c) for n, c in self.app.config()["clients"].items() if user and c.get("share", {}).get("user", "").lower() == user), (None, {}))
        stored = client.get("share", {}).get("password") or "00" * 16 + "$" + "0" * 128  # The same time for a wrong name.
        with self.hashing:
            good = isinstance(password, str) and hmac.compare_digest(password_hash(password, stored.split("$")[0]), stored)
        if not good or name is None:
            raise Refused(403, "Sai tên đăng nhập hoặc mật khẩu")
        with self.lock:
            self.failures.pop(key, None)
        if not self.peers.active(client):
            raise Refused(403, "Tài khoản này đã hết hạn, hết dung lượng hoặc đang bị tạm khóa")
        return dict(self.show(name), until=client.get("until", 0), quota=client.get("quota", 0), used=self.peers.usage.get(name, {}).get("used", 0))

    def punch_link(self, address):
        return "%s/punch/%s" % (self.app.config()["url"], address.split(",")[0].split("/")[0].rpartition(".")[2])

    def coded_link(self, name):
        """The punch link with the code in it, for a browser that does not have the code yet."""
        client, address = self.peers.lookup(name), next((s["address"] for s in self.peers.status() if s["name"] == name), "")
        if client.get("agent") or not address:
            raise Refused(409, "Máy %s không dùng link punch" % name)
        return "%s#%s" % (self.punch_link(address), self.peers.punch_code(name))

    def settings(self, name=None):
        """For new clients, or those of one client."""
        config = self.app.config()
        own = config["clients"].get(name, {}) if name else {}
        result = {"endpoint": config["endpoint"], "internet": own.get("internet", config.get("phone_internet", True)),
                  "dns": own.get("dns", config.get("phone_dns", "1.1.1.1, 9.9.9.9"))}
        if not name and not self.peers.store:  # Windows has no such rule.
            result["between"] = not config.get("clients_apart", False)
        return result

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
        if type(data.get("between", True)) is not bool:
            raise Refused(400, "invalid between")
        with self.peers.lock:
            config = files.load(self.app.config_path)
            config.update(endpoint=endpoint, phone_internet=internet, phone_dns=dns)
            if "between" in data:
                config["clients_apart"] = not data["between"]
            files.save(self.app.config_path, config)
        linux.changed.set()
        return self.settings()

    @staticmethod
    def draw(text):
        size, path = qr.path(text)
        return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d"><path fill="#fff" d="M0 0h%dv%dH0z"/><path d="%s"/></svg>' % (size * 8, size * 8, size, size, size, size, path))

    # Requests of the page

    def api(self, path, data):
        if path == "/api/status":
            config = self.app.config()
            clients = self.peers.status()
            for client in clients:
                own = self.settings(client["name"])
                client.update(internet=own["internet"], dns=own["dns"])
                client["direct"] = self.app.pairs.live(client["name"]) if client["agent"] else []
                client["offline"] = self.app.pairs.offline(client["name"])
                client["punch"] = None if client["agent"] or not client["address"] else self.punch_link(client["address"])
                client["qr"] = bool(config["clients"].get(client["name"], {}).get("private_key"))
                client["share"] = config["clients"].get(client["name"], {}).get("share", {}).get("user", "")
            return {"interface": config["interface"], "endpoint": config["endpoint"], "username": self.username(), "otp": bool(config.get("otp_secret")), "otp_quiet": config.get("otp_quiet") is True, "now": int(time.time()), "version": VERSION, "clients": clients}
        if path == "/api/punch-link":
            return {"link": self.coded_link(data.get("name"))}
        if path == "/api/otp-reminder":  # Only whether the page speaks of it.
            if type(data.get("off")) is not bool:
                raise Refused(400, "invalid off")
            with self.peers.lock:
                config = files.load(self.app.config_path)
                config["otp_quiet"] = data["off"]
                files.save(self.app.config_path, config)
            return {"off": data["off"]}
        if path == "/api/otp-new":
            return self.otp_start()
        if path == "/api/link":
            return self.new_link(data.get("name"), data.get("mode", "client"), data.get("domain"),
                                 self.peers.limits(data.get("until", 0), data.get("quota", 0)), data.get("existing") is True)
        if path == "/api/phone":
            return self.phone(data.get("name"), limits=self.peers.limits(data.get("until", 0), data.get("quota", 0)))
        if path == "/api/client":
            return self.save_client(data.get("name"), data.get("internet"), data.get("dns"))
        if path == "/api/qr":
            return self.show(data.get("name"))
        if path == "/api/agent-conf":
            return self.outline(data.get("name"))
        if path == "/api/access":
            self.peers.access(data.get("name"), data.get("blocked"), data.get("until"), data.get("quota", 0), data.get("reset"))
            return {"ok": True}
        if path == "/api/share":
            return self.share(data.get("name"), data.get("user"))
        if path == "/api/unshare":
            self.unshare(data.get("name"))
            return {"ok": True}
        if path == "/api/new-code":
            self.peers.lookup(data.get("name"))
            return {"code": self.peers.punch_code(data["name"], new=True)}
        if path == "/api/forget-key":
            self.peers.forget_key(data.get("name"))
            return {"ok": True}
        if path == "/api/new-qr":
            return self.phone(data.get("name"), again=True)
        if path == "/api/gateway-compose":
            return {"compose": compose("gateway")}
        if path == "/api/firewall":
            network = self.peers.network()
            return {"udp": self.peers.wg.listen_port(), "subnet": str(network.network_address), "mask": str(network.netmask)}
        if path == "/api/settings":
            return self.save_settings(data) if data else self.settings()
        if path == "/api/wol":
            return self.app.wol.places()
        if path == "/api/wol-save":
            return self.app.wol.save(data.get("name"), data.get("mac"), data.get("auto", True), data.get("targets", ""), data.get("old"))
        if path == "/api/wol-remove":
            return self.app.wol.remove(data.get("mac"))
        if path == "/api/wol-wake":
            return self.app.wol.wake(data.get("mac"))
        if path == "/api/remove":
            self.peers.remove(data.get("name"))
            return {"ok": True}
        raise Refused(404, "not found")
