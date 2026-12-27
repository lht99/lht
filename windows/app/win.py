"""Tunnel services of the official WireGuard program, and Windows Firewall. Taken from wg-suite."""
import ctypes
import os
from pathlib import Path
import re
import subprocess
import time

import keep
import win_adapters

WIREGUARD = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'WireGuard'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
_run = subprocess.run


def native(command, **options):
    options.setdefault('creationflags', NO_WINDOW)
    return _run([str(c) for c in command], **options)


def text_of(command, timeout=30):
    return native(command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout)


def running():
    return text_of([WIREGUARD / 'wg.exe', 'show', 'interfaces']).stdout.split()


def service(name):
    return 'WireGuardTunnel$' + name


def service_exists(name):
    return text_of(['sc.exe', 'query', service(name)]).returncode == 0


def stopped(name):
    """Not merely slow to start."""
    shown = text_of(['sc.exe', 'query', service(name)])
    return shown.returncode != 0 or bool(re.search(r':\s+1\s', shown.stdout))


def wait_for(test, seconds=25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.5)
    return False


def quick(action, path):
    """'' or the reason why the tunnel service did not start or stop."""
    path = Path(path)
    name, program = path.stem, WIREGUARD / 'wireguard.exe'
    if action == 'down':
        text_of([program, '/uninstalltunnelservice', name])
        return '' if wait_for(lambda: name not in running() and not service_exists(name)) else 'Dịch vụ tunnel không dừng'
    existed = service_exists(name)
    if existed:  # Stopped by hand, or still starting after a reboot.
        text_of(['sc.exe', 'start', service(name)])
    else:
        result = text_of([program, '/installtunnelservice', keep.on_disk(path)])
        if result.returncode:
            return (result.stderr or result.stdout).strip() or 'WireGuard từ chối cấu hình'
    if wait_for(lambda: name in running() and win_adapters.addresses().get(name)):
        port = re.search(r'^ListenPort = (\d+)$', keep.read_tunnel(path), re.M)
        if port:
            open_port(name, port[1])
        return ''
    if keep.on_disk(path) != path and stopped(name):  # A tunnel that runs matters more than an encrypted file.
        keep.to_plain(path)
        text_of([program, '/uninstalltunnelservice', name])
        wait_for(lambda: not service_exists(name))
        print('WireGuard không chạy được với cấu hình đã mã hóa của %s, dùng file thường.' % name, flush=True)
        return quick(action, path)
    if not existed:
        text_of([program, '/uninstalltunnelservice', name])
    return 'Dịch vụ tunnel không khởi động. Mở WireGuard để xem log'


def rules(name, port=0, network=''):
    """Rules of Windows Firewall for one tunnel: {name of the rule: its conditions}.

    The port lets devices start a handshake from outside. The network lets them reach this computer inside the tunnel."""
    found = {}
    if port:
        found['LHTunnel ' + name] = ['protocol=UDP', 'localport=%d' % int(port)]
    if network:
        found['LHTunnel %s VPN' % name] = ['protocol=any', 'remoteip=%s' % network]
    return found


def rule_command(rule, conditions):
    return ['netsh', 'advfirewall', 'firewall', 'add', 'rule', 'name=' + rule, 'dir=in', 'action=allow', 'profile=any'] + conditions


def allow(name, port=0, network=''):
    """Put these rules in place, each one instead of its earlier version. Says what happened."""
    done = True
    for rule, conditions in rules(name, port, network).items():
        what = 'port UDP %s' % port if 'protocol=UDP' in conditions else 'dải IP VPN %s' % network
        text_of(['netsh', 'advfirewall', 'firewall', 'delete', 'rule', 'name=' + rule])
        result = text_of(rule_command(rule, conditions))
        if result.returncode:
            done = False
            print('LỖI: không mở được %s trong Windows Firewall cho %s: %s' % (what, name, ' '.join((result.stdout + result.stderr).split())[:200]), flush=True)
        else:
            print('THÀNH CÔNG: đã mở %s trong Windows Firewall cho %s' % (what, name), flush=True)
    return done


def open_port(name, port):
    """Windows Firewall: WireGuard packets from outside to this port. Its own rule is replaced."""
    return allow(name, port)


def one_per_name(name):
    """A handle while no other program on this computer has the name, else None."""
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, True, 'Global\\' + name)
    if handle and ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
        return handle
    if handle:
        kernel.CloseHandle(ctypes.c_void_p(handle))
    return None
