"""Grant tailnet clients access to the NAS SMB listener through firewall4."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

MANAGED = Path("/etc/astrill-nas-remote")
TEMPLATE = Path("/etc/ksmbd/ksmbd.conf.template")
INCLUDES = Path("/usr/share/nftables.d/chain-pre")
INPUT = 'iifname "tailscale0" tcp dport 445 accept\niifname "tailscale0" drop\n'
FORWARD = 'iifname "tailscale0" drop\noifname "tailscale0" drop\n'
RULES = {"input": INPUT, "forward": FORWARD}


def run(*args, **kw):
    return subprocess.run(args, text=True, check=True, **kw)


def get(key):
    return subprocess.run(["uci", "-q", "get", key], capture_output=True, text=True).stdout.strip()


def atomic(path, content):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        try:
            f.write(content)
            f.close()
            os.chmod(f.name, 0o644)
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def listener(template, enable):
    pattern = r"(?mi)^([ \t]*interfaces[ \t]*=[ \t]*\|INTERFACES\|)(?:[ \t]+tailscale0)?[ \t]*$"
    if len(re.findall(pattern, template)) != 1 or not re.search(
            r"(?mi)^\s*bind interfaces only\s*=\s*yes\s*$", template):
        raise ValueError("Custom SMB listener settings found. Review the ksmbd template first.")
    return re.sub(pattern, r"\1" + (" tailscale0" if enable else ""), template)


def check_shares():
    conf = Path("/etc/ksmbd/ksmbd.conf")
    if not conf.is_symlink() or conf.resolve() != Path("/var/etc/ksmbd/ksmbd.conf").resolve():
        raise ValueError("Install and configure the managed NAS shares first.")
    if get("ksmbd.@globals[0].interface") not in ("", "lan"):
        raise ValueError("Set the SMB interface to LAN in Network Shares.")
    listed = run("uci", "show", "ksmbd", capture_output=True).stdout.splitlines()
    shares = [line.split("=")[0] for line in listed if line.endswith("=share")]
    if not shares or any(section not in ("ksmbd.astrill_disk1", "ksmbd.astrill_disk2") or
                         get(section + ".guest_ok") != "no" or get(section + ".users") != "astrillnas" or
                         get(section + ".force_root") not in ("", "0") for section in shares):
        raise ValueError("Remote access expects password-protected, enrolled Drive1 or Drive2 shares.")


def enable():
    check_shares()
    previous = TEMPLATE.read_text()
    updated = listener(previous, True)
    if get("firewall.@defaults[0].auto_includes") == "0":
        raise ValueError("Firewall4 automatic rule includes are required.")
    if not MANAGED.exists() and (Path("/etc/init.d/tailscale").exists() or Path("/etc/tailscale/tailscaled.state").exists()):
        raise ValueError("An existing Tailscale installation is already managed separately.")
    MANAGED.mkdir(mode=0o700, exist_ok=True)
    for chain, rules in RULES.items():
        folder = INCLUDES / chain
        folder.mkdir(parents=True, exist_ok=True)
        atomic(folder / "01-astrill-private-smb.nft", rules)
    run("fw4", "check")
    run("/etc/init.d/firewall", "reload")
    for chain, rules in RULES.items():
        live = run("nft", "-nn", "list", "chain", "inet", "fw4", chain, capture_output=True).stdout
        if not all(rule in live for rule in rules.splitlines()):
            raise ValueError("Private-access firewall rules are not active.")
    if not Path("/usr/sbin/tailscale").is_file():
        run("apk", "update")
        run("apk", "add", "tailscale")
    run("/etc/init.d/tailscale", "enable")
    run("/etc/init.d/tailscale", "start")
    run("tailscale", "up", "--reset", "--netfilter-mode=off", "--accept-dns=false",
        "--accept-routes=false", "--ssh=false", "--hostname=astrill-nas", "--timeout=5m")
    address = run("tailscale", "ip", "-4", capture_output=True).stdout.strip()
    atomic(TEMPLATE, updated)
    try:
        run("/etc/init.d/ksmbd", "restart")
    except subprocess.CalledProcessError:
        atomic(TEMPLATE, previous)
        run("/etc/init.d/ksmbd", "restart")
        raise
    print(f"From a device on your private tailnet, connect to smb://{address}/Drive1 or /Drive2.")


def disable():
    if not MANAGED.is_dir():
        raise ValueError("No managed NAS remote-access installation.")
    # Disconnect first, including if a later local cleanup step fails.
    if Path("/etc/init.d/tailscale").exists():
        if subprocess.run(["/etc/init.d/tailscale", "running"], capture_output=True).returncode == 0:
            subprocess.run(["tailscale", "down"], check=False)
        run("/etc/init.d/tailscale", "disable")
        run("/etc/init.d/tailscale", "stop")
    atomic(TEMPLATE, listener(TEMPLATE.read_text(), False))
    run("/etc/init.d/ksmbd", "restart")
    for chain in RULES:
        (INCLUDES / chain / "01-astrill-private-smb.nft").unlink(missing_ok=True)
    run("/etc/init.d/firewall", "reload")
    print("Private NAS access is off. Local SMB shares are available.")


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["enable"]:
            enable()
        elif sys.argv[1:] == ["disable"]:
            disable()
        else:
            sys.exit("Expected enable or disable.")
    except (OSError, ValueError, subprocess.CalledProcessError) as err:
        sys.exit(str(err))
