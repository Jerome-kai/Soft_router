"""Read-only measurements for the protected LAN. No destinations or query logs."""
import datetime as dt
import gzip
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import statistics
import subprocess
import sys
import time
import threading
import zlib

from settings import DATA, RUNTIME, atomic, read_json

TABLE = "astrill_usage"
HISTORY = DATA / "monitor.json.gz"
LEGACY_HISTORY = DATA / "monitor.json"
LIVE = RUNTIME / "monitor.json"
REPORT = RUNTIME / "statistics.json"
NAS = Path("/usr/lib/astrill-nas")
MINUTE = 60
DAY = 86400


def cmd(*args, **kwargs):
    return subprocess.run(args, text=True, capture_output=True, timeout=10, **kwargs)


def output(*args):
    result = cmd(*args, check=True)
    return result.stdout.strip()


def interface(name):
    return json.loads(output("ubus", "call", "network.interface." + name, "status"))


def rules(lan, generation):
    if not isinstance(lan, str) or not re.fullmatch(r"[\w.-]{1,15}", lan):
        raise ValueError("LAN device unavailable")
    return f'''table inet {TABLE} {{
 comment "astrill-{generation}"
 set uploads {{ type ipv4_addr; flags dynamic,timeout; timeout 7d; size 4096; counter; }}
 set downloads {{ type ipv4_addr; flags dynamic,timeout; timeout 7d; size 4096; counter; }}
 chain account {{
  type filter hook forward priority 10; policy accept;
  iifname "{lan}" oifname "astrill" update @uploads {{ ip saddr counter }}
  iifname "astrill" oifname "{lan}" update @downloads {{ ip daddr counter }}
 }}
}}'''


def counters(lan):
    result = cmd("nft", "-nn", "list", "table", "inet", TABLE)
    table = result.stdout
    if result.returncode == 0 and not re.search(r'comment "astrill-[a-f0-9]+"', table):
        raise ValueError("Counter table is owned by another configuration")
    if result.returncode or f'iifname "{lan}" oifname "astrill"' not in table:
        generation = secrets.token_hex(8)
        replace = f"delete table inet {TABLE}\n" if result.returncode == 0 else ""
        cmd("nft", "-f", "-", input=replace + rules(lan, generation), check=True)
        return generation, {}
    return parse_counters(table)


def parse_counters(table):
    generation = re.search(r'comment "astrill-([a-f0-9]+)"', table)
    if not generation:
        raise ValueError("Unknown counter table")
    rows = {}
    for index, name in enumerate(("uploads", "downloads")):
        section = re.search(r"\bset " + name + r" \{(.*?)\n\s*\}\s*\n", table, re.S)
        if not section:
            raise ValueError("Counter set unavailable")
        for ip, size in re.findall(r"(\d+(?:\.\d+){3})\s+(?:[^,{}]*?\s+)?counter packets \d+ bytes (\d+)", section[1]):
            rows.setdefault(ip, [0, 0])[index] = int(size)
    return generation[1], rows


def identities(lan):
    devices = {}
    try:
        leases = Path("/tmp/dhcp.leases").read_text().splitlines()
    except FileNotFoundError:
        leases = []
    for line in leases:
        parts = line.split()
        if not parts or not parts[0].isdigit() or 0 < int(parts[0]) < time.time():
            continue
        if len(parts) >= 4 and re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", parts[1]):
            devices[parts[2]] = [parts[1].lower(), parts[3][:80] if parts[3] != "*" else ""]
    for ip, mac in re.findall(r"(?m)^([\d.]+) .*?lladdr ([0-9a-f:]{17})\b", cmd("ip", "-4", "neigh", "show", "dev", lan).stdout):
        old = devices.get(ip, [])
        if not old or old[0] != mac:
            devices[ip] = [mac, ""]
    return devices


def add_usage(state, now, generation, rows, devices):
    date = dt.date.fromtimestamp(now).isoformat()
    days = state.setdefault("days", {})
    day = days.setdefault(date, {})
    previous = state.get("counters", {}) if generation == state.get("generation") else {}
    total = 0
    for ip, values in rows.items():
        before = previous.get(ip, [0, 0, ""])
        identity, name = devices.get(ip, [ip, ""])
        # Put bytes spanning a known address reassignment in an IP-only bucket.
        key = ip if before[2] and identity != before[2] else identity
        delta = [v - b if v >= b else v for v, b in zip(values, before)]
        if any(delta):
            entry = day.setdefault(key, [0, 0, "", ip])
            entry[0] += delta[0]
            entry[1] += delta[1]
            if name and key == identity:
                entry[2] = name
            entry[3] = ip
            total += sum(delta)
        rows[ip] = [*values, identity]
    state["generation"], state["counters"] = generation, rows
    cutoff = (dt.date.fromtimestamp(now) - dt.timedelta(days=34)).isoformat()
    state["days"] = {d: v for d, v in days.items() if cutoff <= d <= date}
    return total


def usage_periods(days, now):
    today = dt.date.fromtimestamp(now)
    periods = {}
    ordered = sorted(days.items())
    end = today.isoformat()
    for label, start in (("today", today), ("week", today - dt.timedelta(days=today.weekday())),
                         ("month", today.replace(day=1))):
        rows = {}
        begin = start.isoformat()
        for date, entries in ordered:
            if begin <= date <= end:
                for key, (up, down, name, ip) in entries.items():
                    item = rows.get(key)
                    if item is None:
                        rows[key] = dict(id=key, name=name, up=up, down=down, ip=ip)
                    else:
                        item["up"] += up
                        item["down"] += down
                        item["ip"] = ip
                        if name:
                            item["name"] = name
        periods[label] = sorted(rows.values(), key=lambda r: r["up"] + r["down"], reverse=True)
    return periods


def probe():
    # Bind before connect. A router-originated probe must also follow the VPN.
    # TCP connect measures round-trip latency without sending application data.
    for address in ("1.1.1.1", "9.9.9.9"):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(2)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"astrill\0")
                start = time.monotonic()
                sock.connect((address, 443))
                return round((time.monotonic() - start) * 1000, 1), address
            except OSError:
                continue
    return None, None


def connectivity():
    rtt, target = probe()
    if rtt is not None:
        return "online", rtt, target
    try:
        wan = interface("wan").get("up")
    except (OSError, ValueError, subprocess.SubprocessError):
        wan = None
    if wan is False:
        return "wan-down", None, None
    if wan is None:
        return "unknown", None, None
    if not Path("/sys/class/net/astrill").exists():
        return "tunnel-down", None, None
    return "vpn-unreachable", None, None


def record(state, now, status, rtt, target, rate, sqm):
    samples = state.setdefault("samples", [])
    last = samples[-1] if samples else None
    events = state.setdefault("events", [])
    gap = not last or not 0 < now - last[0] <= 150
    if events and events[-1]["end"] is None and (status != events[-1]["reason"] or gap):
        events[-1]["end"] = last[0] if gap and last else now
        events[-1]["gap"] = gap or status == "unknown"
    if status not in ("online", "unknown") and (not events or events[-1]["end"] is not None):
        events.append(dict(start=now, end=None, reason=status))
    samples.append([now, status, rtt, target, rate, sqm])
    state["samples"] = [s for s in samples if now - DAY <= s[0] <= now][-1500:]
    state["events"] = [e for e in events if e["end"] is None or e["end"] >= now - 35 * DAY][-512:]


def latency_summary(samples):
    groups = {}
    for _, _, rtt, target, rate, sqm in samples:
        if rtt is None or rate is None:
            continue
        key = (target, sqm)
        buckets = groups.setdefault(key, [[], []])
        if rate < 1:
            buckets[0].append(rtt)
        elif rate >= 5:
            buckets[1].append(rtt)
    return [dict(target=k[0], sqm=k[1], idle=statistics.median(a) if a else None,
                 busy=statistics.median(b) if b else None, idleCount=len(a), busyCount=len(b))
            for k, (a, b) in groups.items()]


def smart(device):
    for mode in ([], ["-d", "sat"]):
        p = cmd("smartctl", "-j", "-n", "standby", "-H", "-A", *mode, device)
        try:
            data = json.loads(p.stdout)
        except ValueError:
            continue
        passed = data.get("smart_status", {}).get("passed")
        temp = data.get("temperature", {}).get("current")
        if type(passed) is bool or isinstance(temp, (int, float)):
            return passed, temp
        if data.get("power_mode") in ("STANDBY", "SLEEP") or "STANDBY MODE" in p.stdout.upper():
            break
    return None, None


def disk_health():
    if not (NAS / "setup.py").exists():
        return []
    if str(NAS) not in sys.path:
        sys.path.insert(0, str(NAS))
    import setup as nas
    from volumes import volume
    found = None
    disks = []
    for slot in (1, 2):
        uuid = nas.get(f"fstab.astrill_disk{slot}.uuid").lower()
        if not uuid:
            continue
        if found is None:
            found = nas.drives()
        row = dict(slot=slot, warnings=[], smart=None, temp=None)
        disks.append(row)
        try:
            with volume(slot, uuid, found) as (fd, disk):
                info = os.fstatvfs(fd)
                row.update(free=info.f_bavail * info.f_frsize, total=info.f_blocks * info.f_frsize)
                if info.f_blocks and info.f_bavail / info.f_blocks < .1:
                    row["warnings"].append("Low space (under 10% free)")
                try:
                    row["smart"], row["temp"] = smart("/dev/" + disk.name)
                except (OSError, subprocess.SubprocessError):
                    pass
        except (OSError, ValueError, subprocess.SubprocessError):
            row["warnings"].append("Assigned USB drive unavailable")
        if row["smart"] is False:
            row["warnings"].append("SMART health check failed")
        if row["temp"] is not None and row["temp"] >= 55:
            row["warnings"].append("Temperature at or above 55 °C")
    return disks


def sample(state, now):
    elapsed = now - state.get("usageAt", now)
    rate = None
    usage_ok = True
    try:
        lan = interface("lan")["l3_device"]
        generation, rows = counters(lan)
        same = generation == state.get("generation")
        # Keep identity resolution current even for idle IPs when any clients exist.
        delta = add_usage(state, now, generation, rows, identities(lan) if rows else {})
        if same and 0 < elapsed <= 150:
            rate = round(delta * 8 / elapsed / 1e6, 3)
        state["usageAt"] = now
    except (OSError, KeyError, ValueError, subprocess.SubprocessError):
        usage_ok = False
    status, rtt, target = connectivity()
    sqm = "unknown"
    try:
        queues = output("tc", "qdisc", "show", "dev", "astrill")
        sqm = "cake" if "qdisc cake " in queues else "other/off"
    except (OSError, subprocess.SubprocessError):
        pass
    record(state, now, status, rtt, target, rate, sqm)
    if not 0 <= now - state.get("diskAt", 0) < 900:
        try:
            disks = disk_health()
        except (OSError, ValueError, subprocess.SubprocessError):
            disks = [dict(slot=None, warnings=["Drive health check unavailable"])]
        for d in disks:
            prior = next((v for v in state.get("disks", []) if v["slot"] == d["slot"]), {})
            if d["warnings"] != prior.get("warnings", []):
                message = ", ".join(d["warnings"]) or "previous alerts no longer reported"
                alert = f"NAS health (slot {d['slot']}): {message}"
                try:
                    cmd("logger", "-t", "astrill-monitor", "-p", "daemon.warning", alert, check=True)
                except (OSError, subprocess.SubprocessError):
                    print(alert, file=sys.stderr, flush=True)
        state.update(disks=disks, diskAt=now)
    samples = state["samples"]
    observed = [s for s in samples if s[1] != "unknown"]
    days = state.get("days", {})
    daily = [[day, sum(r[0] for r in entries.values()), sum(r[1] for r in entries.values())]
             for day, entries in sorted(days.items(), reverse=True)]
    return dict(at=now, usageOK=usage_ok, periods=usage_periods(days, now), daily=daily,
                latest=samples[-1], recent=samples[-30:], latency=latency_summary(samples),
                monitored=len(observed), online=sum(s[1] == "online" for s in observed),
                events=state["events"][-50:][::-1], disks=state.get("disks", []), diskAt=state.get("diskAt"))


def load_state():
    for path in (LIVE, HISTORY, LEGACY_HISTORY):
        try:
            if path == HISTORY:
                with gzip.open(path, "rt", encoding="utf-8") as stream:
                    state = json.load(stream)
            else:
                state = read_json(path, None)
            if isinstance(state, dict):
                return state
        except FileNotFoundError:
            pass
        except (ValueError, OSError, EOFError, zlib.error) as error:
            print(f"Cannot read monitor history {path.name}: {error}", file=sys.stderr, flush=True)
    return {}


def checkpoint(encoded):
    try:
        atomic(HISTORY, gzip.compress(encoded.encode(), compresslevel=1, mtime=0))
    except OSError as error:
        print(f"Cannot checkpoint monitor history: {error}", file=sys.stderr, flush=True)
        return False
    # The first successful checkpoint completes migration from the plain JSON file.
    try:
        LEGACY_HISTORY.unlink(missing_ok=True)
    except OSError as error:
        print(f"Cannot remove old monitor checkpoint: {error}", file=sys.stderr, flush=True)
    return True


def serve():
    for folder in (DATA, RUNTIME):
        folder.mkdir(mode=0o700, exist_ok=True)
    state = load_state()
    # A disk may have been unplugged while the collector or router was off.
    state.pop("diskAt", None)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    next_save = time.monotonic() + 1800
    unsaved = False
    save_ok = True
    encoded = None
    try:
        while not stop.is_set():
            start = time.monotonic()
            now = int(time.time())
            # On an R5C without an RTC battery, NTP may correct the clock after boot.
            if state.get("samples") and now < state["samples"][-1][0]:
                stop.wait(MINUTE)
                continue
            report = sample(state, now)
            encoded = json.dumps(state, separators=(",", ":"))
            atomic(LIVE, encoded)
            unsaved = True
            if start >= next_save:
                save_ok = checkpoint(encoded)
                unsaved = not save_ok
                next_save = start + (1800 if save_ok else 300)
            report["checkpointOK"] = save_ok
            atomic(REPORT, json.dumps(report, separators=(",", ":")))
            stop.wait(max(1, MINUTE - (time.monotonic() - start)))
    finally:
        if unsaved:
            checkpoint(encoded)


if __name__ == "__main__":
    serve()
