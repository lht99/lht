"""Send WireGuard packets to an endpoint until the other side is heard."""
import logging
import threading
import time

from .wg import WgError

log = logging.getLogger("punch")

ATTEMPTS, ATTEMPT_SECONDS = 8, 2
SESSION_SECONDS = 180  # WireGuard drops a session at this age.


class Puncher:
    def __init__(self, wg, keepalive=25, pause=time.sleep):
        self.wg, self.keepalive, self.pause = wg, keepalive, pause
        self.lock, self.targets = threading.Lock(), {}

    def start(self, name, key, endpoint, attempts=ATTEMPTS):
        """Punch in the background; a running worker for this peer picks up the new endpoint."""
        with self.lock:
            running = key in self.targets
            self.targets[key] = endpoint
        if not running:
            threading.Thread(target=self._work, args=(name, key, attempts), daemon=True).start()

    def _work(self, name, key, attempts):
        try:
            self.punch(name, key, lambda: self.targets[key], attempts)
        except WgError as exc:
            log.error("%s: lệnh wg lỗi: %s", name, exc)
        finally:
            with self.lock:
                self.targets.pop(key, None)

    def punch(self, name, key, target, attempts=ATTEMPTS):
        """target() gives the endpoint, or None to keep the one WireGuard has."""
        before = self.wg.peer(key)
        if before is None:
            log.error("%s: public key %s… chưa có trong interface %s", name, key[:8], self.wg.interface)
            return False
        used = None
        for _ in range(attempts):
            if self.wg.peer(key) is None:  # Removed meanwhile; `wg set` would create it again.
                return False
            endpoint = target()
            if endpoint and endpoint != used:  # Once only: WireGuard may learn a better port by itself.
                log.info("%s: punch tới %s", name, endpoint)
                self.wg.set_endpoint(key, endpoint)
                used = endpoint
            self.wg.send_now(key, self.keepalive)
            self.pause(ATTEMPT_SECONDS)
            handshake, received = self.wg.peer(key) or before
            # A session that is still alive answers without a new handshake.
            alive = time.time() - handshake < SESSION_SECONDS and received > before[1]
            if handshake != before[0] or alive:
                log.info("%s: đã kết nối", name)
                return True
        log.warning("%s: chưa kết nối được", name)
        return False
