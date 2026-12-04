"""Download a pinned NanoPi microSD image and verify it before publishing it."""
import hashlib
import os
from pathlib import Path
import tempfile
from urllib.request import urlopen


IMAGES = {
    "r5c": (
        "https://github.com/friendlyarm/Actions-FriendlyWrt/releases/download/"
        "FriendlyWrt-2026-10-13/R5S-R5C-Series-FriendlyWrt-25.12.img.gz",
        "aac1054ee2be228f44bf608c828777992a95fd3a371476fa0f26635f0ce61d66",
    ),
    "r4s": (
        "https://downloads.openwrt.org/releases/25.12.6/targets/rockchip/armv8/"
        "openwrt-25.12.6-rockchip-armv8-friendlyarm_nanopi-r4s-squashfs-sysupgrade.img.gz",
        "16f938d365e267b08e82694000abb346f046f9a43257eac2fb0298126fdfd70e",
    ),
}


def digest(stream, output=None):
    checksum = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        checksum.update(chunk)
        if output is not None:
            output.write(chunk)
    return checksum.hexdigest()


def download(board, directory):
    url, expected = IMAGES[board]
    target = Path(directory) / url.rsplit("/", 1)[1]
    if target.exists():
        with target.open("rb") as existing:
            if digest(existing) == expected:
                return target
        raise ValueError(f"A different file already exists at {target}. Choose another folder.")
    with tempfile.NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as partial:
        temporary = Path(partial.name)
    try:
        with urlopen(url, timeout=60) as response, temporary.open("wb") as output:
            if digest(response, output) != expected:
                raise ValueError("Firmware checksum mismatch. Download the image again.")
        # Publish without overwriting a file created while the download was in progress.
        try:
            if os.name == "nt":
                os.rename(temporary, target)
            else:
                os.link(temporary, target)
        except FileExistsError:
            with target.open("rb") as existing:
                if digest(existing) != expected:
                    raise ValueError(f"A different file already exists at {target}. Choose another folder.") from None
    finally:
        temporary.unlink(missing_ok=True)
    return target
