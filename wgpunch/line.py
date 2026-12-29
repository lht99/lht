"""Pings from a client: whether the gateway answers inside the tunnel, and whether the Internet does through it.

WireGuard itself only shows after minutes that nothing comes back. Many machines do not answer pings, so silence means
something only from an address that has answered before.
"""
import logging
import time

from .awake import ping
from .wg import WgError

log = logging.getLogger("line")
ROUND_SECONDS = 3
MISSES = 4                         # In a row, about 12 seconds.
INTERNET = ("1.1.1.1", "8.8.8.8")  # Out only when neither answers.
INTERNET_ROUNDS = 5                # While it works it is asked less often.


class Line:
    def __init__(self, agent, ask=ping):
        self.agent, self.ping = agent, ask
        self.reset()

    def reset(self):
        """Nothing is known about a new connection."""
        self.lost, self.internet = False, None  # internet: None while it has never answered.
        self.answers, self.missed, self.received, self.without, self.turn = False, 0, None, 0, 0

    def look(self):
        """One round, all addresses at the same time."""
        config = self.agent.config
        gateway, full = config["server_address"], config["settings"]["internet"]
        outside = INTERNET if full and (self.without or self.turn % INTERNET_ROUNDS == 0) else ()
        self.turn += 1
        if not full:
            self.internet, self.without = None, 0
        found = self.ping({gateway, *outside})
        self.gateway(gateway in found)
        if outside and gateway in found:  # Else the tunnel is the trouble.
            self.outside(bool(found & set(outside)))

    def gateway(self, answered):
        if answered:
            if self.lost:
                log.info("Gateway trả lời lại")
            self.answers, self.lost, self.missed, self.received = True, False, 0, None
            return
        if not self.answers:
            return
        received = (self.agent.wg.peer(self.agent.key) or (0, 0))[1]
        # A full line may lose pings, but then other packets arrive.
        self.missed = 0 if self.received is not None and received > self.received else self.missed + 1
        self.received = received
        if self.missed >= MISSES and not self.lost:
            self.lost = True
            log.warning("Gateway không trả lời, đang nối lại")
            self.agent.wake.set()

    def outside(self, answered):
        if answered:
            if self.internet is False:
                log.info("Đã ra được Internet qua gateway")
            self.internet, self.without = True, 0
        elif self.internet is not None:
            self.without += 1
            if self.without == MISSES:
                self.internet = False
                log.warning("Gateway trả lời nhưng không ra được Internet qua gateway")

    def run(self):
        while True:
            start = time.monotonic()
            try:
                if self.agent.paused or self.agent.removed:
                    self.reset()
                else:
                    self.look()
            except PermissionError:
                self.reset()
                log.warning("Không có quyền ping (thiếu NET_RAW), chỉ theo dõi bằng WireGuard")
                return
            except (WgError, OSError) as exc:  # The tunnel is just being started again.
                log.debug("%s", exc)
            except Exception:
                log.exception("Lỗi khi ping")
            time.sleep(max(0.5, start + ROUND_SECONDS - time.monotonic()))
