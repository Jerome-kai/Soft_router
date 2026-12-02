"""Scheduled snapshots of the enrolled Drive1 share on a separate Drive2."""
import contextlib
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import time

import setup as nas

STATE = Path("/etc/astrill-nas-backup")
KEY = STATE / "restic.password"
LOCK = Path("/var/lock/astrill-backup.lock")
CRON = "*/30 * * * * /usr/bin/python3 /usr/lib/astrill-nas/backup.py due"
DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW


def read(name):
    try:
        return json.loads((STATE / name).read_text())
    except FileNotFoundError:
        return {}


def write(name, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=STATE, delete=False) as tmp:
        try:
            json.dump(data, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            os.replace(tmp.name, STATE / name)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


@contextlib.contextmanager
def lock():
    with LOCK.open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def due_at(now):
    today = dt.datetime.fromtimestamp(now).replace(hour=2, minute=0, second=0, microsecond=0)
    if today.timestamp() > now:
        today -= dt.timedelta(days=1)
    return int(today.timestamp())


def status():
    config, result = read("config"), read("result")
    now = int(time.time())
    running = False
    if config.get("enabled"):
        try:
            with lock():
                pass
        except BlockingIOError:
            running = True
    due = due_at(now)
    return dict(enabled=bool(config.get("enabled")), running=running,
                missed=bool(config.get("enabled") and config["since"] <= due and
                            result.get("success", 0) < due and now >= due + 3600),
                **result)


@contextlib.contextmanager
def volume(slot, expected, devices):
    section = f"fstab.astrill_disk{slot}"
    uuid = nas.get(section + ".uuid").lower()
    target = nas.MOUNTS / ("astrill-" + uuid)
    matches = [v for v in devices if v[1].lower() == uuid]
    if not matches or uuid != expected or nas.get(section + ".target") != str(target):
        raise ValueError(f"Drive{slot} is missing or its assigned volume changed.")
    device = Path(matches[0][0])
    number = device.stat()
    if not stat.S_ISBLK(number.st_mode) or nas.mounts(number.st_rdev) != [str(target)]:
        raise ValueError(f"Drive{slot} is not mounted at its assigned path.")
    fd = os.open(target, DIRECTORY)
    try:
        if os.fstat(fd).st_dev != number.st_rdev:
            raise ValueError(f"Drive{slot} was disconnected.")
        sysdev = (nas.SYS / device.name).resolve(strict=True)
        disk = sysdev.parent if (sysdev / "partition").exists() else sysdev
        yield fd, disk
    finally:
        os.close(fd)


@contextlib.contextmanager
def folder(parent, name, create=False):
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
    fd = os.open(name, DIRECTORY, dir_fd=parent)
    try:
        if os.fstat(fd).st_dev != os.fstat(parent).st_dev:
            raise ValueError("Unexpected filesystem inside the configured drive.")
        yield fd
    finally:
        os.close(fd)


@contextlib.contextmanager
def storage(config, source=True, initialize=False):
    devices = nas.drives()
    with contextlib.ExitStack() as stack:
        dst, disk2 = stack.enter_context(volume(2, config["drive2"], devices))
        share = None
        if source:
            src, disk1 = stack.enter_context(volume(1, config["drive1"], devices))
            if disk1 == disk2 or os.fstat(src).st_dev == os.fstat(dst).st_dev:
                raise ValueError("Drive1 and Drive2 must be different physical disks.")
            share = stack.enter_context(folder(src, nas.FOLDER))
        repo = stack.enter_context(folder(dst, ".astrill-nightly", initialize))
        yield repo, share


def restic(repo, *args, src=None, output=subprocess.PIPE):
    fds = (repo,) if src is None else (repo, src)
    return subprocess.run(["restic", "--no-cache", "--repo", f"/proc/self/fd/{repo}/.",
                           "--password-file", str(KEY), *args], pass_fds=fds,
                          cwd=None if src is None else f"/proc/self/fd/{src}",
                          env=dict(os.environ, GOMAXPROCS="2"), stdout=output, check=True)


def ensure_key():
    try:
        with os.fdopen(os.open(KEY, os.O_EXCL | os.O_CREAT | os.O_WRONLY, 0o600), "w") as key:
            key.write(secrets.token_urlsafe(40) + "\n")
            key.flush()
            os.fsync(key.fileno())
    except FileExistsError:
        pass


def schedule(enable):
    path = Path("/etc/crontabs/root")
    lines = path.read_text().splitlines() if path.exists() else []
    lines = [line for line in lines if line != CRON]
    if enable:
        lines.append(CRON)
    subprocess.run(["crontab", "-"], input="".join(line + "\n" for line in lines), text=True, check=True)
    if enable:
        for cmd in ("enable", "start"):
            subprocess.run(["/etc/init.d/cron", cmd], check=True)


def enable():
    config = read("config")
    ids = {f"drive{i}": nas.get(f"fstab.astrill_disk{i}.uuid").lower() for i in (1, 2)}
    if config and any(config[k] != ids[k] for k in ids):
        raise ValueError("The enrolled disks differ from the saved backup pair.")
    with storage(ids, initialize=True) as (repo, _):
        entries = os.listdir(repo)
        if not entries:
            if config:
                raise ValueError("The saved backup repository is missing.")
            ensure_key()
            restic(repo, "init")
        if not KEY.is_file():
            raise ValueError("Restore the original restic.password before using this repository.")
        identity = json.loads(restic(repo, "cat", "config").stdout)["id"]
        if config and config["repo"] != identity:
            raise ValueError("Drive2 contains a different backup repository.")
        schedule(True)
        since = config["since"] if config.get("enabled") else int(time.time())
        write("config", dict(ids, repo=identity, enabled=True, since=since))


def log(message):
    subprocess.run(["logger", "-t", "astrill-backup", message], check=False)


def backup(force=False):
    config, result = read("config"), read("result")
    if not config.get("enabled"):
        if force:
            raise ValueError("Enable nightly backups first.")
        return
    now = int(time.time())
    due = due_at(now)
    if not force and result.get("success", 0) >= due:
        return
    if config["since"] <= due and result.get("success", 0) < due and now >= due + 3600 and result.get("last_missed") != due:
        log("Nightly backup overdue. Retrying Drive1 to Drive2.")
        result["last_missed"] = due
        write("result", result)
    try:
        with storage(config) as (repo, src):
            check_repo(repo, config)
            # Recover repository locks left behind by an interrupted run.
            restic(repo, "unlock")
            summary = restic(repo, "--quiet", "--json", "backup", "--one-file-system", "--host", "astrill-nas",
                             "--tag", "pending", ".", src=src)
            snapshot = json.loads(summary.stdout)["snapshot_id"]
            restic(repo, "tag", "--remove", "pending", "--add", "nightly", snapshot)
        write("result", dict(result, success=int(time.time()), attempt=now, error=""))
        log("Drive1 backup to Drive2 completed.")
    except (ValueError, OSError, subprocess.CalledProcessError) as e:
        message = str(e) if isinstance(e, ValueError) else (
            "Restic did not complete. Check Drive2 space and disk health." if isinstance(e, subprocess.CalledProcessError)
            else "Backup storage could not be opened. Check both drives.")
        if result.get("error") != message:
            log(message)
        write("result", dict(result, success=result.get("success", 0), attempt=now, error=message))
        raise ValueError(message) from e


def check_repo(repo, config):
    if json.loads(restic(repo, "cat", "config").stdout)["id"] != config["repo"]:
        raise ValueError("Drive2 contains a different backup repository.")


def main(args):
    os.umask(0o077)
    if args == ["list"]:
        print('{"status":{}}')
        return
    if args == ["call", "status"]:
        print(json.dumps(status()))
        return
    STATE.mkdir(mode=0o700, exist_ok=True)
    with lock():
        if args == ["enable"]:
            enable()
        elif args == ["disable"]:
            config = read("config")
            if config:
                write("config", dict(config, enabled=False))
            schedule(False)
        elif args in (["run"], ["due"]):
            backup(args == ["run"])
        elif args == ["snapshots"] or (len(args) == 2 and args[0] == "export" and re.fullmatch("[a-f0-9]{8,64}", args[1])):
            config = read("config")
            if not config:
                raise ValueError("No configured backup pair.")
            with storage(config, source=False) as (repo, _):
                check_repo(repo, config)
                operation = ["snapshots", "--tag", "nightly"] if args == ["snapshots"] else ["dump", args[1], "/"]
                restic(repo, *operation, output=sys.stdout.buffer)
        else:
            raise ValueError("Unknown backup operation.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except BlockingIOError:
        sys.exit(0 if sys.argv[1:] == ["due"] else "A backup operation is already active.")
    except (ValueError, OSError, subprocess.CalledProcessError) as err:
        sys.exit(str(err))
