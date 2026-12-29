"""The few `wg` commands that are needed. Never reads the server's private key."""
import os
import shutil
import subprocess


class WgError(Exception):
    pass


def program():
    found = shutil.which("wg")
    if not found and os.name == "nt":
        found = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "WireGuard", "wg.exe")
    return found or "wg"


class WireGuard:
    def __init__(self, interface):
        self.interface = interface

    def run(self, *args, **options):
        try:
            if os.name == "nt":
                options["creationflags"] = subprocess.CREATE_NO_WINDOW
            return subprocess.run([program()] + list(args), check=True, timeout=10, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, universal_newlines=True, **options).stdout.strip()
        except subprocess.CalledProcessError as exc:
            raise WgError((exc.stderr or "").strip() or str(exc))
        except (OSError, subprocess.SubprocessError) as exc:
            raise WgError(str(exc))

    def _field(self, field, key):
        for line in self.run("show", self.interface, field).splitlines():
            row = line.split()
            if row and row[0] == key:
                return row[1:]
        return None

    def peer(self, key):
        """(Unix time of the last handshake or 0, bytes received), None when the peer does not exist."""
        handshake, transfer = self._field("latest-handshakes", key), self._field("transfer", key)
        return (int(handshake[0]), int(transfer[0])) if handshake and transfer else None

    def new_keys(self):
        private = self.run("genkey")
        return private, self.run("pubkey", input=private + "\n")

    def public_key(self):
        return self.run("show", self.interface, "public-key")

    def listen_port(self):
        return int(self.run("show", self.interface, "listen-port"))

    def set_listen_port(self, port):
        self.run("set", self.interface, "listen-port", str(port))

    def fwmark(self):
        value = self.run("show", self.interface, "fwmark")
        return 0 if value == "off" else int(value, 0)

    def set_endpoint(self, key, endpoint):
        self.run("set", self.interface, "peer", key, "endpoint", endpoint)

    def send_now(self, key, keepalive):
        """Turning the keepalive off and on makes WireGuard send at once, from its own UDP port.

        Without a session that packet is a handshake, which is what opens the NAT."""
        self.send_each([key], keepalive)

    def send_each(self, keys, keepalive):
        """The same for several peers, in one go."""
        for value in ("0", str(keepalive)):
            self.run("set", self.interface, *[word for key in keys for word in ("peer", key, "persistent-keepalive", value)])
