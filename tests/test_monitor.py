import contextlib
import datetime as dt
import os
import socket
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gateway"))
sys.path.insert(0, str(ROOT / "nas"))
import monitor
import setup as nas
import volumes


class MonitorTests(unittest.TestCase):
    def test_counters_periods_and_restore(self):
        state = {}
        addr = "10.1.0.20"
        ids = {addr: ["mac-A", "laptop"]}
        start = int(dt.datetime(2026, 11, 30, 12).timestamp())  # Monday
        def take(day, gen, up, down):
            return monitor.add_usage(state, start + day * 86400, gen, {addr: [up, down]}, ids)
        take(0, "aa", 100, 500)
        take(1, "aa", 125, 550)
        self.assertEqual(take(1, "aa", 125, 550), 0)
        self.assertEqual(take(1, "bb", 5, 10), 15)
        periods = monitor.usage_periods(state["days"], start + 86400)
        self.assertEqual(periods["week"][0]["down"], 560)
        self.assertEqual(periods["today"][0]["up"], 30)
        self.assertEqual(periods["month"][0]["down"], 60)
        ids[addr] = ["mac-B", "tablet"]
        take(1, "bb", 7, 11)
        take(1, "bb", 10, 15)
        daily = state["days"]["2026-12-01"]
        self.assertEqual(daily[addr][:2], [2, 1])
        self.assertEqual(daily["mac-B"][:2], [3, 4])

    def test_gap_and_latency_groups(self):
        state = {}
        for at, condition in [(0, "online"), (60, "vpn-unreachable"), (120, "vpn-unreachable"),
                              (900, "wan-down"), (960, "online"), (1020, "online")]:
            monitor.record(state, at, condition, 17 if condition == "online" else None,
                           "1.1.1.1", 0.2 if at == 0 else 8, "other/off" if at == 0 else "cake")
        self.assertEqual(state["events"], [
            dict(start=60, end=120, reason="vpn-unreachable", gap=True),
            dict(start=900, end=960, reason="wan-down", gap=False)])
        a, b = monitor.latency_summary(state["samples"])
        self.assertEqual((a["idleCount"], a["busyCount"], b["idleCount"], b["busy"]), (1, 0, 0, 17))

    def test_probe_never_uses_ordinary_uplink(self):
        with patch.object(socket, "socket") as factory:
            sock = factory.return_value.__enter__.return_value
            sock.setsockopt.side_effect = OSError()
            self.assertEqual(monitor.probe(), (None, None))
            sock.connect.assert_not_called()
            for call in sock.setsockopt.call_args_list:
                self.assertEqual(call.args, (socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"astrill\0"))

    def test_nas_warnings_and_no_space_fallback(self):
        @contextlib.contextmanager
        def volume(slot, *_):
            if slot == 1:
                raise ValueError("unmounted")
            yield 8, Path("/sys/block/sdb")
        with patch.object(monitor, "NAS", ROOT / "nas"), patch.object(nas, "get", return_value="uuid"), \
             patch.object(nas, "drives", return_value=[]), patch.object(volumes, "volume", volume), \
             patch.object(os, "fstatvfs") as fs, patch.object(monitor, "smart") as smart:
            fs.return_value.f_bavail, fs.return_value.f_frsize, fs.return_value.f_blocks = 5, 4096, 100
            smart.return_value = (False, 57)
            absent, disk = monitor.disk_health()
            self.assertNotIn("free", absent)
            fs.assert_called_once_with(8)
            self.assertEqual(disk["free"], 5 * 4096)
            self.assertEqual(len(disk["warnings"]), 3)
            smart.side_effect = FileNotFoundError()
            disk = monitor.disk_health()[1]
            self.assertEqual(disk["free"], 5 * 4096)
            self.assertIsNone(disk["smart"])
            self.assertEqual(len(disk["warnings"]), 1)

    def test_counter_output_and_unusual_device(self):
        table = """comment "astrill-ee"
 set uploads {
 elements = { 10.0.0.3 counter packets 1 bytes 100 expires 23s, 10.0.0.4 counter packets 2 bytes 99 expires 5s }
 }
 set downloads {
 elements = { 10.0.0.4 counter packets 3 bytes 810 expires 11s }
 }
"""
        self.assertEqual(monitor.parse_counters(table), ("ee", {"10.0.0.3":[100,0], "10.0.0.4":[99,810]}))
        with self.assertRaises(ValueError):
            monitor.rules('unexpected"interface', 'ee')
