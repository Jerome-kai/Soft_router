"""Expose completed NAS snapshots through a read-only restic FUSE mount."""
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time

import backup
import setup as nas

MOUNT = Path("/var/run/astrill-history")
SERVICE = "/etc/init.d/astrill-history"
SECTION = "ksmbd.astrill_history"
OPTIONS = dict(name="BackupHistory", users=nas.ACCOUNT, path=str(MOUNT), guest_ok="no",
               force_root="0", read_only="yes", browseable="yes")


def serve():
    config = backup.read("config")
    if not config:
        raise ValueError("Enable nightly backups first.")
    with backup.storage(config, source=False) as (repo, _):
        backup.check_repo(repo, config)
        MOUNT.mkdir(mode=0o700, exist_ok=True)
        info = MOUNT.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
                or MOUNT.is_mount() or any(MOUNT.iterdir())):
            raise ValueError("Backup history mountpoint is occupied.")
        # exec lets procd signal restic directly. The inherited fd pins the verified disk.
        os.set_inheritable(repo, True)
        args = ["restic", "--repo", f"/proc/self/fd/{repo}/.", "--password-file", str(backup.KEY),
                "--no-cache", "--no-lock", "mount", "--allow-other", "--tag", "nightly",
                "--host", "astrill-nas", "--path-template", "%T_%i",
                "--time-template", "2006-01-02_15-04-05", str(MOUNT)]
        os.execvpe(args[0], args, dict(os.environ, GOMAXPROCS="2", GOMEMLIMIT="256MiB"))


def mounted_history():
    target = str(MOUNT.resolve())
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        fields, _, filesystem = line.partition(" - ")
        mount = fields.split()
        if mount[4] == target:
            return "ro" in mount[5].split(",") and filesystem.split()[:2] == ["fuse", "restic"]
    return False


def configure(enable):
    if nas.run("uci", "changes", "ksmbd", capture_output=True).stdout.strip():
        raise ValueError("Apply or discard pending SMB edits first.")
    existing = nas.get(SECTION)
    if existing and (existing != "share" or any(nas.get(f"{SECTION}.{k}") != v for k, v in OPTIONS.items())):
        raise ValueError("Conflicting BackupHistory section. Review SMB settings.")
    shown = nas.run("uci", "show", "ksmbd", capture_output=True).stdout.splitlines()
    for line in shown:
        key, _, kind = line.partition("=")
        if key != SECTION and kind == "share" and nas.get(key + ".name").lower() == "backuphistory":
            raise ValueError("Another share already uses the BackupHistory name.")
    if enable:
        config = backup.read("config")
        if not config:
            raise ValueError("Enable nightly backups and connect Drive2 first.")
        with backup.storage(config, source=False) as (repo, _):
            backup.check_repo(repo, config)
        nas.run(SERVICE, "start")
        for _ in range(40):
            if mounted_history():
                break
            time.sleep(0.5)
        else:
            nas.run(SERVICE, "stop")
            raise ValueError("Restic could not mount backup history. Check the system log and Drive2.")
        nas.run(SERVICE, "enable")
        changes = [f"set {SECTION}=share"] + [f"set {SECTION}.{k}='{v}'" for k, v in OPTIONS.items()]
    else:
        nas.run(SERVICE, "disable")
        nas.run(SERVICE, "stop")
        changes = [f"delete {SECTION}"] if existing else []
    if changes:
        with tempfile.TemporaryDirectory() as delta:
            nas.run("uci", "-t", delta, "batch", input="\n".join(changes + ["commit ksmbd", ""]))
    nas.run("/etc/init.d/ksmbd", "restart")
    print("BackupHistory is available read-only with your NAS login." if enable else "BackupHistory sharing is off.")


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["serve"]:
            serve()
        elif sys.argv[1:] in (["enable"], ["disable"]):
            configure(sys.argv[1] == "enable")
        else:
            sys.exit("Unknown history operation.")
    except (ValueError, OSError, subprocess.CalledProcessError) as err:
        sys.exit(str(err))
