"""One-time codes of authenticator apps (RFC 6238: SHA-1, 6 digits, 30 seconds)."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

STEP = 30


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii")


def code(secret, step):
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    start = digest[-1] & 15
    return "%06d" % ((struct.unpack(">I", digest[start:start + 4])[0] & 0x7FFFFFFF) % 10 ** 6)


def matching_step(secret, text, last=0, now=None):
    """The time step of a right code, else None. A step up to `last` was used already and never counts again."""
    text = "".join(text.split()) if isinstance(text, str) else ""
    current, found = int(time.time() if now is None else now) // STEP, None
    for step in (current - 1, current, current + 1):  # Clocks differ a little.
        if hmac.compare_digest(code(secret, step).encode(), text.encode("utf-8")) and step > last:
            found = step
    return found


def uri(secret, user, host):
    return "otpauth://totp/%s?secret=%s&issuer=LHTunnel" % (quote("LHTunnel:%s@%s" % (user, host), safe=":@"), secret)
