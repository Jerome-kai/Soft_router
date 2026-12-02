import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

from nas import setup


class DriveSafety(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.account = types.SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())

    def test_selects_usb_and_skips_clones(self):
        devices = self.base / "class"
        devices.mkdir()
        for name, bus in [("sda1", "usb1"), ("sdb1", "usb2"), ("sdc1", "pci"), ("sdd1", "usb1")]:
            directory = self.base / bus / name
            directory.mkdir(parents=True)
            (directory / "size").write_text("200")
            (devices / name).symlink_to(directory)
        report = '''
/dev/sda1: UUID="ABCD-1345" TYPE="exfat"
/dev/sdb1: UUID="abcd-1345" TYPE="exfat"
/dev/sdc1: UUID="11111111-1111-1111-1111-111111111111" TYPE="ext4"
/dev/sdd1: UUID="22222222-2222-2222-2222-222222222222" TYPE="ext4"
/dev/mmcblk0p2: UUID="33333333-3333-3333-3333-333333333333" TYPE="ext4"
'''
        self.assertEqual([row[0] for row in setup.inventory(report, devices)], ["/dev/sdd1"])

    def test_bare_mountpoint_stays_empty(self):
        with self.assertRaisesRegex(ValueError, "no longer mounted"):
            setup.make_folder(self.base, self.base.stat().st_dev + 1, self.account, "ext4")
        self.assertEqual(list(self.base.iterdir()), [])

    def test_existing_files_and_permissions_preserved(self):
        original = self.base / "old-photo"
        original.write_text("existing")
        setup.make_folder(self.base, self.base.stat().st_dev, self.account, "ext4")
        folder = self.base / setup.FOLDER
        (folder / "test-file").write_text("data")
        folder.chmod(0o500)
        with self.assertRaisesRegex(ValueError, "preserved"):
            setup.make_folder(self.base, self.base.stat().st_dev, self.account, "ext4")
        self.assertEqual(folder.stat().st_mode & 0o777, 0o500)
        self.assertEqual((folder / "test-file").read_text(), "data")
        self.assertEqual(original.read_text(), "existing")
        folder.chmod(0o700)

    def test_symlink_is_never_opened_as_a_share(self):
        dest = self.base / "private"
        dest.mkdir(mode=0o755)
        mode = dest.stat().st_mode
        (self.base / setup.FOLDER).symlink_to(dest, target_is_directory=True)
        with self.assertRaises(OSError):
            setup.make_folder(self.base, self.base.stat().st_dev, self.account, "ext4")
        self.assertEqual(dest.stat().st_mode, mode)

    def test_slot_cannot_be_silently_reassigned(self):
        volume = ("/dev/sda1", "ABCD-0002", "exfat", 4096)
        with patch.object(setup, "get", side_effect=["mount", "ABCD-0001"]), patch.object(setup, "run") as run:
            with self.assertRaisesRegex(ValueError, "already assigned"):
                setup.configure(1, volume)
            run.assert_not_called()
