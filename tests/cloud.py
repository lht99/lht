"""Stands in for Cloudflare and cloudflared in netns.sh. The Unix socket joins two network namespaces.

front ADDRESS CERT KEY SOCKET   HTTPS for visitors; adds CF-Connecting-IP
back SOCKET PORT                delivers to 127.0.0.1:PORT, as cloudflared does
"""
import os
import socket
import ssl
import sys
import threading


def copy(source, target):
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            target.sendall(data)
    except OSError:
        pass
    finally:
        for sock in (source, target):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def front(connection, visitor, context, path):
    with context.wrap_socket(connection, server_side=True) as visitor_side, socket.socket(socket.AF_UNIX) as inside:
        data = b""
        while b"\r\n\r\n" not in data:
            part = visitor_side.recv(65536)
            if not part:
                return
            data += part
        head, body = data.split(b"\r\n\r\n", 1)
        lines = [line for line in head.split(b"\r\n") if not line.lower().startswith((b"cf-connecting-ip:", b"connection:"))]
        length = next((int(line.split(b":")[1]) for line in lines if line.lower().startswith(b"content-length:")), 0)
        while len(body) < length:
            body += visitor_side.recv(65536)
        inside.connect(path)
        inside.sendall(b"\r\n".join(lines + [b"CF-Connecting-IP: " + visitor.encode(), b"Connection: close"]) + b"\r\n\r\n" + body)
        copy(inside, visitor_side)


def back(connection, port):
    with connection, socket.create_connection(("127.0.0.1", port)) as server:
        threading.Thread(target=copy, args=(connection, server), daemon=True).start()
        copy(server, connection)


def quietly(work, *args):
    try:
        work(*args)
    except OSError as exc:
        print(exc, file=sys.stderr, flush=True)


if sys.argv[1] == "front":
    address, cert, key, path = sys.argv[2:]
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    listener = socket.create_server((address, 443))
    while True:
        connection, (visitor, _) = listener.accept()
        threading.Thread(target=quietly, args=(front, connection, visitor, context, path), daemon=True).start()
else:
    path, port = sys.argv[2], int(sys.argv[3])
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(path)
    os.chmod(path, 0o666)
    listener.listen(16)
    while True:
        threading.Thread(target=quietly, args=(back, listener.accept()[0], port), daemon=True).start()
