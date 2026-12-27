"""HTTPS client that always uses IPv4 and stays outside a WireGuard tunnel that carries everything."""
import http.client
import json
import os
import re
import socket
import ssl
import struct
from urllib.parse import urlsplit


class ApiError(Exception):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


def outside(sock, mark):
    """Linux: packets with WireGuard's own mark skip the tunnel. Windows: mark is the index of the network card."""
    if mark and os.name == "nt":
        sock.setsockopt(socket.IPPROTO_IP, 31, struct.pack("!I", mark))  # IP_UNICAST_IF
    elif mark and hasattr(socket, "SO_MARK"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_MARK, mark)


KNOWN = {}  # host -> addresses that worked. Names may only be answered through the tunnel that is down.


def dial(host, port, timeout, mark):
    for address in KNOWN.get(host, ()):
        try:
            return connect([(address, port)], timeout, mark)
        except OSError:
            pass
    found = [row[4] for row in socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)]
    sock = connect(found, timeout, mark)
    KNOWN[host] = [address[0] for address in found]
    return sock


def connect(addresses, timeout, mark):
    error = None
    for address in addresses:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            outside(sock, mark)
            sock.settimeout(timeout)
            sock.connect(address)
            return sock
        except OSError as exc:
            sock.close()
            error = exc
    raise error or OSError("no IPv4 address")


def local_ip(mark=0, host="1.1.1.1"):
    """Address of this machine on its current network, None when offline. Sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            outside(sock, mark)
            sock.connect((host, 53))
            return sock.getsockname()[0]
        except OSError:
            return None


class Api:
    def __init__(self, url, token, mark=lambda: 0):
        parts = urlsplit(url)
        if parts.scheme != "https" and parts.hostname not in ("127.0.0.1", "localhost"):
            raise ValueError("url must start with https://")
        self.secure, self.host = parts.scheme == "https", parts.hostname
        self.port = parts.port or (443 if self.secure else 80)
        self.token, self.mark = token, mark
        self.context = ssl.create_default_context() if self.secure else None

    def fetch(self, method, path, body=None, timeout=15):
        # Cloudflare's Browser Integrity Check refuses the default agent of Python.
        send = {"User-Agent": "wgpunch/1.0", "Content-Type": "application/json", "Connection": "close"}
        if self.token:
            send["Authorization"] = "Bearer " + self.token
        connection = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            sock = dial(self.host, self.port, 10, self.mark())
            connection.sock = sock
            if self.secure:
                connection.default_port = 443  # Keeps ":443" out of the Host header.
                connection.sock = self.context.wrap_socket(sock, server_hostname=self.host)
            connection.sock.settimeout(timeout)
            connection.request(method, path, None if body is None else json.dumps(body).encode("utf-8"), send)
            response = connection.getresponse()
            return response.status, response.read(1024 * 1024)
        except (OSError, http.client.HTTPException) as exc:
            raise ApiError("không nối được tới %s: %s" % (self.host, exc))
        finally:
            connection.close()

    def request(self, method, path, body=None, timeout=15):
        status, raw = self.fetch(method, path, body, timeout)
        try:
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            raise ApiError("HTTP %d, phản hồi không phải của server punch (tunnel tắt, hoặc bị Cloudflare chặn?)" % status)
        if status != 200:
            raise ApiError("HTTP %d: %s" % (status, data.get("error")), status)
        return data


def public_ip(mark=0):
    _, raw = Api("https://www.cloudflare.com", None, lambda: mark).fetch("GET", "/cdn-cgi/trace")
    found = re.search(rb"(?m)^ip=([0-9.]+)$", raw)
    if not found:
        raise ApiError("không đọc được IP public")
    return found.group(1).decode()
