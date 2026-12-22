#!/usr/bin/env python3
# Author: workb  date: 2026-12-22
# Local HTTP proxy (CONNECT + absolute-form GET) that forwards to an upstream
# SOCKS5 proxy. Needed because the opencode/Bun fetch in the Arcode engine only
# accepts http(s) proxy env vars, not socks5://.
#
# Default layout:
#   127.0.0.1:18081 -> socks5 127.0.0.1:9150  (Tor)
#   127.0.0.1:18082 -> socks5 127.0.0.1:40000 (Cloudflare WARP local proxy)
import argparse
import select
import socket
import socketserver
import struct
import sys
import threading

BUFSIZE = 65536


def recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("short read")
        buf += chunk
    return buf


def socks5_connect(proxy_host, proxy_port, dst_host, dst_port, timeout=30):
    s = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
    s.sendall(b"\x05\x01\x00")
    if recv_exact(s, 2) != b"\x05\x00":
        s.close()
        raise ConnectionError("socks5 greeting rejected")
    host_b = dst_host.encode("idna") if any(ord(c) > 127 for c in dst_host) else dst_host.encode()
    req = b"\x05\x01\x00\x03" + bytes([len(host_b)]) + host_b + struct.pack(">H", dst_port)
    s.sendall(req)
    head = recv_exact(s, 4)
    if head[0] != 5 or head[1] != 0:
        s.close()
        raise ConnectionError("socks5 connect failed: %r" % (head,))
    atyp = head[3]
    if atyp == 1:
        recv_exact(s, 4)
    elif atyp == 3:
        ln = recv_exact(s, 1)[0]
        recv_exact(s, ln)
    elif atyp == 4:
        recv_exact(s, 16)
    else:
        s.close()
        raise ConnectionError("socks5 bad atyp")
    recv_exact(s, 2)
    return s


def pump(a, b):
    try:
        while True:
            r, _, _ = select.select([a, b], [], [], 300)
            if not r:
                continue
            for src in r:
                dst = b if src is a else a
                data = src.recv(BUFSIZE)
                if not data:
                    return
                dst.sendall(data)
    except OSError:
        return


class Handler(socketserver.BaseRequestHandler):
    upstream = ("127.0.0.1", 9150)

    def handle(self):
        cli = self.request
        try:
            cli.settimeout(60)
            head = b""
            while b"\r\n\r\n" not in head and len(head) < 65536:
                chunk = cli.recv(4096)
                if not chunk:
                    return
                head += chunk
            if not head:
                return
            line = head.split(b"\r\n", 1)[0].decode("latin-1")
            parts = line.split()
            if len(parts) < 3:
                cli.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
                return
            method, target, version = parts[0], parts[1], parts[2]
            rest = head.split(b"\r\n", 1)[1] if b"\r\n" in head else b""

            if method.upper() == "CONNECT":
                host, _, port = target.rpartition(":")
                remote = socks5_connect(self.upstream[0], self.upstream[1], host, int(port))
                cli.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                pump(cli, remote)
                remote.close()
                return

            if target.startswith("http://"):
                authority = target[len("http://"):].split("/", 1)[0]
                path = "/" + target[len("http://") + len(authority):].lstrip("/")
                if "/" not in target[len("http://"):]:
                    path = "/"
                host, _, port = authority.partition(":")
                remote = socks5_connect(self.upstream[0], self.upstream[1], host, int(port or 80))
                newline = "%s %s %s" % (method, path, version)
                remote.sendall(newline.encode("latin-1") + b"\r\n" + rest)
                pump(cli, remote)
                remote.close()
                return

            cli.sendall(b"HTTP/1.1 405 Method Not Allowed\r\n\r\n")
        except Exception:
            try:
                cli.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            except OSError:
                pass


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def make_server(listen_host, listen_port, upstream_host, upstream_port):
    handler = type("H", (Handler,), {"upstream": (upstream_host, upstream_port)})
    return Server((listen_host, listen_port), handler)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--tor-listen", type=int, default=18081)
    ap.add_argument("--warp-listen", type=int, default=18082)
    ap.add_argument("--tor-port", type=int, default=9150)
    ap.add_argument("--warp-port", type=int, default=40000)
    args = ap.parse_args()

    servers = [
        make_server(args.host, args.tor_listen, "127.0.0.1", args.tor_port),
        make_server(args.host, args.warp_listen, "127.0.0.1", args.warp_port),
    ]
    print("arcode-egress-bridge: tor %s:%d -> socks5 127.0.0.1:%d ; warp %s:%d -> socks5 127.0.0.1:%d" % (
        args.host, args.tor_listen, args.tor_port, args.host, args.warp_listen, args.warp_port), flush=True)
    for srv in servers[1:]:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    servers[0].serve_forever()


if __name__ == "__main__":
    sys.exit(main())
