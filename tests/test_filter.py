"""Run with python3 -m unittest discover -s tests (requires dnspython)."""
import json
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import dns.message
import dns.rcode
import dns.rrset

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gateway"))
import filter as gateway_dns
from settings import atomic


class FilterTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        paths = patch.multiple(gateway_dns, DATA=self.root, RUNTIME=self.root)
        paths.start()
        self.addCleanup(paths.stop)
        self.policy = gateway_dns.Policy({"ads.example"})
        self.query = dns.message.make_query("img.ads.example", "A").to_wire()

    def query_rcode(self, tcp):
        reply = gateway_dns.answer(self.query, tcp, self.policy, ["192.0.2.1"])
        return dns.message.from_wire(reply).rcode()

    def test_pause_expiry_and_allowlist(self):
        with patch.object(gateway_dns, "upstream", side_effect=OSError) as forward:
            self.assertEqual(self.query_rcode(False), dns.rcode.NXDOMAIN)
            forward.assert_not_called()
            atomic(self.root / "pause", str(time.monotonic() + 600))
            self.policy.reload()
            self.assertEqual(self.query_rcode(False), dns.rcode.SERVFAIL)
            atomic(self.root / "pause", "0")
            atomic(self.root / "allow", '["img.ads.example"]')
            self.policy.reload()
            self.assertEqual(self.query_rcode(True), dns.rcode.SERVFAIL)
            atomic(self.root / "allow", "[]")
            self.policy.reload()
            self.assertEqual(self.query_rcode(True), dns.rcode.NXDOMAIN)
        self.policy.flush()
        self.assertEqual(json.loads((self.root / "count").read_text())["count"], 2)

    def configure(self, denied=(), quad9=False, rebind=True):
        atomic(self.root / "protection", json.dumps(dict(denied=denied, quad9=quad9, rebind=rebind)))
        self.policy.reload()

    def inspect(self, rrtype, value, tcp=False):
        query = dns.message.make_query("service.example", rrtype)
        response = dns.message.make_response(query)
        response.answer.append(dns.rrset.from_text("service.example.", 60, "IN", rrtype, value))
        with patch.object(gateway_dns, "upstream", return_value=response):
            packet = gateway_dns.answer(query.to_wire(), tcp, self.policy, ["192.0.2.1"])
        return dns.message.from_wire(packet)

    def test_inspection_udp_and_tcp(self):
        for transport in (False, True):
            for rrtype, value in (("A", "192.168.77.1"), ("AAAA", "::ffff:127.0.0.1"),
                                  ("HTTPS", '1 . ipv4hint=10.1.2.3'), ("CNAME", "img.ads.example.")):
                with self.subTest(rrtype=rrtype, tcp=transport):
                    response = self.inspect(rrtype, value, transport)
                    self.assertEqual(response.rcode(), dns.rcode.REFUSED)
                    self.assertFalse(response.answer)
            self.assertEqual(self.inspect("A", "1.2.3.4", transport).rcode(), dns.rcode.NOERROR)
            self.assertEqual(self.inspect("URI", '1 2 "https://example.org/"', transport).rcode(), dns.rcode.NOERROR)

    def test_custom_blocks_override_pause_and_exceptions(self):
        atomic(self.root / "pause", str(time.monotonic() + 600))
        atomic(self.root / "allow", '["ads.example", "service.example"]')
        self.configure(denied=["ads.example"])
        self.assertEqual(self.query_rcode(True), dns.rcode.NXDOMAIN)
        self.assertEqual(self.inspect("CNAME", "other.ads.example.").rcode(), dns.rcode.REFUSED)
        self.assertEqual(self.inspect("A", "10.1.2.3").rcode(), dns.rcode.NOERROR)

    def test_threat_resolvers_fail_closed(self):
        self.configure(quad9=True)
        packet = dns.message.make_query("service.example", "A").to_wire()
        with patch.object(gateway_dns, "upstream", side_effect=OSError) as forward:
            reply = gateway_dns.answer(packet, False, self.policy, ["192.0.2.1"])
        self.assertEqual(dns.message.from_wire(reply).rcode(), dns.rcode.SERVFAIL)
        self.assertEqual([call.args[1] for call in forward.call_args_list], list(gateway_dns.SECURE_DNS))

    def test_missing_device_never_uses_default_socket(self):
        for tcp in (False, True):
            with self.subTest(tcp=tcp), patch.object(socket, "socket") as factory:
                sock = factory.return_value.__enter__.return_value
                sock.setsockopt.side_effect = OSError("Tunnel missing")
                with self.assertRaises(OSError):
                    gateway_dns.upstream(dns.message.from_wire(self.query), "192.0.2.1", tcp)
                sock.setsockopt.assert_called_once_with(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"astrill\x00")
                sock.connect.assert_not_called()
                sock.sendto.assert_not_called()
                factory.assert_called_once()
