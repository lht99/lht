"""Secrets of this computer, encrypted with DPAPI by the account that runs the agent (SYSTEM).

A copy of the data folder is useless on another computer or for another account. This does not stop an
administrator of this very computer, who can become SYSTEM.

WireGuard reads a tunnel file whose name ends in .conf.dpapi in the same form: encrypted as SYSTEM with
the tunnel name as its description. The rest of the program keeps using the name without .dpapi.
"""
import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import tempfile

MARK, HIDDEN = 'dpapi:', 1  # CRYPTPROTECT_UI_FORBIDDEN
FOREIGN = 'Khóa này được mã hóa trên máy khác hoặc bằng tài khoản khác nên không dùng được ở đây. Hãy cài lại bằng gói mới.'


class Foreign(ValueError):
    pass


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_char))]


def _call(name, data, *middle):
    crypt, kernel = ctypes.WinDLL('crypt32', use_last_error=True), ctypes.WinDLL('kernel32')
    kernel.LocalFree.argtypes, kernel.LocalFree.restype = [ctypes.c_void_p], ctypes.c_void_p
    given, got = Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char))), Blob()
    if not getattr(crypt, name)(ctypes.byref(given), *middle, None, None, None, HIDDEN, ctypes.byref(got)):
        raise Foreign(FOREIGN) if name == 'CryptUnprotectData' else OSError(ctypes.get_last_error(), name)
    try:
        return ctypes.string_at(got.data, got.size)
    finally:
        kernel.LocalFree(ctypes.cast(got.data, ctypes.c_void_p))


def encrypt(data, description):
    return _call('CryptProtectData', data, ctypes.c_wchar_p(description))


def decrypt(data):
    return _call('CryptUnprotectData', data, None)


def seal(text):
    return MARK + base64.b64encode(encrypt(text.encode(), 'LHTunnel')).decode()


def unseal(text):
    return decrypt(base64.b64decode(text[len(MARK):])).decode() if text.startswith(MARK) else text


def pack(data):
    return {'sealed': seal(json.dumps(data))}


def unpack(data):
    return json.loads(unseal(data['sealed'])) if 'sealed' in data else data


# --- Tunnel files. `path` is always <folder>/<name>.conf.

def sealed(path):
    return path.with_name(path.name + '.dpapi')


def plain_wanted(path):
    """WireGuard on this computer could not start the encrypted file, see win.quick."""
    return path.with_suffix('.plain').exists()


def on_disk(path):
    """The file that WireGuard is told to read."""
    return sealed(path) if sealed(path).exists() else path


def read_tunnel(path):
    path = on_disk(path)
    return (decrypt(path.read_bytes()) if path.suffix == '.dpapi' else path.read_bytes()).decode().replace('\r\n', '\n')


def write_tunnel(path, content):
    if plain_wanted(path):
        return write_file(path, content.encode())
    write_file(sealed(path), encrypt(content.encode(), path.stem))
    path.unlink(missing_ok=True)


def to_plain(path):
    content = read_tunnel(path)
    path.with_suffix('.plain').touch()
    write_file(path, content.encode())
    sealed(path).unlink(missing_ok=True)


def write_file(path, content):
    path.parent.mkdir(exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.new')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    except BaseException:
        os.unlink(name)
        raise
