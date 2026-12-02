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
