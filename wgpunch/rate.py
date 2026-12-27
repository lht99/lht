"""How often one address may call. Enough for a household of machines, too little to keep the gateway busy."""
import threading
import time

from .server_common import Refused

WINDOW = 60
MOST = {"all": 600, "login": 30, "install": 20}
ADDRESSES = 50000  # Remembered at once; more only come from an attack with very many addresses.


class Rate:
    def __init__(self):
        self.lock, self.calls, self.started = threading.Lock(), {}, 0

    def count(self, kind, address):
        with self.lock:
            now = time.monotonic()
            if now - self.started > WINDOW or len(self.calls) > ADDRESSES:
                self.calls, self.started = {}, now
            key = kind, address
            self.calls[key] = self.calls.get(key, 0) + 1
            if self.calls[key] > MOST[kind]:
                raise Refused(429, "Gọi quá nhiều lần, thử lại sau một phút")
