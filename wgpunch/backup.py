"""Move a gateway to another machine: its key, range and clients. Never the account of the admin page.

The browser encrypts the file. What comes back is checked field by field and the .conf file is written
anew from the values, because a line such as PostUp in it would be run as root.
"""
import base64
import ipaddress
import logging
import re

from . import files, wol
from .server_common import Refused

log = logging.getLogger("backup")
FORMAT, VERSION, MOST = "lhtunnel-gateway", 1, 2000
BEFORE = ".before-restore"
SECRET, HASH = re.compile(r"[A-Za-z0-9+/]{43}="), re.compile(r"[0-9a-f]{64}")
NAME, CODE = re.compile(r"[A-Za-z0-9_-]{1,40}"), re.compile(r"[a-z0-9]{8}")
KEPT = ("public_key", "private_key", "listen_port", "token_sha256", "punch_code", "agent", "app", "internet", "dns", "blocked", "until", "quota", "share")


def peers_in(text):
    """public key -> allowed IPs, of a .conf file."""
    found, key = {}, None
    for line in text.splitlines():
        if line.strip().startswith("["):
            key = None
        match = re.match(r"\s*(PublicKey|AllowedIPs)\s*=\s*(.*?)\s*$", line)
        if match and match.group(1) == "PublicKey":
            key = match.group(2)
            found[key] = ""
        elif match and key:
            found[key] = ",".join(match.group(2).replace(",", " ").split())
    return found


def value(text, field):
    match = re.search(r"(?m)^\s*%s\s*=\s*(\S+)" % field, text)
    if not match:
        raise Refused(500, "File cấu hình WireGuard thiếu %s" % field)
    return match.group(1)


def export(app):
    with app.peers.lock:
        config, text = app.config(), app.peers.conf()
        live, clients = peers_in(text), {}
        for name, client in config["clients"].items():
            clients[name] = {key: client[key] for key in KEPT if key in client}
            clients[name]["used"] = app.peers.usage.get(name, {}).get("used", 0)
            clients[name]["allowed"] = live.pop(client["public_key"], "") or app.peers.allowed(client)
        return {"format": FORMAT, "version": VERSION, "clients": clients,
                "server": {"private_key": value(text, "PrivateKey"), "address": value(text, "Address"), "port": int(value(text, "ListenPort"))},
                "others": [{"public_key": key, "allowed": allowed} for key, allowed in live.items()],
                "internet": config.get("phone_internet", True), "dns": config.get("phone_dns", "1.1.1.1, 9.9.9.9"), "apart": config.get("clients_apart", False),
                "wol": config.get("wol", []), "wol_targets": config.get("wol_targets", [])}


def need(condition, what):
    if not condition:
        raise Refused(400, "File sao lưu không hợp lệ: " + what)


def ranges(text):
    need(isinstance(text, str) and 0 < len(text) < 1000, "dải IP")
    try:
        return ",".join(str(ipaddress.IPv4Network(part)) for part in text.split(","))
    except ValueError:
        need(False, "dải IP")


def checked(data, clean):
    """Only known fields with the right form. clean(internet, dns) is the check of the settings page."""
    need(isinstance(data, dict) and data.get("format") == FORMAT and data.get("version") == VERSION, "không phải của LHTunnel")
    server, clients, others = data.get("server"), data.get("clients"), data.get("others")
    need(isinstance(server, dict) and isinstance(clients, dict) and isinstance(others, list) and len(clients) + len(others) <= MOST, "cấu trúc")

    def secret(text, what):
        need(isinstance(text, str) and SECRET.fullmatch(text) and len(base64.b64decode(text)) == 32, what)
        return text

    def number(value, low, high, what):
        need(type(value) is int and low <= value <= high, what)
        return value
    try:
        address = ipaddress.IPv4Interface(server.get("address"))
    except (ValueError, TypeError):
        need(False, "địa chỉ gateway")
    need(address.network.prefixlen < 31, "địa chỉ gateway")
    result = {"private_key": secret(server.get("private_key"), "khóa gateway"), "address": str(address), "port": number(server.get("port"), 1, 65535, "port"),
              "clients": {}, "others": [], "keys": set()}

    def once(key):
        need(key not in result["keys"], "khóa bị trùng")
        result["keys"].add(key)
        return key
    result["internet"], result["dns"] = clean(data.get("internet"), data.get("dns"))
    result["apart"] = data.get("apart", False)
    need(type(result["apart"]) is bool, "cài đặt")
    if "wol" in data:  # Not in a file of an earlier version.
        result["wol"] = wol.checked(data["wol"])
    if "wol_targets" in data:
        need(isinstance(data["wol_targets"], list) and all(isinstance(t, str) for t in data["wol_targets"]), "nơi gửi WOL")
        result["wol_targets"] = wol.targets(" ".join(data["wol_targets"]))
    for name, client in clients.items():
        need(NAME.fullmatch(name) and isinstance(client, dict), "tên máy")
        new = {"public_key": once(secret(client.get("public_key"), name)), "listen_port": number(client.get("listen_port"), 1, 65535, name),
               "allowed": ranges(client.get("allowed")), "until": number(client.get("until", 0), 0, 2 ** 40, name),
               "quota": number(client.get("quota", 0), 0, 2 ** 60, name), "used": number(client.get("used", 0), 0, 2 ** 60, name)}
        new["spent"] = bool(new["quota"]) and new["used"] >= new["quota"]
        need(isinstance(client.get("token_sha256"), str) and HASH.fullmatch(client["token_sha256"]), name)
        new["token_sha256"], new["address"] = client["token_sha256"], new["allowed"].split("/")[0]
        for key in ("agent", "app", "blocked"):
            need(type(client.get(key, False)) is bool, name)
            new[key] = client.get(key, False)
        if "private_key" in client:
            new["private_key"] = secret(client["private_key"], name)
        if "punch_code" in client:
            need(isinstance(client["punch_code"], str) and CODE.fullmatch(client["punch_code"]), name)
            new["punch_code"] = client["punch_code"]
        if "share" in client:
            share = client["share"]
            need(isinstance(share, dict) and isinstance(share.get("user"), str) and re.fullmatch(r"[A-Za-z0-9._@-]{1,64}", share["user"]), name)
            need(isinstance(share.get("password"), str) and re.fullmatch(r"[0-9a-f]{32}\$[0-9a-f]{128}", share["password"]), name)
            new["share"] = {"user": share["user"], "password": share["password"]}
        if "internet" in client or "dns" in client:
            new["internet"], new["dns"] = clean(client.get("internet"), client.get("dns"))
        result["clients"][name] = new
    for other in others:
        need(isinstance(other, dict), "peer khác")
        result["others"].append({"public_key": once(secret(other.get("public_key"), "peer khác")), "allowed": ranges(other.get("allowed"))})
    return result


def restore(app, data, clean):
    """Write the files. The program has to start again: only then the interface gets the other key."""
    new = checked(data, clean)
    public = app.peers.wg.run("pubkey", input=new["private_key"] + "\n")
    need(SECRET.fullmatch(public) and public not in new["keys"], "khóa gateway")
    lines = ["[Interface]", "PrivateKey = " + new["private_key"], "Address = " + new["address"], "ListenPort = %d" % new["port"], "MTU = 1420"]
    peers = [(name, c["public_key"], c["allowed"]) for name, c in new["clients"].items() if app.peers.active(c)]
    for name, key, allowed in peers + [("other", o["public_key"], o["allowed"]) for o in new["others"]]:
        lines += ["", "# " + name, "[Peer]", "PublicKey = " + key, "AllowedIPs = " + allowed]
    with app.peers.lock:
        config = files.load(app.config_path)
        files.save(app.config_path + BEFORE, {"config": config, "conf": app.peers.conf()})
        host = config["endpoint"].rpartition(":")[0]  # This machine, but the port that the clients know.
        config.update(public_key=public, endpoint="%s:%d" % (host, new["port"]), clients=new["clients"], phone_internet=new["internet"], phone_dns=new["dns"], clients_apart=new["apart"], restored=True)
        config.update({key: new[key] for key in ("wol", "wol_targets") if key in new})
        app.peers.usage = {name: {"used": c.pop("used"), "seen": 0, "key": c["public_key"]} for name, c in new["clients"].items()}
        files.save(app.peers.usage_path(), app.peers.usage)
        app.peers.save_conf("\n".join(lines) + "\n")
        files.save(app.config_path, config)
    log.warning("Đã khôi phục %d máy từ bản sao lưu, chương trình khởi động lại", len(new["clients"]))
    return len(new["clients"])


def finish(config_path, config, write_conf, bring_up):
    """At the start after a restore: the new tunnel, or the one from before when it does not come up."""
    if not config.pop("restored", False):
        return config
    try:
        bring_up()
    except Exception as exc:
        log.error("Không bật được cấu hình khôi phục (%s), quay về cấu hình trước đó", exc)
        before = files.load(config_path + BEFORE)
        write_conf(before["conf"])
        files.save(config_path, before["config"])
        raise SystemExit(3)
    files.save(config_path, config)
    return config
