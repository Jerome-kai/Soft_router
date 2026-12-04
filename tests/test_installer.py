import base64
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
installer = runpy.run_path(str(ROOT / "install-astrill.py"))
SHELL = shutil.which("sh")


@unittest.skipUnless(SHELL, "requires a POSIX shell")
class InstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def program(self, *args):
        with patch.object(sys, "argv", ["install-astrill.py", *args]), patch("subprocess.run") as ssh:
            ssh.return_value.returncode = 0
            self.assertEqual(installer["main"](), 0)
        return ssh.call_args.kwargs["input"]

    def test_favorite_delivers_exact_json(self):
        profile = self.root / "favorite.conf"
        key = base64.b64encode(bytes(range(32))).decode()
        profile.write_text(f"[Interface]\nPrivateKey={key}\nAddress=10.1.1.1/32\n"
                           f"[Peer]\nPublicKey={key}\nAllowedIPs=0.0.0.0/0\nEndpoint=vpn.example:1234\n")
        program = self.program("--save-favorite", str(profile), "--name", "Home")
        program = program[len(installer["COMMON"]):].replace("/usr/lib/astrill/manage.py", str(profile))
        stubs = 'set -eu\npython3() { cat > "$1.json"; echo ok; }\njsonfilter() { cat >/dev/null; echo true; }\n'
        subprocess.run([SHELL, "-c", stubs + program], capture_output=True, check=True)
        self.assertEqual(json.loads(Path(str(profile) + ".json").read_text()),
                         {"name": "Home", "profile": profile.read_text()})

    def test_restore_leaves_runtime_tables_to_reboot(self):
        program = self.program("--restore")
        self.assertNotIn("nft delete table", program)
        self.assertIn("/etc/init.d/astrill-monitor stop", program)
        self.assertTrue(program.rstrip().endswith("schedule_reboot"))

    def apply_config(self, failure):
        config = self.root / "config"
        backup = self.root / "backup"
        stage = self.root / "stage"
        for folder in (config, backup, stage):
            folder.mkdir()
        for name in ("firewall", "network", "dhcp", "wireless"):
            (config / name).write_text("old")
            (stage / name).write_text("new")
        (backup / "applied.sha256").write_text("old digest")
        script = installer["MUTATE"] + installer["APPLY_CONFIG"]
        hook = self.root / "rollback"
        for path, replacement in {
            "/etc/config": config, "/root/astrill-before-install": backup,
            "/etc/uci-defaults/99-astrill-rollback": hook,
            "/tmp/astrill-install.lock": self.root / "lock",
            "stage=$(mktemp -d)": f"stage={stage}", "/etc/init.d/astrill-filter": "true",
            "/etc/init.d/astrill-monitor": "true", "python3 /usr/lib/astrill/manage.py remember": '[ "$FAILURE" != late ]',
        }.items():
            script = script.replace(path, str(replacement))
        stubs = '''
set -eu
wifi_setup=1
uci() { :; }
fw4() { :; }
sync() { :; }
die() { exit 1; }
cp() {
    if [ "$1" = "$stage/network" ]; then
        case "$FAILURE" in write) return 1;; power) kill -KILL "$$";; esac
    fi
    command cp "$@"
}
'''
        script = script.rsplit("schedule_reboot", 1)[0]
        result = subprocess.run([SHELL, "-c", stubs + script], env=dict(os.environ, FAILURE=failure),
                                capture_output=True, text=True)
        if failure:
            self.assertNotEqual(result.returncode, 0)
            if failure == "power":
                self.assertEqual((config / "firewall").read_text(), "new")
                subprocess.run([SHELL, hook], check=True)
            self.assertEqual((backup / "applied.sha256").read_text(), "old digest")
            self.assertFalse((backup / "wireless").exists())
            self.assertFalse((backup / "wifi-applied").exists())
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(hook.exists())
        self.assertFalse((config / ".astrill-pending").exists())
        for name in ("firewall", "network", "dhcp", "wireless"):
            self.assertEqual((config / name).read_text(), "old" if failure else "new")

    def test_config_write_failure_rolls_back(self):
        self.apply_config("write")

    def test_metadata_failure_rolls_back(self):
        self.apply_config("late")

    def test_interruption_recovers_from_persistent_hook(self):
        self.apply_config("power")

    def test_success_commits_config(self):
        self.apply_config("")
