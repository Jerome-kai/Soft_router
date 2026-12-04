import contextlib
import datetime as dt
import os
import json
import tempfile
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

    def test_history_migration_and_fallback(self):
        from contextlib import redirect_stderr
        from io import StringIO
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.multiple(monitor, LIVE=root/"live", HISTORY=root/"checkpoint.gz", LEGACY_HISTORY=root/"old.json"):
                monitor.LEGACY_HISTORY.write_text('{"retained":123}')
                self.assertEqual(monitor.load_state(), {"retained":123})
                with patch.object(monitor, "atomic", side_effect=OSError("full")), redirect_stderr(StringIO()):
                    self.assertFalse(monitor.checkpoint('{"retained":124}'))
                self.assertTrue(monitor.LEGACY_HISTORY.exists())
                self.assertTrue(monitor.checkpoint('{"retained":124}'))
                self.assertFalse(monitor.LEGACY_HISTORY.exists())
                self.assertEqual(monitor.load_state(), {"retained":124})
                monitor.LIVE.write_text('{"retained":125}')
                self.assertEqual(monitor.load_state(), {"retained":125})
                monitor.LIVE.write_text("{")
                with redirect_stderr(StringIO()):
                    self.assertEqual(monitor.load_state(), {"retained":124})

    def test_successful_probe_skips_wan_lookup(self):
        with patch.object(monitor, "probe", return_value=(10, "1.1.1.1")), patch.object(monitor, "interface") as wan:
            self.assertEqual(monitor.connectivity(), ("online", 10, "1.1.1.1"))
            wan.assert_not_called()
        with patch.object(monitor, "probe", return_value=(None, None)), patch.object(monitor, "interface", return_value={"up":False}):
            self.assertEqual(monitor.connectivity()[0], "wan-down")

    def test_no_disks_enrolled_skips_scan(self):
        with patch.object(monitor, "NAS", ROOT/"nas"), patch.object(nas, "get", return_value=""), patch.object(nas, "drives") as scan:
            self.assertEqual(monitor.disk_health(), [])
            scan.assert_not_called()

    def test_foreign_table_preserved_on_interface_change(self):
        with patch.object(monitor, "cmd") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = "table inet astrill_usage { }"
            with self.assertRaisesRegex(ValueError, "another configuration"):
                monitor.counters("br-lan")
            run.assert_called_once()

    def test_failed_save_retries_while_publishing_and_rechecks_disks(self):
        # Fast-forward the sampler to its checkpoint, a normal tick, and its retry.
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            root = Path(tmp)
            stack.enter_context(patch.multiple(monitor, DATA=root, RUNTIME=root, LIVE=root/"live", REPORT=root/"report"))
            stack.enter_context(patch.object(monitor, "load_state", return_value={"diskAt": 10}))
            stack.enter_context(patch.object(monitor.signal, "signal"))
            stop = stack.enter_context(patch.object(monitor.threading, "Event")).return_value
            stop.is_set.side_effect = [False, False, False, True]
            stack.enter_context(patch.object(monitor.time, "monotonic", side_effect=[0,1800,1800,1860,1860,2100,2100]))
            save = stack.enter_context(patch.object(monitor, "checkpoint", side_effect=[False, True]))
            reports = []
            stop.wait.side_effect = lambda _: reports.append(json.loads(monitor.REPORT.read_text()))
            def collect(state, _now):
                self.assertNotIn("diskAt", state)
                return {"tick": len(reports)}
            stack.enter_context(patch.object(monitor, "sample", side_effect=collect))
            monitor.serve()
            self.assertEqual([r["checkpointOK"] for r in reports], [False, False, True])
            self.assertEqual(save.call_count, 2)

    def test_full_drive_during_flush_preserves_committed_checkpoint(self):
        from contextlib import redirect_stderr
        from io import StringIO
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.multiple(monitor, LIVE=root/"live", HISTORY=root/"saved.gz", LEGACY_HISTORY=root/"old"):
                self.assertTrue(monitor.checkpoint('{"retained":10}'))
                original = monitor.HISTORY.read_bytes()
                with patch.object(os, "fsync", side_effect=OSError(28, "No space")), redirect_stderr(StringIO()):
                    self.assertFalse(monitor.checkpoint('{"retained":11}'))
                self.assertEqual(monitor.HISTORY.read_bytes(), original)
                self.assertEqual(list(root.iterdir()), [monitor.HISTORY])
                self.assertEqual(monitor.load_state(), {"retained":10})
