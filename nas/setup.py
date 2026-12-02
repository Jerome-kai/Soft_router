#!/usr/bin/env python3
"""Enroll up to two existing USB filesystems on the NanoPi. Invoked over SSH."""
import collections
import fcntl
import os
from pathlib import Path
import pwd
import re
import stat
import shutil
import tempfile
import subprocess
import sys

ACCOUNT = "astrillnas"
FOLDER = "AstrillShare"
SYS = Path("/sys/class/block")
CONFIG = Path("/etc/config")
MOUNTS = Path("/mnt")
SAFE_UUID = re.compile(r"(?:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{4}-[0-9a-f]{4})", re.I)


def run(*args, **kw):
    return subprocess.run(args, check=True, text=True, **kw)


def get(key):
    return subprocess.run(["uci", "-q", "get", key], text=True, capture_output=True).stdout.strip()


def inventory(report, sysblock=SYS):
    found = []
    seen = collections.Counter()
    for line in report.splitlines():
        device, _, metadata = line.partition(":")
        data = dict(re.findall(r'\b(UUID|TYPE)="([^"]+)"', metadata))
        uuid = data.get("UUID", "")
        seen[uuid.lower()] += 1
        if not re.fullmatch(r"/dev/sd[a-z]+[0-9]*", device) or not SAFE_UUID.fullmatch(uuid):
            continue
        entry = sysblock / Path(device).name
        if not any(re.fullmatch(r"usb\d+", p) for p in entry.resolve().parts):
            continue
        if data.get("TYPE") not in ("ext4", "exfat"):
            continue
        size = int((entry / "size").read_text()) * 512
        found.append((device, uuid, data["TYPE"], size))
    return [v for v in found if seen[v[1].lower()] == 1]


def drives():
    return inventory(run("block", "info", capture_output=True).stdout)


def mounts(number):
    major_minor = f"{os.major(number)}:{os.minor(number)}"
    return [row.split()[4] for row in Path("/proc/self/mountinfo").read_text().splitlines()
            if row.split()[2] == major_minor]


def ensure_account():
    try:
        account = pwd.getpwnam(ACCOUNT)
    except KeyError:
        run("useradd", "-r", "-M", "-g", "nogroup", "-d", "/var/empty", "-s", "/bin/false", ACCOUNT)
        account = pwd.getpwnam(ACCOUNT)
    if account.pw_uid == 0 or account.pw_shell != "/bin/false" or account.pw_dir != "/var/empty":
        raise ValueError("A different system account already uses the NAS username.")
    db = Path("/etc/ksmbd/ksmbdpwd.db")
    if not db.exists() or not any(row.startswith(ACCOUNT + ":") for row in db.read_text().splitlines()):
        print(f"Set the SMB password for {ACCOUNT}. Your router login stays separate.", flush=True)
        run("ksmbd.adduser", "-a", ACCOUNT)
    return account


def make_folder(target, device_number, account, fs):
    # Pin the mounted filesystem while making the folder. Reject the bare SD mountpoint.
    flags = os.O_DIRECTORY | os.O_NOFOLLOW
    root = os.open(target, flags)
    try:
        root_stat = os.fstat(root)
        if root_stat.st_dev != device_number:
            raise ValueError("The selected partition is no longer mounted here.")
        access_shift = 6 if root_stat.st_uid == account.pw_uid else 3 if root_stat.st_gid == account.pw_gid else 0
        if not (root_stat.st_mode >> access_shift) & 1:
            raise ValueError("The NAS account cannot traverse this volume. Existing permissions were preserved.")
        created = False
        try:
            os.mkdir(FOLDER, 0o700, dir_fd=root)
            created = True
        except FileExistsError:
            pass
        child = os.open(FOLDER, flags, dir_fd=root)
        try:
            if os.fstat(child).st_dev != device_number:
                raise ValueError("The share folder is on a different filesystem.")
            if created and fs == "ext4":
                os.fchown(child, account.pw_uid, account.pw_gid)
                os.fchmod(child, 0o700)
            info = os.fstat(child)
            if info.st_uid != account.pw_uid or info.st_mode & 0o700 != 0o700:
                raise ValueError(f"Existing {FOLDER} needs a different owner or permissions. Its contents were preserved.")
        finally:
            os.close(child)
    finally:
        os.close(root)


def save_config(batch):
    # Stage UCI away from LuCI's pending edits. Each rename is atomic. If power
    # fails between files, the same UUID and slot can be enrolled again.
    with tempfile.TemporaryDirectory(dir=CONFIG) as name:
        stage = Path(name)
        (stage / "delta").mkdir()
        for pkg in ("fstab", "ksmbd"):
            shutil.copy2(CONFIG / pkg, stage / pkg)
        run("uci", "-c", name, "-t", str(stage / "delta"), "batch",
            input=batch + "commit fstab\ncommit ksmbd\n")
        for pkg in ("fstab", "ksmbd"):
            (stage / pkg).replace(CONFIG / pkg)


def used_by_fstab(volume, target, own):
    device, uuid, _, _ = volume
    shown = run("uci", "show", "fstab", capture_output=True).stdout.splitlines()
    for line in shown:
        key, _, val = line.partition("=")
        if val != "mount" or key == own or get(key + ".enabled") == "0":
            continue
        if get(key + ".uuid").lower() == uuid.lower() or get(key + ".device") == device or get(key + ".target") == str(target):
            return True
    return False


def configure(slot, volume):
    device, uuid, fs, _ = volume
    target = MOUNTS / ("astrill-" + uuid.lower())
    section = "astrill_disk" + str(slot)
    name = "Drive" + str(slot)
    mountkey, sharekey = "fstab." + section, "ksmbd." + section
    if get(mountkey) and (get(mountkey + ".uuid").lower() != uuid.lower() or
                          get(mountkey + ".target") != str(target)):
        raise ValueError(f"{name} is already assigned to another volume.")
    if get(sharekey) and get(sharekey + ".path") != str(target / FOLDER):
        raise ValueError(f"An existing share already uses section {section}.")
    if used_by_fstab(volume, target, mountkey):
        raise ValueError("This volume or mount point already has another active Mount Points entry.")
    # Avoid taking over a manually created share with the same SMB name.
    for row in run("uci", "show", "ksmbd", capture_output=True).stdout.splitlines():
        key, _, kind = row.partition("=")
        if kind == "share" and key != sharekey and get(key + ".name").casefold() == name.casefold():
            raise ValueError(f"The share name {name} is already in use.")
    account = ensure_account()
    if volume not in drives():
        raise ValueError("Drive identity changed. Run setup again.")
    st = os.stat(device)
    if not stat.S_ISBLK(st.st_mode):
        raise ValueError("Selected device is no longer a block device.")
    current = mounts(st.st_rdev)
    if current and current != [str(target)]:
        raise ValueError("This volume is already mounted elsewhere. Check System → Mount Points.")
    opts = "rw,nodev,nosuid,noexec"
    if fs == "exfat":
        opts += f",uid={account.pw_uid},gid={account.pw_gid},fmask=0177,dmask=0077"
    target.mkdir(mode=0o755, exist_ok=True)
    if target.is_symlink() or not target.is_dir():
        raise ValueError("Unexpected mount point.")
    if not current:
        if os.path.ismount(target) or any(target.iterdir()):
            raise ValueError("Mount point is already occupied.")
        run("mount", "-t", fs, "-o", opts, device, str(target))
    try:
        if volume not in drives():
            raise ValueError("The drive changed while mounting.")
        make_folder(target, st.st_rdev, account, fs)
    except BaseException:
        if not current:
            run("umount", str(target))
        raise

    # Persist the mount first. A retry completes an interrupted share installation.
    settings = {mountkey: "mount", mountkey + ".uuid": uuid, mountkey + ".target": target,
                mountkey + ".fstype": fs, mountkey + ".options": opts, mountkey + ".enabled": "1",
                sharekey: "share", sharekey + ".name": name, sharekey + ".path": target / FOLDER,
                sharekey + ".users": ACCOUNT, sharekey + ".guest_ok": "no", sharekey + ".force_root": "0",
                sharekey + ".read_only": "no", sharekey + ".browseable": "yes",
                sharekey + ".create_mask": "0600", sharekey + ".dir_mask": "0700"}
    batch = "".join(f"set {key}='{val}'\n" for key, val in settings.items())
    if not get("fstab.@global[0]"):
        batch += "set fstab.astrill_global=global\nset fstab.astrill_global.anon_mount='0'\nset fstab.astrill_global.auto_mount='1'\n"
    save_config(batch)
    run("/etc/init.d/fstab", "enable")
    run("/etc/init.d/ksmbd", "enable")
    run("/etc/init.d/ksmbd", "restart")
    print(f"Ready: {name} → {target / FOLDER} (SMB login: {ACCOUNT})")


def main():
    print("Two-drive USB NAS setup. Connect powered USB drives with ext4 or exFAT volumes.")
    while True:
        for slot in (1, 2):
            print(f"Drive{slot}: {get(f'fstab.astrill_disk{slot}.uuid') or 'unassigned'}")
        devices = drives()
        if not devices:
            print("No eligible USB volume with a unique UUID is connected. Re-run --install-nas after connecting a drive.")
            return
        for n, (device, uuid, fs, size) in enumerate(devices, 1):
            print(f"{n}. {device}   {size / 1e9:.1f} GB   {fs}   UUID {uuid}")
        choice = input("Volume number to share (Enter to finish): ").strip()
        if not choice:
            return
        if not choice.isdecimal() or not 1 <= int(choice) <= len(devices):
            print("Choose a listed volume number.")
            continue
        volume = devices[int(choice) - 1]
        slot = input("Share as Drive1 or Drive2 (enter 1 or 2): ").strip()
        if slot not in ("1", "2"):
            continue
        if input(f"Share the {FOLDER} folder on {volume[1]} as Drive{slot}? SMB sessions may reconnect. [y/N] ").lower() != "y":
            continue
        configure(int(slot), volume)


if __name__ == "__main__":
    try:
        # One enrollment session at a time. The kernel releases the lock on exit.
        with open("/var/lock/astrill-nas.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for package in ("fstab", "ksmbd"):
                if run("uci", "changes", package, capture_output=True).stdout.strip():
                    raise ValueError("Apply or discard pending storage edits in LuCI, then retry.")
            if get("fstab.@global[0].auto_mount") == "0":
                raise ValueError("Enable mounting of configured drives in System → Mount Points, then retry.")
            if get("ksmbd.@globals[0].interface") not in ("", "lan"):
                raise ValueError("Set the Network Shares interface to LAN before adding drives.")
            conf = Path("/etc/ksmbd/ksmbd.conf")
            if conf.exists() and not conf.is_symlink():
                raise ValueError("Custom ksmbd.conf detected. Use your existing SMB configuration.")
            main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
    except (EOFError, KeyboardInterrupt):
        sys.exit("NAS setup closed.")
