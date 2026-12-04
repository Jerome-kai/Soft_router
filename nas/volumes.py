"""Open the enrolled USB volume, verifying its identity and live mount."""
import contextlib
import os
from pathlib import Path
import stat

import setup as nas

DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW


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
