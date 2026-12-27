"""Started by the scheduled task as SYSTEM: gateway (the punch server) or client with its page on this computer."""
import argparse
import logging
import os
from pathlib import Path
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]

import keep
import wg_forward
import win
from wgpunch import backup, files, gateway
from wgpunch.http import ApiError, public_ip
from wgpunch.server import serve
from wgpunch.web import new_setup_code
from wgpunch.wg import WgError, WireGuard

log = logging.getLogger("service")
LIMIT, KEPT, NAME, NETWORK, UDP = 2 * 1024 * 1024, 3, "lht", "10.88.88.0/24", 51888


class Log:
    """Text output into a file that never grows without end."""
    encoding = "utf-8"

    def __init__(self, path):
        self.path, self.lock = path, threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = path.open("a", encoding="utf-8", buffering=1)

    def write(self, text):
        with self.lock:
            if self.file.tell() > LIMIT:
                self.file.close()
                for number in range(KEPT - 1, 0, -1):
                    old = self.path.with_suffix(".%d.log" % number)
                    if old.exists():
                        os.replace(old, self.path.with_suffix(".%d.log" % (number + 1)))
                os.replace(self.path, self.path.with_suffix(".1.log"))
                self.file = self.path.open("a", encoding="utf-8", buffering=1)
            self.file.write(text)
        return len(text)

    def flush(self):
        with self.lock:
            self.file.flush()


class Store:
    """The .conf file of the gateway, encrypted for SYSTEM."""

    def __init__(self, path):
        self.path = path

    def read(self):
        return keep.read_tunnel(self.path)

    def write(self, text):
        keep.write_tunnel(self.path, text)


def share(name, network):
    """For ever: forwarding and NAT, which other programs may change."""
    last = None
    while True:
        try:
            wg_forward.ensure(name, network)
            now = wg_forward.status(name, network)
        except (OSError, ValueError) as exc:
            now = False, str(exc)
        if now != last:
            log.info("Chia sẻ Internet: đã bật (NAT %s)", network) if now[0] else log.error("CHƯA chia sẻ được Internet (NAT): %s", now[1] or "không rõ lý do")
            last = now
        time.sleep(30)


def run_gateway(state, setup):
    path, config_path = state / "wireguard" / (NAME + ".conf"), state / "server.json"
    if not config_path.exists():
        if NAME in win.running() or win.service_exists(NAME):
            raise WgError("Máy này đã có tunnel %s. Hãy xóa nó trong ứng dụng WireGuard rồi cài lại." % NAME)
        config, conf, _ = gateway.create(setup.get("domain"), "%s:%d" % (public_ip(), UDP), WireGuard(NAME), NETWORK)
        keep.write_tunnel(path, conf)
        files.save(config_path, config)
    config = files.load(config_path)
    if not config.get("admin_password"):  # Only its hash is kept, so there is a new one at every start.
        code = new_setup_code(config)
        files.save(config_path, config)
        (state / "first-code.txt").write_text(code, encoding="ascii")
        print("Tạo mật khẩu quản trị tại: %s/#ma=%s" % (config["url"], code), flush=True)
    name, network = config["interface"], gateway.network_of(keep.read_tunnel(path))

    def bring_up():
        for action in ("down", "up"):
            problem = win.quick(action, path)
            if problem:
                raise WgError(problem)
    backup.finish(str(config_path), config, lambda old: keep.write_tunnel(path, old), bring_up)
    if name not in win.running():
        reason = win.quick("up", path)
        if reason:
            raise WgError(reason)
    win.allow(name, WireGuard(name).listen_port(), str(network))
    threading.Thread(target=share, args=(name, network), daemon=True).start()
    serve(str(config_path), Store(path))


def main():
    options = argparse.ArgumentParser()
    options.add_argument("--port", type=int, default=44360)
    options.add_argument("--state", type=Path, default=Path(os.environ["ProgramData"]) / "LHT")
    options = options.parse_args()
    state, port = options.state, options.port
    sys.stdout = sys.stderr = Log(state / "logs" / "agent.log")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    if win.one_per_name("lht-service") is None:
        raise SystemExit("Chương trình đang chạy rồi.")
    setup = files.load(str(state / "setup.json"), {"mode": "gateway"})
    client = (state / "client.json").exists() or (not (state / "server.json").exists() and setup.get("mode") == "client")
    log.info("Khởi động, chế độ %s", "client" if client else "gateway")
    try:
        if client:
            import client_app
            client_app.run(state, setup, port)
        else:
            run_gateway(state, setup)
    except (ApiError, WgError, ValueError, OSError) as exc:
        log.exception("Dừng vì lỗi: %s", exc)
        raise SystemExit(1)  # The task starts it again after a minute.


if __name__ == "__main__":
    main()
