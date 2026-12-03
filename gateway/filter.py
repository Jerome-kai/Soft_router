"""LAN DNS forwarder. Every upstream socket is pinned to the Astrill interface."""
import datetime
import ipaddress
import json
import os
import signal
import socket
import socketserver
import subprocess
import threading
import time
from pathlib import Path

import dns.flags
import dns.message
import dns.name
import dns.rdatatype
import dns.opcode
import dns.query
import dns.rcode

from settings import DATA, RUNTIME, PROTECTION, SECURE_DNS, atomic, read_json

BLOCKLIST = Path("/usr/share/astrill/adaway.hosts")
PORT = 5354


def domains(path):
    entries = set()
    for line in path.read_text().splitlines():
        parts = line.partition("#")[0].split()
        if len(parts) == 2 and parts[0] in {"0.0.0.0", "127.0.0.1"} and "." in parts[1]:
            entries.add(parts[1].lower().rstrip("."))
    if not entries:
        raise ValueError("Empty hosts list")
    return entries


def matches(name, domains):
    labels = name.rstrip(".").lower().split(".")
    return any(".".join(labels[i:]) in domains for i in range(len(labels)))


def internal_address(address):
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not ip.is_global or ip.is_multicast


class Policy:
    def __init__(self, blocked):
        self.blocked = blocked
        self.allowed = set()
        self.until = 0
        self.lock = threading.Lock()
        saved = read_json(RUNTIME / "count", {})
        self.day = saved.get("day")
        self.count = saved.get("count", 0)
        self.last_saved = None
        self.reload()

    def reload(self):
        allowed = set(read_json(DATA / "allow", []))
        until = read_json(RUNTIME / "pause", 0)
        protection = read_json(DATA / "protection", PROTECTION)
        with self.lock:
            self.allowed, self.until = allowed, until
            self.denied = set(protection["denied"])
            self.rebind, self.quad9 = protection["rebind"], protection["quad9"]

    def blocks_name(self, name):
        return matches(name, self.denied) or (
            time.monotonic() >= self.until and matches(name, self.blocked) and not matches(name, self.allowed)
        )

    def rejects(self, name):
        with self.lock:
            if not self.blocks_name(name):
                return False
            self.rollover()
            self.count += 1
            return True

    def rejects_reply(self, query_name, reply):
        with self.lock:
            inspect_addresses = self.rebind and not matches(query_name, self.allowed)
            # Inspect aliases and service bindings as well as ordinary address answers.
            for section in (reply.answer, reply.additional):
                for rrset in section:
                    for record in rrset:
                        target = getattr(record, "target", None)
                        if isinstance(target, dns.name.Name) and self.blocks_name(target.to_text()):
                            self.rollover()
                            self.count += 1
                            return True
                        if inspect_addresses:
                            addresses = []
                            if rrset.rdtype in (dns.rdatatype.A, dns.rdatatype.AAAA):
                                addresses.append(record.address)
                            if rrset.rdtype in (dns.rdatatype.HTTPS, dns.rdatatype.SVCB):
                                for param in record.params.values():
                                    addresses.extend(getattr(param, "addresses", ()))
                            if any(internal_address(ip) for ip in addresses):
                                self.rollover()
                                self.count += 1
                                return True
            return False

    def rollover(self):
        day = datetime.date.today().isoformat()
        if day != self.day:
            self.day, self.count = day, 0

    def flush(self):
        with self.lock:
            self.rollover()
            value = (self.day, self.count)
            if value != self.last_saved:
                atomic(RUNTIME / "count", json.dumps(dict(day=self.day, count=self.count)))
                self.last_saved = value


def upstream(query, ip, tcp):
    kind = socket.SOCK_STREAM if tcp else socket.SOCK_DGRAM
    with socket.socket(socket.AF_INET, kind) as sock:
        # Bind before connecting or sending. A missing tunnel or route is a DNS failure.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"astrill\0")
        sock.settimeout(2.0)
        if tcp:
            sock.connect((ip, 53))
            sock.setblocking(False)
            return dns.query.tcp(query, ip, timeout=2.0, sock=sock)
        sock.setblocking(False)
        return dns.query.udp(query, ip, timeout=2.0, sock=sock, ignore_unexpected=True)


def answer(packet, tcp, policy, servers):
    try:
        query = dns.message.from_wire(packet)
        if query.flags & dns.flags.QR or query.opcode() != dns.opcode.QUERY or len(query.question) != 1:
            return None
        reply = dns.message.make_response(query, recursion_available=True)
    except (dns.exception.DNSException, ValueError):
        return None
    if policy.rejects(query.question[0].name.to_text()):
        reply.set_rcode(dns.rcode.NXDOMAIN)
    else:
        reply.set_rcode(dns.rcode.SERVFAIL)
        for server in (SECURE_DNS if policy.quad9 else servers):
            try:
                forwarded = upstream(query, server, tcp)
                if policy.rejects_reply(query.question[0].name.to_text(), forwarded):
                    reply.set_rcode(dns.rcode.REFUSED)
                    break
                limit = 65535 if tcp else max(512, min(query.payload, 65507))
                try:
                    return forwarded.to_wire(max_size=limit)
                except dns.exception.TooBig:
                    reply.set_rcode(forwarded.rcode())
                    reply.flags |= dns.flags.TC
                    break
            except (OSError, dns.exception.DNSException, EOFError):
                continue
    return reply.to_wire()


class UDPHandler(socketserver.BaseRequestHandler):
    def handle(self):
        packet, sock = self.request
        result = answer(packet, False, self.server.policy, self.server.upstreams)
        if result:
            sock.sendto(result, self.client_address)


class TCPHandler(socketserver.StreamRequestHandler):
    timeout = 5

    def handle(self):
        for _ in range(64):
            length = self.rfile.read(2)
            if len(length) != 2:
                return
            size = int.from_bytes(length, "big")
            packet = self.rfile.read(size)
            if len(packet) != size:
                return
            result = answer(packet, True, self.server.policy, self.server.upstreams)
            if not result:
                return
            self.wfile.write(len(result).to_bytes(2, "big") + result)


class Workers(socketserver.ThreadingMixIn):
    daemon_threads = True

    def process_request(self, request, client_address):
        if self.slots.acquire(blocking=False):
            try:
                super().process_request(request, client_address)
            except BaseException:
                self.slots.release()
                raise
        else:
            self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # A malformed / interrupted DNS request needs no per-client query log.
        pass


class UDPServer(Workers, socketserver.UDPServer):
    max_packet_size = 65535


class TCPServer(Workers, socketserver.TCPServer):
    allow_reuse_address = True


def uci(option):
    return subprocess.check_output(["uci", "-q", "get", option], text=True).strip()


def serve():
    RUNTIME.mkdir(mode=0o700, exist_ok=True)
    policy = Policy(domains(BLOCKLIST))
    lan = str(ipaddress.ip_interface(uci("network.lan.ipaddr")).ip)
    servers = [str(ipaddress.IPv4Address(s)) for s in uci("network.astrill.filter_dns").split(",")]
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    with UDPServer((lan, PORT), UDPHandler) as udp, TCPServer((lan, PORT), TCPHandler) as tcp:
        slots = threading.BoundedSemaphore(64)
        for service in (udp, tcp):
            service.policy, service.upstreams, service.slots = policy, servers, slots
            threading.Thread(target=service.serve_forever, daemon=True).start()
        atomic(RUNTIME / "pid", str(os.getpid()))
        try:
            while not stop.wait(2):
                policy.reload()
                policy.flush()
        finally:
            (RUNTIME / "pid").unlink(missing_ok=True)
            policy.flush()
            udp.shutdown()
            tcp.shutdown()


if __name__ == "__main__":
    serve()
