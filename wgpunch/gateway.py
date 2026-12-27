"""First configuration of a gateway, the same for Linux and Windows."""
import re
from ipaddress import IPv4Network

from .web import new_setup_code

DOMAIN = r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+"


def create(domain, endpoint, wg, network="10.88.88.0/24", http=3344):
    """(server.json, the .conf file, the code that lets the owner choose the password on the page)"""
    if not re.fullmatch(DOMAIN, domain or ""):
        raise ValueError("Tên miền không hợp lệ: %r" % domain)
    network, (private, public) = IPv4Network(network), wg.new_keys()
    conf = "[Interface]\nPrivateKey = %s\nAddress = %s/%d\nListenPort = %s\nMTU = 1420\n" % (
        private, network[1], network.prefixlen, endpoint.rpartition(":")[2])
    config = {"url": "https://" + domain, "endpoint": endpoint, "interface": wg.interface, "public_key": public,
              "listen": "127.0.0.1", "port": http, "trusted_proxies": ["127.0.0.1"], "clients": {}}
    return config, conf, new_setup_code(config)


def network_of(conf):
    address = re.search(r"(?m)^\s*Address\s*=\s*([0-9.]+/[0-9]+)", conf).group(1)
    return IPv4Network(address, strict=False)
