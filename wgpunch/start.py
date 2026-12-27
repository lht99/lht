"""Start of the container, and of the Linux client service. WG_MODE: gateway (default) or client."""
import logging
import os
import re
import signal
import sys
import threading

from . import backup, files, gateway, linux
from .client import Agent, enroll
from .http import ApiError, public_ip
from .peers import write_text
from .server import serve
from .web import new_setup_code
from .wg import WgError, WireGuard

log = logging.getLogger("start")
STATE = os.environ.get("STATE_DIR", "/state")
SERVER, CLIENT = os.path.join(STATE, "server.json"), os.path.join(STATE, "client.json")


def setting(name, default, pattern):
    value = os.environ.get(name, "").strip() or default
    if not re.fullmatch(pattern, value):
        sys.exit("Biến %s thiếu hoặc không hợp lệ: %r" % (name, value))
    return value


def new_gateway():
    domain, interface = setting("DOMAIN", "", gateway.DOMAIN), setting("WG_NAME", "lht", r"[A-Za-z0-9_-]{1,15}")
    udp, http = setting("UDP_PORT", "51888", r"[0-9]{2,5}"), setting("HTTP_PORT", "3344", r"[0-9]{2,5}")
    network, conf = setting("NETWORK", "10.88.88.0/24", r"[0-9.]+/[0-9]+"), os.path.join(STATE, interface + ".conf")
    if linux.exists(interface) or os.path.exists(conf):
        sys.exit("%s đã có trên máy này nhưng chưa thấy dữ liệu của nó. Nếu vừa đổi dòng volumes trong compose, hãy trả lại dòng cũ. "
                 "Nếu là chương trình khác, đặt WG_NAME khác." % interface)
    endpoint = os.environ.get("ENDPOINT", "").strip() or "%s:%s" % (public_ip(), udp)
    config, text, _ = gateway.create(domain, endpoint, WireGuard(interface), network, int(http))
    write_text(conf, text)
    files.save(SERVER, dict(config, wg_conf=conf))


def follow_name(config):
    """The interface is renamed when WG_NAME was changed."""
    old, new = config["interface"], setting("WG_NAME", "lht", r"[A-Za-z0-9_-]{1,15}")
    if old == new:
        return config
    if linux.exists(new) and (linux.exists(old) or WireGuard(new).public_key() != config["public_key"]):
        log.error("Không đổi được %s thành %s: máy này đã có interface %s", old, new, new)
        return config
    with open(config["wg_conf"], encoding="utf-8") as handle:
        text = handle.read()
    conf = os.path.join(STATE, new + ".conf")
    write_text(conf, re.sub(r"(?m)^(Post(?:Up|Down)\s*=.*)$", lambda line: re.sub(r"(?<![\w-])%s(?![\w-])" % re.escape(old), new, line.group(1)), text))
    try:
        linux.rename(old, new, gateway.network_of(text), re.search(r"(?m)^\s*ListenPort\s*=\s*(\d+)", text).group(1))
    except WgError as exc:
        os.unlink(conf)
        log.error("Không đổi được %s thành %s: %s", old, new, exc)
        return config
    previous, config = config["wg_conf"], dict(config, interface=new, wg_conf=conf)
    files.save(SERVER, config)
    os.unlink(previous)
    log.info("Đã đổi interface %s thành %s", old, new)
    return config


def run_gateway():
    """The interface stays up when the container stops, so an update does not cut anybody off."""
    if not os.path.exists(SERVER):
        new_gateway()
    config = files.load(SERVER)
    # Each value works once, so that the variable may stay in the compose file.
    for variable, mark, keys, what in (("RESET_PASSWORD", "reset_done", ("admin_password", "otp_secret", "otp_last"), "tài khoản quản trị"),
                                       ("RESET_OTP", "reset_otp_done", ("otp_secret", "otp_last"), "xác thực OTP")):
        value = os.environ.get(variable, "").strip()
        if value and config.get(mark) != value:
            config = {key: config[key] for key in config if key not in keys}
            config[mark] = value
            files.save(SERVER, config)
            log.warning("Đã bỏ %s theo %s", what, variable)
    if not config.get("admin_password"):  # Printed at every start until the password exists; only its hash is kept.
        code = new_setup_code(config)
        files.save(SERVER, config)
        print("Mã cài đặt: %s\nTạo mật khẩu quản trị tại: %s/#ma=%s" % (code, config["url"], code), flush=True)
    config = follow_name(config)
    name, conf = config["interface"], config["wg_conf"]
    with open(conf, encoding="utf-8") as handle:
        text = handle.read()

    def bring_up():
        linux.call("ip", "link", "del", "dev", name, quiet=True)
        linux.call("wg-quick", "up", conf)
    backup.finish(SERVER, config, lambda old: write_text(conf, old), bring_up)
    if not linux.exists(name):
        linux.call("wg-quick", "up", conf)
    linux.call("ip", "link", "set", "mtu", "1420", "dev", name)
    linux.switch("net/ipv4/ip_forward")
    threading.Thread(target=linux.keep_rules, args=(name, gateway.network_of(text), WireGuard(name).listen_port(), lambda: files.load(SERVER).get("clients_apart", False)), daemon=True).start()
    serve(SERVER)


def run_client():
    if not os.path.exists(CLIENT):
        url, code = setting("PUNCH_URL", "", r"https://\S+"), setting("PUNCH_CODE", "", r"[A-Za-z0-9_-]{32}")
        name = setting("WG_NAME", "lht", r"[A-Za-z0-9_-]{1,15}")
        if linux.exists(name):
            sys.exit("Interface %s đã có trên máy này. Đặt WG_NAME khác." % name)
        files.save(CLIENT, dict(enroll(url, code, WireGuard(name)), interface=name))
        log.info("Đã đăng ký với %s", url)
    config = files.load(CLIENT)
    wg = WireGuard(config["interface"])
    system = linux.LinuxClient(wg)
    try:
        system.up(config)
        Agent(config, wg, system=system, save=lambda new: files.save(CLIENT, new)).run()
    finally:
        system.down()  # Otherwise the machine would keep sending into a dead tunnel.


def end(*_):
    raise SystemExit


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    os.umask(0o077)
    mode = setting("WG_MODE", "gateway", "gateway|client")
    if os.path.exists(CLIENT if mode == "gateway" else SERVER):
        sys.exit("Thư mục dữ liệu thuộc chế độ kia. Dùng thư mục khác hoặc sửa WG_MODE.")
    # Process 1 of a container ignores the signal otherwise, and is killed after a delay.
    signal.signal(signal.SIGTERM, end)
    log.info("Chế độ %s", mode)
    try:
        run_gateway() if mode == "gateway" else run_client()
    except (ApiError, WgError, ValueError) as exc:
        sys.exit("LỖI: %s" % exc)


if __name__ == "__main__":
    main()
