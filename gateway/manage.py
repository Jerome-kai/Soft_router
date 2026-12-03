#!/usr/bin/python3
"""Narrow rpcd operations for Astrill DNS and saved WireGuard peers."""
import configparser
import contextlib
import datetime
import hashlib
import io
import ipaddress
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from settings import DATA, RUNTIME, PROTECTION, atomic, read_json
from profile_reader import parse_profile

FAVORITES = DATA / "favorites"
NETWORK = Path("/etc/config/network")
MANIFEST = Path("/root/astrill-before-install/applied.sha256")
PENDING = MANIFEST.with_suffix(".pending")
LOCK = Path("/tmp/astrill-install.lock")
METHODS = {"controls": {}, "pause": {}, "resume": {}, "allow": {"domains": "String"},
           "protection": {"domains": "String", "quad9": False, "rebind": False},
           "favorite": {"name": "String"}, "import_profile": {"name": "String", "profile": "String"}}


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=12, **kwargs).stdout.strip()


def name_check(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", name):
        raise ValueError("Use 1–32 letters, digits, hyphens or underscores for the name.")
    return name


def capture(config_dir):
    # Export from UCI to preserve lists, quoting and optional fields in both sections.
    exported = run("uci", "-c", str(config_dir), "export", "network")
    parts = re.findall(r"^config [^\n]+\n(?:[ \t][^\n]+\n?)*", exported, re.M)
    sections = [p for p in parts if p.splitlines()[0] in
                ("config interface 'astrill'", "config wireguard_astrill 'astrill_peer'")]
    if len(sections) != 2:
        raise ValueError("The active Astrill profile is incomplete.")
    return "\n" + "\n".join(sections) + "\n"


def store(name, profile):
    name_check(name)
    dest = FAVORITES / name
    if dest.exists() or name.lower() == "installed":
        raise ValueError("Choose a new favorite name.")
    options, dns = parse_profile(io.StringIO(profile.lstrip("\ufeff")))
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "network").touch()
        (base / "delta").mkdir()
        run("uci", "-c", tmp, "-t", str(base / "delta"), "batch",
            input=options + f"\nset network.astrill.filter_dns='{dns}'\ncommit network\n")
        atomic(dest, capture(base))


def matches(manifest):
    return subprocess.run(["sha256sum", "-c", str(manifest)], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0


def recover():
    if PENDING.exists():
        if matches(PENDING):
            PENDING.replace(MANIFEST)
        elif matches(MANIFEST):
            PENDING.unlink()
        else:
            raise ValueError("Settings changed during a switch. Review the saved configurations.")


def switch(name):
    profile = FAVORITES / name_check(name)
    if not profile.is_file():
        raise ValueError("Favorite no longer exists.")
    if not matches(MANIFEST) or any(run("uci", "changes", s) for s in ("network", "firewall", "dhcp")):
        raise ValueError("Review changed or pending router settings before switching.")
    old = NETWORK.read_text()
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "network").write_text(old)
        (base / "delta").mkdir()
        uci = ["uci", "-c", tmp, "-t", str(base / "delta")]
        run(*uci, "batch", input="delete network.astrill\ndelete network.astrill_peer\ncommit network\n")
        with (base / "network").open("a") as out:
            out.write(profile.read_text())
        run(*uci, "batch", input=f"set network.astrill.favorite='{name}'\ncommit network\n")
        new = (base / "network").read_text()
    old_manifest = MANIFEST.read_text()
    new_digest = hashlib.sha256(new.encode()).hexdigest()
    updated = re.sub(r"(?m)^[a-f0-9]{64}(\s+\*?/etc/config/network)$", new_digest + r"\g<1>", old_manifest)
    if new != old and updated == old_manifest:
        raise ValueError("Network baseline unavailable.")
    atomic(PENDING, updated)
    atomic(NETWORK, new)
    PENDING.replace(MANIFEST)
    try:
        run("ubus", "call", "network", "reload")
        run("ifup", "astrill")
        run("/etc/init.d/astrill-filter", "restart")
    except (OSError, subprocess.SubprocessError):
        atomic(PENDING, old_manifest)
        atomic(NETWORK, old)
        PENDING.replace(MANIFEST)
        run("ubus", "call", "network", "reload")
        run("ifup", "astrill")
        run("/etc/init.d/astrill-filter", "restart")
        raise ValueError("Router rejected the change. Previous profile restored.")


def allowlist(raw):
    entries = sorted({s.strip().lower().rstrip(".") for s in raw.splitlines() if s.strip()})
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if len(entries) > 200 or any(len(s) > 253 or not re.fullmatch(label + r"(?:\." + label + r")+", s)
                                 for s in entries):
        raise ValueError("Enter up to 200 domain names, one per line.")
    return entries


def state():
    count = read_json(RUNTIME / "count", {})
    pid = read_json(RUNTIME / "pid", 0)
    try:
        running = b"/usr/lib/astrill/filter.py" in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\x00")
    except (FileNotFoundError, ProcessLookupError):
        running = False
    return dict(names=sorted(p.name for p in FAVORITES.iterdir() if not p.name.startswith(".")),
                active=run("uci", "-q", "get", "network.astrill.favorite"),
                protection=read_json(DATA / "protection", PROTECTION),
                allowed=read_json(DATA / "allow", []), running=running,
                paused=max(0, math.ceil(read_json(RUNTIME / "pause", 0) - time.monotonic())),
                blocked=count.get("count", 0) if count.get("day") == datetime.date.today().isoformat() else 0)


@contextlib.contextmanager
def locked():
    try:
        LOCK.mkdir()
    except FileExistsError:
        raise ValueError("Another router change is in progress. Try again shortly.")
    try:
        recover()
        yield
    finally:
        LOCK.rmdir()


def execute(method, args):
    if method == "controls":
        return state()
    with locked():
        if method == "favorite":
            switch(args["name"])
        elif method == "import_profile":
            store(args["name"], args["profile"])
        elif method == "protection":
            if any(type(args[key]) is not bool for key in ("quad9", "rebind")) or not isinstance(args["domains"], str):
                raise ValueError("Invalid protection settings.")
            value = dict(quad9=args["quad9"], rebind=args["rebind"], denied=allowlist(args["domains"]))
            atomic(DATA / "protection", json.dumps(value))
        elif method == "allow":
            atomic(DATA / "allow", json.dumps(allowlist(args["domains"])))
        elif method in ("pause", "resume"):
            atomic(RUNTIME / "pause", str(time.monotonic() + 600 if method == "pause" else 0))
        else:
            raise ValueError("Unknown operation.")
    return {"ok": True}


def main(argv):
    os.umask(0o077)
    if argv == ["list"]:
        print(json.dumps(METHODS))
        return
    if argv == ["dns"]:
        try:
            servers = run("uci", "-q", "get", "network.astrill.filter_dns")
        except subprocess.CalledProcessError:
            option = run("uci", "-q", "get", "dhcp.lan.dhcp_option")
            if not option.startswith("6,"):
                raise ValueError("Missing original DNS servers.")
            servers = option[2:]
        print(",".join(str(ipaddress.IPv4Address(ip)) for ip in servers.split(",")))
        return
    if len(argv) == 2 and argv[0] == "stage-active":
        with (Path(argv[1]) / "network").open("a") as f:
            f.write(capture(NETWORK.parent))
        return
    if argv == ["remember"]:
        FAVORITES.mkdir(mode=0o700, parents=True, exist_ok=True)
        name = name_check(run("uci", "-q", "get", "network.astrill.favorite"))
        atomic(FAVORITES / name, capture(NETWORK.parent))
        return
    if argv == ["recover"]:
        recover()
        return
    if len(argv) != 2 or argv[0] != "call" or argv[1] not in METHODS:
        sys.exit(1)
    try:
        raw = sys.stdin.buffer.read(32769)
        if len(raw) > 32768:
            raise ValueError("Request too large.")
        args = json.loads(raw or b"{}")
        RUNTIME.mkdir(mode=0o700, exist_ok=True)
        result = execute(argv[1], args)
    except (configparser.Error, UnicodeError, TypeError, KeyError):
        result = {"error": "Invalid profile or input."}
    except ValueError as error:
        # Parser exceptions may contain original input. Do not echo imported values.
        result = {"error": "Check the profile and choose an unused favorite name." if argv[1] == "import_profile" else str(error)}
    except (OSError, subprocess.SubprocessError):
        result = {"error": "Router operation failed. Check installation and router settings."}
    print(json.dumps(result))


if __name__ == "__main__":
    main(sys.argv[1:])
