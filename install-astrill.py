#!/usr/bin/env python3
"""Configure a dedicated OpenWrt 25.12 NanoPi R4S over its LAN SSH connection."""

import argparse
import base64
import binascii
import configparser
import ipaddress
from pathlib import Path
import re
import subprocess
import sys


def vpn_key(section, name):
    value = section.get(name, "").strip()
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        raw = b""
    if len(raw) != 32 or raw == bytes(32):
        raise ValueError(f"Missing or invalid {name} in the profile")
    return base64.b64encode(raw).decode("ascii")


def entries(section, name):
    return [item.strip() for item in section.get(name, "").split(",") if item.strip()]


def integer(section, name, low, high, default):
    value = int(section.get(name, str(default)))
    if not low <= value <= high:
        raise ValueError(f"{name} is outside its valid range")
    return value


def read_profile(path):
    parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#", ";"))
    with path.open(encoding="utf-8-sig") as stream:
        parser.read_file(stream)
    if set(parser.sections()) != {"Interface", "Peer"} or parser.defaults():
        raise ValueError("Expected one Interface and one Peer in a WireGuard export")
    iface, peer = parser["Interface"], parser["Peer"]
    for section, supported in [
        (iface, {"privatekey", "address", "dns", "mtu", "listenport"}),
        (peer, {"publickey", "presharedkey", "endpoint", "allowedips", "persistentkeepalive"}),
    ]:
        if set(section) - supported:
            raise ValueError(f"Unsupported directive in [{section.name}]. Use an original Astrill export")

    addresses = [ipaddress.ip_interface(x) for x in entries(iface, "Address")]
    addresses = [str(x) for x in addresses if x.version == 4]
    if not addresses:
        raise ValueError("Profile needs an IPv4 tunnel address")
    allowed = [ipaddress.ip_network(x, strict=False) for x in entries(peer, "AllowedIPs")]
    if list(ipaddress.collapse_addresses(x for x in allowed if x.version == 4)) != [ipaddress.ip_network("0.0.0.0/0")]:
        raise ValueError("Select a full-tunnel profile covering all IPv4 addresses")
    host, separator, port = peer.get("Endpoint", "").rpartition(":")
    labels = host.rstrip(".").split(".")
    if not separator or len(host) > 254 or not all(
        re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label) for label in labels
    ):
        raise ValueError("Endpoint must be an IPv4 address or DNS hostname with a port")
    if not port.isascii() or not port.isdigit() or not 1 <= int(port) <= 65535:
        raise ValueError("Invalid WireGuard endpoint port")
    dns = [ipaddress.ip_address(x) for x in entries(iface, "DNS")]
    dns = [str(x) for x in dns if x.version == 4]
    # DHCP advertises these directly. The forwarding firewall also covers DNS traffic.
    dns = dns or ["1.1.1.1"]
    options = [
        "set network.astrill=interface",
        "set network.astrill.proto=wireguard",
        f"set network.astrill.private_key='{vpn_key(iface, 'PrivateKey')}'",
        f"set network.astrill.mtu='{integer(iface, 'MTU', 576, 9000, 1420)}'",
        *[f"add_list network.astrill.addresses='{addr}'" for addr in addresses],
        "set network.astrill_peer=wireguard_astrill",
        f"set network.astrill_peer.public_key='{vpn_key(peer, 'PublicKey')}'",
        f"set network.astrill_peer.endpoint_host='{host}'",
        f"set network.astrill_peer.endpoint_port='{int(port)}'",
        f"set network.astrill_peer.persistent_keepalive='{integer(peer, 'PersistentKeepalive', 0, 65535, 25)}'",
        "add_list network.astrill_peer.allowed_ips='0.0.0.0/0'",
        "set network.astrill_peer.route_allowed_ips='0'",
    ]
    if "ListenPort" in iface:
        options.append(f"set network.astrill.listen_port='{integer(iface, 'ListenPort', 0, 65535, 0)}'")
    if "PresharedKey" in peer:
        options.append(f"set network.astrill_peer.preshared_key='{vpn_key(peer, 'PresharedKey')}'")
    return "\n".join(options), ",".join(dns)


COMMON = r"""
set -eu
umask 077
die() { echo "$1" >&2; exit 1; }
[ "$(cat /tmp/sysinfo/board_name)" = "friendlyarm,nanopi-r4s" ] || die "Expected a standard NanoPi R4S."
. /etc/openwrt_release
case "$DISTRIB_ID/$DISTRIB_RELEASE" in OpenWrt/25.12.*) ;; *) die "Expected official OpenWrt 25.12.x." ;; esac
"""

MUTATE = r"""
lock=/tmp/astrill-install.lock
mkdir "$lock" || die "An install is active. If a previous session was interrupted, reboot before retrying."
stage=$(mktemp -d)
backup=/root/astrill-before-install
cleanup() { rm -rf "$stage"; rmdir "$lock"; }
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
for pkg in firewall network dhcp; do
    [ -z "$(uci changes "$pkg")" ] || die "Apply or discard pending LuCI edits before continuing."
done
# Replace each config by rename on the same filesystem. The baseline survives a power loss.
put_config() {
    cp "$1/$2" "/etc/config/.astrill-$2"
    chmod 600 "/etc/config/.astrill-$2"
    mv -f "/etc/config/.astrill-$2" "/etc/config/$2"
}
schedule_reboot() {
    sync
    echo "Router will reboot. Renew the wired client's DHCP lease after it returns."
    (trap '' HUP; sleep 3; reboot) </dev/null >/dev/null 2>&1 &
}
"""

INSTALL = r"""
[ "$(uci -q get network.wan.proto)" = dhcp ] || die "This build expects a DHCP uplink."
[ "$(uci -q get network.lan.proto)" = static ] || die "Expected a static LAN address."
[ "$(uci -q get dhcp.lan.interface)" = lan ] || die "Expected the stock LAN DHCP configuration."
[ "$(uci -q get dhcp.lan.ignore || echo 0)" != 1 ] || die "Enable LAN DHCP first."
# This appliance starts from the stock firewall. Refreshes always use the original baseline.
if [ ! -d "$backup" ]; then
    cmp -s /etc/config/firewall /rom/etc/config/firewall || die "Start with a fresh OpenWrt firewall configuration."
    [ "$(uci -q get 'firewall.@forwarding[0].src')" = lan ] &&
    [ "$(uci -q get 'firewall.@forwarding[0].dest')" = wan ] &&
    ! uci -q get 'firewall.@forwarding[1]' >/dev/null || die "Expected stock LAN-to-WAN forwarding."
    [ -z "$(uci -q get dhcp.lan.dhcp_option || true)" ] || die "Expected stock DHCP options."
    for section in astrill astrill_peer astrill_route astrill_clients; do
        ! uci -q get "network.$section" >/dev/null || die "A conflicting network section exists."
    done
    mkdir -p "$backup.new"
    for pkg in firewall network dhcp; do cp "/etc/config/$pkg" "$backup.new/$pkg"; done
    mv "$backup.new" "$backup"
fi
if [ -f "$backup/applied.sha256" ]; then
    sha256sum -c "$backup/applied.sha256" >/dev/null ||
        die "Router settings have changed since install. Save those edits before using --restore."
fi
if ! command -v wg >/dev/null || [ ! -x /lib/netifd/proto/wireguard.sh ]; then
    apk update
    apk add wireguard-tools
fi
__UI__
mkdir "$stage/delta"
for pkg in firewall network dhcp; do cp "$backup/$pkg" "$stage/$pkg"; done
# Use private staged copies. No key appears on the SSH command line or in the log.
uci -c "$stage" -t "$stage/delta" batch <<'UCI'
__PROFILE__
set network.astrill_route=route
set network.astrill_route.interface='astrill'
set network.astrill_route.target='0.0.0.0/0'
set network.astrill_route.table='51820'
set network.astrill_clients=rule
set network.astrill_clients.in='lan'
set network.astrill_clients.lookup='51820'
set network.astrill_clients.priority='10000'
set firewall.astrill=zone
set firewall.astrill.name='astrill'
add_list firewall.astrill.network='astrill'
set firewall.astrill.family='ipv4'
set firewall.astrill.input='REJECT'
set firewall.astrill.output='ACCEPT'
set firewall.astrill.forward='REJECT'
set firewall.astrill.masq='1'
set firewall.astrill.mtu_fix='1'
set firewall.@forwarding[0].dest='astrill'
set firewall.@defaults[0].forward='REJECT'
set firewall.@defaults[0].flow_offloading='0'
set firewall.@defaults[0].flow_offloading_hw='0'
set firewall.astrill_dns=rule
set firewall.astrill_dns.name='Reject LAN DNS to router'
set firewall.astrill_dns.src='lan'
set firewall.astrill_dns.dest_port='53'
add_list firewall.astrill_dns.proto='udp'
add_list firewall.astrill_dns.proto='tcp'
set firewall.astrill_dns.target='REJECT'
add_list dhcp.lan.dhcp_option='6,__DNS__'
set dhcp.lan.ra='disabled'
set dhcp.lan.dhcpv6='disabled'
set dhcp.lan.ndp='disabled'
commit firewall
commit network
commit dhcp
UCI
uci -q -c "$stage" -t "$stage/delta" delete network.lan.ip6assign || true
uci -c "$stage" -t "$stage/delta" commit network
# Apply on boot so existing direct-WAN conntrack sessions are cleared.
mkdir "$stage/previous"
for pkg in firewall network dhcp; do cp "/etc/config/$pkg" "$stage/previous/$pkg"; done
for pkg in firewall network dhcp; do put_config "$stage" "$pkg"; done
if ! fw4 check; then
    for pkg in network dhcp firewall; do put_config "$stage/previous" "$pkg"; done
    die "Firewall validation failed. Previous settings were restored."
fi
sha256sum /etc/config/firewall /etc/config/network /etc/config/dhcp > "$backup/applied.sha256.new"
mv "$backup/applied.sha256.new" "$backup/applied.sha256"
schedule_reboot
"""

RESTORE = r"""
[ -d "$backup" ] || die "No pre-install backup on this router."
for pkg in network dhcp firewall; do
    [ -s "$backup/$pkg" ] || die "Backup incomplete."
done
for pkg in network dhcp firewall; do put_config "$backup" "$pkg"; done
fw4 check
rm -f "$backup/applied.sha256"
# A later install captures the settings in effect at that time.
mv "$backup" "$(mktemp -d /root/astrill-restored.XXXXXX)/original"
schedule_reboot
"""

STATUS = r"""
echo "Handshake and transfer counters:"
wg show astrill || die "Tunnel is down. Check WAN connectivity and the selected profile."
echo "Client routing table:"
ip -4 route show table 51820
echo "LAN forwarding destination:"
uci get 'firewall.@forwarding[0].dest'
"""


VERIFY = r"""
epoch=$(wg show astrill latest-handshakes | awk 'NR == 1 {print $2}')
age=$(( $(date +%s) - ${epoch:-0} ))
[ "${epoch:-0}" -gt 0 ] && [ "$age" -ge 0 ] && [ "$age" -le 180 ] ||
    die "No recent handshake. Check WAN, generate traffic from the LAN and retry."
ip -4 route show table 51820 | grep -Eq '^default .*dev astrill( |$)' ||
    die "The client VPN route is missing."
lan_dev=$(ubus call network.interface.lan status | jsonfilter -e '@.l3_device')
ip -4 rule show | awk -v dev="$lan_dev" '$0 ~ ("iif " dev " ") && /lookup 51820/ { found=1 } END { exit !found }' ||
    die "The LAN policy routing rule is missing."
[ "$(uci -q get 'firewall.@forwarding[0].dest')" = astrill ] ||
    die "Check the LAN forwarding destination."
echo "Recent WireGuard handshake, LAN policy route and VPN forwarding configuration verified."
"""


# Each file has its own path in OpenWrt's LuCI / rpcd layout.
UI_FILES = {
    "acl.json": "/usr/share/rpcd/acl.d/luci-app-astrill.json",
    "astrill.gateway": "/usr/libexec/rpcd/astrill.gateway",
    "dashboard.js": "/www/luci-static/resources/view/astrill/dashboard.js",
    "menu.json": "/usr/share/luci/menu.d/luci-app-astrill.json",
}


def install_ui():
    assets = Path(__file__).resolve().parent / "luci"
    commands = ["""
if ! [ -f /www/cgi-bin/luci ] || ! [ -x /etc/init.d/rpcd ]; then
    apk update
    apk add luci
fi
("""]
    commands.append("umask 022")
    for source, target in UI_FILES.items():
        data = base64.b64encode((assets / source).read_bytes()).decode("ascii")
        mode = "755" if source == "astrill.gateway" else "644"
        commands.extend([
            f"mkdir -p '{target.rsplit('/', 1)[0]}'",
            f"base64 -d > '{target}.new' <<'ASSET'\n{data}\nASSET",
            f"chmod {mode} '{target}.new' && mv -f '{target}.new' '{target}'",
        ])
    commands.append(")\nrm -f /tmp/luci-indexcache*\n")
    return "\n".join(commands)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--router", type=ipaddress.IPv4Address, default="192.168.77.1", help="LAN IP (default 192.168.77.1)")
    modes = cli.add_mutually_exclusive_group(required=True)
    modes.add_argument("--profile", type=Path, help="install or refresh from a local Astrill WireGuard export")
    modes.add_argument("--check", type=Path, help="validate a local profile without contacting a router")
    modes.add_argument("--status", action="store_true", help="show tunnel, route and forwarding status")
    modes.add_argument("--verify", action="store_true", help="verify recent handshake, routing and forwarding configuration")
    modes.add_argument("--install-ui", action="store_true", help="add the LuCI dashboard to an existing Astrill gateway")
    modes.add_argument("--wizard", action="store_true", help="open the graphical installation wizard")
    modes.add_argument("--restore", action="store_true", help="restore pre-install network, firewall and DHCP settings and reboot")
    args = cli.parse_args()
    if args.wizard:
        try:
            from setup_wizard import launch
            return launch(str(args.router))
        except ImportError:
            cli.exit(2, "The wizard needs Python with Tk and setup_wizard.py beside the installer.\n")
    if args.profile or args.check:
        try:
            options, dns = read_profile(args.profile or args.check)
        except (ValueError, OSError, configparser.Error):
            cli.exit(2, "Invalid or unreadable Astrill export. Use one full-tunnel IPv4 WireGuard peer. Check the file path, keys, endpoint and addresses.\n")
        if args.check:
            print(f"Profile passed local checks. LAN DNS via VPN: {dns}")
            return 0
        program = MUTATE + INSTALL.replace("__PROFILE__", options).replace("__DNS__", dns)
    elif args.install_ui:
        program = MUTATE + """
[ "$(uci -q get network.astrill.proto)" = wireguard ] || die "Install the Astrill profile first."
__UI__
/etc/init.d/rpcd restart
echo "Sign in to LuCI and open Services > Astrill VPN."
"""
    elif args.restore:
        remove = "rm -f " + " ".join(UI_FILES.values()) + " /tmp/luci-indexcache*"
        program = MUTATE + RESTORE.replace("schedule_reboot", remove + "\nschedule_reboot")
    else:
        program = VERIFY if args.verify else STATUS
    if args.profile or args.install_ui:
        try:
            program = program.replace("__UI__", install_ui())
        except OSError:
            cli.exit(2, "Missing dashboard files. Download the full project including the luci folder.\n")
    try:
        return subprocess.run(["ssh", "-o", "ConnectTimeout=10", "-T", f"root@{args.router}", "sh -s"], input=COMMON + program, text=True).returncode
    except FileNotFoundError:
        cli.exit(2, "Install the OpenSSH client on this computer first.\n")


if __name__ == "__main__":
    sys.exit(main())
