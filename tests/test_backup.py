import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "nas"))
import backup
import remote


class ScheduleTests(unittest.TestCase):
    def test_latest_nightly_boundary(self):
        for hour, day in [(1, 4), (2, 5), (20, 5)]:
            now = dt.datetime(2026, 4, 5, hour).timestamp()
            self.assertEqual(backup.due_at(now), dt.datetime(2026, 4, day, 2).timestamp())

    def test_missing_drive_never_advances_success(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(backup, "STATE", Path(tmp)), patch.object(backup, "log"):
            backup.write("config", {"enabled": True, "since": 10})
            backup.write("result", {"success": 100})
            with patch.object(backup, "storage", side_effect=ValueError("Drive2 is missing.")):
                with self.assertRaisesRegex(ValueError, "Drive2"):
                    backup.backup(True)
            self.assertEqual(backup.read("result")["success"], 100)
            with patch.object(backup, "LOCK", Path(tmp) / "lock"), patch.object(backup.time, "time", return_value=dt.datetime(2026, 4, 5, 4).timestamp()):
                self.assertTrue(backup.status()["missed"])

    def test_concurrent_backup_is_busy_and_lock_is_released_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(backup, "LOCK", Path(tmp) / "backup.lock"):
            with self.assertRaisesRegex(ValueError, "interrupted"), backup.lock():
                with self.assertRaises(BlockingIOError), backup.lock():
                    self.fail("A second backup acquired the lock")
                raise ValueError("interrupted")
            with backup.lock():
                self.assertTrue(backup.LOCK.exists())

    def test_log_failure_does_not_prevent_retry_or_hide_disk_error(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(backup, "STATE", Path(tmp)))
            stack.enter_context(patch.object(backup.subprocess, "run", side_effect=FileNotFoundError("logger")))
            stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
            disk = stack.enter_context(patch.object(backup, "storage", side_effect=ValueError("Drive2 missing")))
            now = int(dt.datetime(2026, 4, 5, 4).timestamp())
            stack.enter_context(patch.object(backup.time, "time", return_value=now))
            backup.write("config", {"enabled": True, "since": 10})
            backup.write("result", {"success": 100})
            with self.assertRaisesRegex(ValueError, "Drive2 missing"):
                backup.backup()
            disk.assert_called_once()
            self.assertEqual(backup.read("result")["success"], 100)
            self.assertEqual(backup.read("result")["error"], "Drive2 missing")

    def test_refuses_same_physical_drive(self):
        @contextlib.contextmanager
        def volume(*_):
            yield 0, Path("/sys/fake/disk")
        with patch.object(backup.nas, "drives", return_value=[]), patch.object(backup, "volume", volume):
            with self.assertRaisesRegex(ValueError, "different physical disks"), backup.storage({"drive1": "a", "drive2": "b"}):
                self.fail("storage opened")


@unittest.skipUnless(shutil.which("restic"), "requires restic")
class ArchiveTests(unittest.TestCase):
    def test_snapshot_recovers_deleted_and_changed_files(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            base = Path(tmp)
            for path in ["state", "one", "two", "one/AstrillShare"]:
                (base / path).mkdir()
            share = base / "one/AstrillShare"
            photo, notes = share / "photo.jpg", share / "notes.txt"
            photo.write_bytes(b"old photo")
            notes.write_text("first draft")
            @contextlib.contextmanager
            def volumes(slot, *args):
                path = base / ("one" if slot == 1 else "two")
                fd = os.open(path, backup.DIRECTORY)
                try:
                    yield fd, path
                finally:
                    os.close(fd)
            # Distinct directory stand-ins on a single test filesystem. Exercise the
            # real repository code, with the physical-device check tested separately.
            @contextlib.contextmanager
            def storage(config, source=True, initialize=False):
                with volumes(2) as (dest, _), backup.folder(dest, ".astrill-nightly", initialize) as repo:
                    if source:
                        with volumes(1) as (src, _), backup.folder(src, "AstrillShare") as folder:
                            yield repo, folder
                    else:
                        yield repo, None
            for k, v in dict(STATE=base/"state", KEY=base/"state/password", LOCK=base/"lock", storage=storage).items():
                stack.enter_context(patch.object(backup, k, v))
            stack.enter_context(patch.object(backup.nas, "get", return_value="uuid"))
            stack.enter_context(patch.object(backup, "schedule"))
            stack.enter_context(patch.object(backup, "log"))
            backup.enable()
            backup.backup(True)
            with storage({}, False) as (repo, _):
                initial = json.loads(backup.restic(repo, "snapshots", "--json", "--tag", "nightly").stdout)[0]["id"]
            photo.unlink()
            notes.write_text("edited draft")
            # Interrupt publication after restic writes a pending snapshot.
            last_success = backup.read("result")["success"]
            original = backup.restic
            def interrupt_tag(repo, *args, **kw):
                if args[0] == "tag":
                    raise subprocess.CalledProcessError(1, ["restic", "tag"])
                return original(repo, *args, **kw)
            with patch.object(backup, "restic", side_effect=interrupt_tag):
                with self.assertRaisesRegex(ValueError, "Restic did not complete"):
                    backup.backup(True)
            self.assertEqual(backup.read("result")["success"], last_success)
            with storage({}, False) as (repo, _):
                completed = json.loads(backup.restic(repo, "snapshots", "--json", "--tag", "nightly").stdout)
                self.assertEqual([s["id"] for s in completed], [initial])
            backup.backup(True)
            backup.enable()
            with storage({}, False) as (repo, _):
                whole = json.loads(backup.restic(repo, "snapshots", "--json", "--tag", "nightly").stdout)
                self.assertEqual(len(whole), 2)
                data = backup.restic(repo, "dump", initial, "/").stdout
                with tarfile.open(fileobj=io.BytesIO(data)) as archive:
                    self.assertEqual(archive.extractfile("photo.jpg").read(), b"old photo")
                    self.assertEqual(archive.extractfile("notes.txt").read(), b"first draft")


class RemoteTests(unittest.TestCase):
    def test_listener_is_reversible(self):
        old = "[global]\n interfaces = |INTERFACES|\n bind interfaces only = yes\n"
        new = remote.listener(old, True)
        self.assertIn("|INTERFACES| tailscale0", new)
        self.assertEqual(new, remote.listener(new, True))
        self.assertEqual(old, remote.listener(new, False))
        with self.assertRaises(ValueError):
            remote.listener(old.replace("|INTERFACES|", "eth0"), True)

    def test_only_smb_accepted_and_forwarding_blocked(self):
        self.assertEqual(remote.INPUT.splitlines(), ['iifname "tailscale0" tcp dport 445 accept', 'iifname "tailscale0" drop'])
        self.assertEqual(remote.FORWARD.splitlines(), ['iifname "tailscale0" drop', 'oifname "tailscale0" drop'])

    def test_only_one_tailnet_peer_gets_dashboard_access(self):
        admin = '100.80.12.34'
        rules = remote.access_rules(admin)
        self.assertEqual(rules["input"].splitlines(), [
            f'iifname "tailscale0" ip saddr {admin} tcp dport 443 accept', *remote.INPUT.splitlines()])
        self.assertEqual(rules["forward"], remote.FORWARD)
        self.assertEqual(remote.access_rules("")["input"], remote.INPUT)
        for bad in ("192.168.1.2", "100.128.0.1", "0.0.0.0/0", "2001:db8::1"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                remote.access_rules(bad)
