#!/usr/bin/env python3
"""Configure a dedicated NanoPi R5C or R4S gateway over its LAN SSH connection."""

import argparse
import base64
import configparser
import ipaddress
import json
from pathlib import Path
import re
import subprocess
import sys


from firmware import IMAGES, download
from gateway.profile_reader import parse_profile


def read_profile(path):
    with path.open(encoding="utf-8-sig") as stream:
        return parse_profile(stream)


COMMON = r"""
set -eu
umask 077
die() { echo "$1" >&2; exit 1; }
board=$(cat /tmp/sysinfo/board_name)
. /etc/openwrt_release
case "$board/$DISTRIB_ID/$DISTRIB_RELEASE" in
    friendlyarm,nanopi-r4s/OpenWrt/25.12.*) ;;
    friendlyelec,nanopi-r5c/OpenWrt/25.12.5|friendlyarm,nanopi-r5c/OpenWrt/25.12.5) ;;
    *) die "Use the project firmware for the NanoPi R5C or standard R4S." ;;
esac
"""

MUTATE = r"""
lock=/tmp/astrill-install.lock
mkdir "$lock" || die "An install is active. If a previous session was interrupted, reboot before retrying."
stage=$(mktemp -d)
backup=/root/astrill-before-install
recovery=/etc/uci-defaults/99-astrill-rollback
pending=/etc/config/.astrill-pending
cleanup() {
    status=$?
    if [ -d "$pending" ]; then
        sh "$recovery" || echo "Configuration rollback pending. Free space and retry the installer." >&2
        status=1
    fi
    rm -rf "$stage"
    rmdir "$lock"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
if [ -d "$pending" ]; then sh "$recovery"; fi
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

WIFI_STAGE = r"""
wifi_setup=0
if [ "${board##*,}" = nanopi-r5c ] && [ "$auto_wifi" = yes ] && [ ! -e "$backup/wifi-applied" ]; then
    [ -z "$(uci changes wireless)" ] || die "Apply or discard pending wireless changes first."
    set -- /sys/class/ieee80211/*
    [ "$#" = 1 ] && [ -d "$1" ] || die "Expected one detected Wi-Fi radio. Check the card and antennas, or choose wired-only setup."
    iw phy "${1##*/}" info > "$stage/radio"
    grep -Eq '^[[:space:]]*\* AP$' "$stage/radio" &&
    grep -E '2412 MHz' "$stage/radio" | grep -Evq 'disabled|no IR' ||
        die "The Wi-Fi driver must support access-point mode on channel 1. Check the card and regulatory settings."
    [ "$(uci -q get network.lan.device)" = br-lan ] || die "Expected the stock br-lan bridge for wireless LAN clients."
    [ "$(uci -q get wireless.radio0.type)" = mac80211 ] &&
    [ "$(uci -q get wireless.default_radio0.device)" = radio0 ] &&
    [ "$(uci -q get wireless.default_radio0.mode)" = ap ] &&
    [ "$(uci -q get wireless.default_radio0.network)" = lan ] &&
    ! uci -q get 'wireless.@wifi-iface[1]' >/dev/null &&
    ! uci -q get 'wireless.@wifi-device[1]' >/dev/null ||
        die "Expected one factory radio and LAN access point. Keep custom Wi-Fi with wired-only setup."
    cp /etc/config/wireless "$stage/wireless"
    wifi_key=$(hexdump -v -n 12 -e '1/1 "%02x"' /dev/urandom)
    [ "${#wifi_key}" = 24 ] || die "Unable to generate the Wi-Fi password."
    uci -c "$stage" -t "$stage/delta" batch <<WIFI
set wireless.radio0.band='2g'
set wireless.radio0.channel='1'
set wireless.radio0.htmode='HT20'
set wireless.radio0.disabled='0'
set wireless.default_radio0.disabled='0'
set wireless.default_radio0.ssid='Home-Astrill'
set wireless.default_radio0.network='lan'
set wireless.default_radio0.mode='ap'
set wireless.default_radio0.encryption='psk2+ccmp'
set wireless.default_radio0.key='$wifi_key'
commit wireless
WIFI
    wifi_setup=1
fi
"""

WIFI_INFO = r"""
[ -f /root/astrill-before-install/wifi-applied ] || die "This installer has not configured a Wi-Fi network here."
printf 'Wi-Fi name: %s\n' "$(uci get wireless.default_radio0.ssid)"
printf 'Wi-Fi password: %s\n' "$(uci get wireless.default_radio0.key)"
"""

WIFI_VERIFY = r"""
if [ -f /root/astrill-before-install/wifi-applied ]; then
    ssid=$(uci get wireless.default_radio0.ssid)
    up=0
    for iface in $(iw dev | awk '$1 == "Interface" {print $2}'); do
        [ -d "/sys/class/net/$lan_dev/brif/$iface" ] || continue
        info=$(iw dev "$iface" info)
        echo "$info" | grep -Eq '^[[:space:]]*type AP$' || continue
        live_ssid=$(echo "$info" | sed -n 's/^[[:space:]]*ssid //p')
        [ "$live_ssid" != "$ssid" ] || up=1
    done
    [ "$up" = 1 ] || die "Wi-Fi is not up on the protected LAN. Check the radio in LuCI > Network > Wireless, then retry."
    echo "Wi-Fi access point $ssid verified on $lan_dev."
fi
"""

APPLY_CONFIG = r"""
# Apply on boot so existing direct-WAN conntrack sessions are cleared.
packages="firewall network dhcp"
if [ "$wifi_setup" = 1 ]; then packages="$packages wireless"; fi
# Keep rollback files on persistent storage. OpenWrt runs uci-defaults before
# starting networking, including after an unexpected reboot during this install.
rm -rf "$pending.new" "$pending.done"
mkdir "$pending.new"
for pkg in $packages; do cp -p "/etc/config/$pkg" "$pending.new/$pkg"; done
for file in applied.sha256 wireless wifi-applied; do
    if [ -e "$backup/$file" ]; then
        cp -p "$backup/$file" "$pending.new/old-$file"
    else
        touch "$pending.new/absent-$file"
    fi
done
cat > "$pending.new/rollback" <<'ROLLBACK'
#!/bin/sh
pending=/etc/config/.astrill-pending
backup=/root/astrill-before-install
if [ -d "$pending" ]; then
    for pkg in firewall network dhcp wireless; do
        if [ -f "$pending/$pkg" ]; then
            mv -f "$pending/$pkg" "/etc/config/$pkg" || exit 1
        fi
    done
    for file in applied.sha256 wireless wifi-applied; do
        if [ -f "$pending/old-$file" ]; then
            mv -f "$pending/old-$file" "$backup/$file" || exit 1
        elif [ -f "$pending/absent-$file" ]; then
            rm -f "$backup/$file" || exit 1
        fi
    done
    sync
    rm -r "$pending" || exit 1
fi
ROLLBACK
mv "$pending.new/rollback" "$recovery"
sync
mv "$pending.new" "$pending"
sync
if [ "$wifi_setup" = 1 ] && [ ! -f "$backup/wireless" ]; then
    cp /etc/config/wireless "$backup/wireless.new"
    mv "$backup/wireless.new" "$backup/wireless"
fi
for pkg in $packages; do put_config "$stage" "$pkg"; done
fw4 check
/etc/init.d/astrill-filter enable
/etc/init.d/astrill-monitor enable
sha256sum /etc/config/firewall /etc/config/network /etc/config/dhcp > "$backup/applied.sha256.new"
mv "$backup/applied.sha256.new" "$backup/applied.sha256"
if [ "$wifi_setup" = 1 ]; then
    touch "$backup/wifi-applied"
""" + WIFI_INFO + r"""
fi
python3 /usr/lib/astrill/manage.py remember
sync
mv "$pending" "$pending.done"
sync
rm -rf "$pending.done"
rm -f "$recovery"
schedule_reboot
"""

INSTALL = r"""
mkdir "$stage/delta"
""" + WIFI_STAGE + r"""
[ "$(uci -q get network.wan.proto)" = dhcp ] || die "This build expects a DHCP uplink."
[ "$(uci -q get network.lan.proto)" = static ] || die "Expected a static LAN address."
[ "$(uci -q get dhcp.lan.interface)" = lan ] || die "Expected the stock LAN DHCP configuration."
[ "$(uci -q get dhcp.lan.ignore || echo 0)" != 1 ] || die "Enable LAN DHCP first."
# This appliance starts from the stock firewall. Refreshes always use the original baseline.
if [ ! -d "$backup" ]; then
    case "$board" in
        *,nanopi-r5c)
            # The vendor first-boot script sets Reject-IPv6.enabled from WAN IPv6.
            # These are the two resulting stock UCI exports on the pinned image.
            stock=$(uci export firewall | sha256sum)
            case "${stock%% *}" in
                38a33818498329e0ec65a4a9865068936f413ef1039dd59a2b0265d4d1f938db|498c1a3467a3dda4972b2ac8ed50b165d9d016edbb9dd9351d21b8b5c5de2384) ;;
                *) die "Expected the stock R5C firewall from the project SD image." ;;
            esac ;;
        *) cmp -s /etc/config/firewall /rom/etc/config/firewall || die "Start with a fresh OpenWrt firewall configuration." ;;
    esac
    [ "$(uci -q get 'firewall.@forwarding[0].src')" = lan ] &&
    [ "$(uci -q get 'firewall.@forwarding[0].dest')" = wan ] &&
    ! uci -q get 'firewall.@forwarding[1]' >/dev/null || die "Expected stock LAN-to-WAN forwarding."
    [ -z "$(uci -q get dhcp.lan.dhcp_option || true)" ] || die "Expected stock DHCP options."
    for section in astrill astrill_peer astrill_route astrill_clients astrill_dns_policy astrill_lan_guard; do
        ! uci -q get "network.$section" >/dev/null || die "A conflicting network section exists."
    done
    mkdir -p "$backup.new"
    for pkg in firewall network dhcp; do cp "/etc/config/$pkg" "$backup.new/$pkg"; done
    mv "$backup.new" "$backup"
fi
if [ -f /usr/lib/astrill/manage.py ]; then python3 /usr/lib/astrill/manage.py recover; fi
if [ -f "$backup/applied.sha256" ]; then
    sha256sum -c "$backup/applied.sha256" >/dev/null ||
        die "Router settings have changed since install. Save those edits before using --restore."
fi
if ! command -v wg >/dev/null || [ ! -x /lib/netifd/proto/wireguard.sh ]; then
    apk update
    apk add wireguard-tools
fi
__UI__
for pkg in firewall network dhcp; do cp "$backup/$pkg" "$stage/$pkg"; done
active_name=Installed
if [ "__MIGRATE__" = yes ]; then
    python3 /usr/lib/astrill/manage.py stage-active "$stage"
    active_name=$(uci -q get network.astrill.favorite || echo Installed)
    dns=$(python3 /usr/lib/astrill/manage.py dns)
else
    dns='__DNS__'
fi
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
set firewall.astrill_egress=include
set firewall.astrill_egress.type='nftables'
set firewall.astrill_egress.path='/usr/share/astrill/egress.nft'
set firewall.astrill_egress.position='chain-prepend'
set firewall.astrill_egress.chain='forward'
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
set network.astrill_lan_guard=rule
set network.astrill_lan_guard.in='lan'
set network.astrill_lan_guard.priority='10002'
set network.astrill_lan_guard.action='unreachable'
set network.astrill_dns_policy=rule
set network.astrill_dns_policy.out='astrill'
set network.astrill_dns_policy.lookup='51820'
set network.astrill_dns_policy.priority='10001'
set firewall.astrill_filter=redirect
set firewall.astrill_filter.name='Filter LAN DNS'
set firewall.astrill_filter.src='lan'
set firewall.astrill_filter.src_dport='53'
set firewall.astrill_filter.dest_port='5354'
set firewall.astrill_filter.proto='tcp udp'
set firewall.astrill_filter.family='ipv4'
set firewall.astrill_filter.target='DNAT'
add_list dhcp.lan.dhcp_option='6,0.0.0.0'
set dhcp.lan.ra='disabled'
set dhcp.lan.dhcpv6='disabled'
set dhcp.lan.ndp='disabled'
commit firewall
commit network
commit dhcp
UCI
uci -c "$stage" -t "$stage/delta" set "network.astrill.filter_dns=$dns"
uci -c "$stage" -t "$stage/delta" set "network.astrill.favorite=$active_name"
uci -q -c "$stage" -t "$stage/delta" delete network.lan.ip6assign || true
uci -c "$stage" -t "$stage/delta" commit network
""" + APPLY_CONFIG

RESTORE = r"""
[ -d "$backup" ] || die "No pre-install backup on this router."
for pkg in network dhcp firewall; do
    [ -s "$backup/$pkg" ] || die "Backup incomplete."
done
for pkg in network dhcp firewall; do put_config "$backup" "$pkg"; done
if [ -f "$backup/wireless" ]; then put_config "$backup" wireless; fi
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
nft list chain inet fw4 forward | grep -Fq 'drop comment "Astrill LAN egress guard"' ||
    die "Live client egress guard missing. Run --upgrade and verify again."
echo "Live LAN egress guard verified."
echo "Recent WireGuard handshake, LAN policy route and VPN forwarding configuration verified."
""" + WIFI_VERIFY


# Each file has its own path in OpenWrt's LuCI / rpcd layout.
UI_FILES = {
    "statistics.js": "/www/luci-static/resources/view/astrill/statistics.js",
    "astrill.statistics": "/usr/libexec/rpcd/astrill.statistics",
    "acl.json": "/usr/share/rpcd/acl.d/luci-app-astrill.json",
    "astrill.gateway": "/usr/libexec/rpcd/astrill.gateway",
    "dashboard.js": "/www/luci-static/resources/view/astrill/dashboard.js",
    "menu.json": "/usr/share/luci/menu.d/luci-app-astrill.json",
}


GATEWAY_FILES = {
    "astrill-filter.init": "/etc/init.d/astrill-filter",
    "astrill.settings": "/usr/libexec/rpcd/astrill.settings",
    "manage.py": "/usr/lib/astrill/manage.py",
    "settings.py": "/usr/lib/astrill/settings.py",
    "profile_reader.py": "/usr/lib/astrill/profile_reader.py",
    "monitor.py": "/usr/lib/astrill/monitor.py",
    "astrill-monitor.init": "/etc/init.d/astrill-monitor",
    "filter.py": "/usr/lib/astrill/filter.py",
    "egress.nft": "/usr/share/astrill/egress.nft",
    "adaway.hosts": "/usr/share/astrill/adaway.hosts",
}


def install_ui():
    project = Path(__file__).resolve().parent
    commands = ["""
if ! python3 -c 'import dns.query, socketserver' 2>/dev/null; then
    apk update
    apk add python3 python3-dns
fi
if ! [ -f /www/cgi-bin/luci ] || ! [ -x /etc/init.d/rpcd ]; then
    apk update
    apk add luci
fi
if [ ! -f /usr/share/luci/menu.d/luci-app-sqm.json ] || [ ! -x /usr/lib/sqm/run.sh ]; then
    apk update
    apk add luci-app-sqm sqm-scripts
fi
if [ -f /usr/lib/astrill-nas/setup.py ] && ! command -v smartctl >/dev/null; then
    apk update
    apk add smartmontools
fi
("""]
    commands.append("umask 022")
    sources = [(project / "luci" / name, path) for name, path in UI_FILES.items()]
    sources += [(project / "gateway" / name, path) for name, path in GATEWAY_FILES.items()]
    sources.append((project / "nas/volumes.py", "/usr/lib/astrill-nas/volumes.py"))
    for source, target in sources:
        data = base64.encodebytes(source.read_bytes()).decode("ascii").rstrip()
        mode = "755" if target.startswith(("/etc/init.d/", "/usr/libexec/rpcd/")) else "644"
        commands.extend([
            f"mkdir -p '{target.rsplit('/', 1)[0]}'",
            f"base64 -d > '{target}.new' <<'ASSET'\n{data}\nASSET",
            f"chmod {mode} '{target}.new' && mv -f '{target}.new' '{target}'",
        ])
    commands.append(")\nrm -f /tmp/luci-indexcache*\n")
    return "\n".join(commands)


def install_nas():
    source = Path(__file__).resolve().parent / "nas" / "setup.py"
    encoded = base64.encodebytes(source.read_bytes()).decode("ascii").rstrip()
    return MUTATE + """
[ -s "$backup/applied.sha256" ] || die "Set up the Astrill gateway before adding NAS support."
if [ -x /etc/init.d/samba4 ]; then
    case "$board" in
        *,nanopi-r5c)
            if /etc/init.d/samba4 enabled || /etc/init.d/samba4 running; then
                die "Stop and disable the bundled samba4 service under System > Startup before enrolling private shares."
            fi ;;
        *) die "An existing Samba installation already manages SMB. Use its share settings." ;;
    esac
fi
[ ! -f /etc/hotplug.d/mount/60-ksmbd ] || die "Disable automatic guest drive sharing before adding private shares."
apk update
apk add smartmontools block-mount blkid kmod-usb-storage kmod-usb-storage-uas kmod-fs-ext4 kmod-fs-exfat kmod-nls-utf8 python3 shadow-useradd ksmbd-server luci-app-ksmbd
mkdir -p /usr/lib/astrill-nas /var/lock
base64 -d > /usr/lib/astrill-nas/setup.py.new <<'NAS_HELPER'
__NAS_HELPER__
NAS_HELPER
mv -f /usr/lib/astrill-nas/setup.py.new /usr/lib/astrill-nas/setup.py
[ -e /etc/config/fstab ] || touch /etc/config/fstab
rm -f /tmp/luci-indexcache*
echo "NAS tools installed. Opening drive setup."
""".replace("__NAS_HELPER__", encoded)


def nas_addon(files):
    if "backup.py" in files:
        files = {"volumes.py": "/usr/lib/astrill-nas/volumes.py", **files}
    base = Path(__file__).resolve().parent / "nas"
    steps = [MUTATE, """
[ -f /usr/lib/astrill-nas/setup.py ] || die "Run --install-nas and enroll your drives first."
"""]
    for source, target in files.items():
        payload = base64.encodebytes((base / source).read_bytes()).decode("ascii")
        mode = "755" if target.startswith(("/etc/init.d/", "/usr/libexec/rpcd/")) else "644"
        steps.append(f"""(
umask 022
mkdir -p '{target.rsplit('/', 1)[0]}'
base64 -d > '{target}.new' <<'ASSET'
{payload}ASSET
chmod {mode} '{target}.new'
mv -f '{target}.new' '{target}'
)
""")
    return "".join(steps)


def enable_backups():
    return nas_addon({
        "backup.py": "/usr/lib/astrill-nas/backup.py",
        "backup-rpc": "/usr/libexec/rpcd/astrill.backups",
        "backup-acl.json": "/usr/share/rpcd/acl.d/astrill-backups.json",
        "backup-menu.json": "/usr/share/luci/menu.d/astrill-backups.json",
        "backups.js": "/www/luci-static/resources/view/astrill/backups.js",
    }) + """
if ! command -v restic >/dev/null; then apk update; apk add restic; fi
python3 /usr/lib/astrill-nas/backup.py enable
rm -f /tmp/luci-indexcache*
/etc/init.d/rpcd restart
echo "Backups enabled. The first copy runs on the next half-hour. Sign into LuCI > Services > NAS backups."
echo "Keep a private recovery copy of /etc/astrill-nas-backup/restic.password. See the restore guide."
"""


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--router", type=ipaddress.IPv4Address, default="192.168.77.1", help="LAN IP (default 192.168.77.1)")
    modes = cli.add_mutually_exclusive_group(required=True)
    modes.add_argument("--download-firmware", choices=IMAGES, help="download and verify the microSD image for this board")
    cli.add_argument("--directory", type=Path, help="existing destination folder for --download-firmware (default: here)")
    modes.add_argument("--profile", type=Path, help="install or refresh from a local Astrill WireGuard export")
    modes.add_argument("--check", type=Path, help="validate a local profile without contacting a router")
    modes.add_argument("--wifi-info", action="store_true", help="show the managed Wi-Fi name and password over SSH")
    cli.add_argument("--wired-only", action="store_true", help="skip Wi-Fi setup with --profile on R5C")
    modes.add_argument("--status", action="store_true", help="show tunnel, route and forwarding status")
    modes.add_argument("--verify", action="store_true", help="verify recent handshake, routing and forwarding configuration")
    modes.add_argument("--upgrade", action="store_true", help="upgrade an installed gateway and reboot, keeping the current profile")
    modes.add_argument("--save-favorite", type=Path, help="save an Astrill export on the gateway over SSH")
    cli.add_argument("--name", help="favorite name for --save-favorite")
    modes.add_argument("--install-nas", action="store_true", help="add optional LAN file sharing and enroll up to two USB drives")
    modes.add_argument("--enable-backup-history", action="store_true", help="share completed snapshots read-only over SMB")
    modes.add_argument("--disable-backup-history", action="store_true", help="stop sharing historical snapshots")
    modes.add_argument("--enable-backups", action="store_true", help="configure nightly Drive1 snapshots on Drive2")
    modes.add_argument("--disable-backups", action="store_true", help="pause the backup schedule and retain snapshots")
    modes.add_argument("--backup-now", action="store_true", help="take a Drive1 snapshot now")
    modes.add_argument("--list-backups", action="store_true", help="list completed snapshots on Drive2")
    modes.add_argument("--recover-backup", metavar="SNAPSHOT_ID", help="download a snapshot to a new local tar file")
    cli.add_argument("--output", type=Path, help="new tar file for --recover-backup")
    modes.add_argument("--install-remote-access", action="store_true", help="enable private Tailscale access to SMB")
    modes.add_argument("--allow-remote-dashboard", type=ipaddress.IPv4Address, metavar="ADMIN_TAILSCALE_IP", help="allow LuCI HTTPS from one tailnet device")
    modes.add_argument("--disable-remote-dashboard", action="store_true", help="remove tailnet dashboard access and keep file sharing")
    modes.add_argument("--disable-remote-access", action="store_true", help="disconnect the managed Tailscale NAS endpoint")
    modes.add_argument("--install-ui", action="store_true", help="add the LuCI dashboard to an existing Astrill gateway")
    modes.add_argument("--wizard", action="store_true", help="open the graphical installation wizard")
    modes.add_argument("--restore", action="store_true", help="restore pre-install network, firewall and DHCP settings and reboot")
    args = cli.parse_args()
    if (args.name is not None) != bool(args.save_favorite):
        cli.error("Use --name with --save-favorite.")
    if bool(args.output) != bool(args.recover_backup):
        cli.error("Use --output with --recover-backup.")
    if args.recover_backup and not re.fullmatch("[a-f0-9]{8,64}", args.recover_backup):
        cli.error("Choose a hexadecimal snapshot ID from --list-backups.")
    if args.wired_only and not args.profile:
        cli.error("Use --wired-only with --profile.")
    if args.directory is not None and not args.download_firmware:
        cli.error("Use --directory with --download-firmware.")
    if args.download_firmware:
        try:
            image = download(args.download_firmware, args.directory or Path.cwd())
        except (OSError, ValueError) as error:
            cli.exit(1, f"Firmware download failed: {error}\n")
        print(f"Verified microSD image: {image.resolve()}")
        return 0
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
        program = MUTATE + ("auto_wifi=no\n" if args.wired_only else "auto_wifi=yes\n") + INSTALL.replace("__MIGRATE__", "no").replace("__PROFILE__", options).replace("__DNS__", dns)
    elif args.wifi_info:
        program = WIFI_INFO
    elif args.upgrade:
        program = MUTATE + """
[ -s "$backup/applied.sha256" ] || die "Install an Astrill profile first."
auto_wifi=no
""" + INSTALL.replace("__MIGRATE__", "yes").replace("__PROFILE__", "")
    elif args.save_favorite:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", args.name):
            cli.error("Invalid favorite name.")
        try:
            read_profile(args.save_favorite)
            profile = args.save_favorite.read_text(encoding="utf-8-sig")
        except (ValueError, OSError, configparser.Error):
            cli.error("Invalid WireGuard export.")
        payload = json.dumps({"name": args.name, "profile": profile})
        if len(payload.encode()) > 32768:
            cli.error("Profile too large.")
        program = """
[ -f /usr/lib/astrill/manage.py ] || die "Upgrade the gateway first."
result=$(python3 /usr/lib/astrill/manage.py call import_profile <<'FAVORITE'
__PAYLOAD__
FAVORITE
)
echo "$result"
[ "$(echo "$result" | jsonfilter -e '@.ok')" = true ]
""".replace("__PAYLOAD__", payload)
    elif args.enable_backup_history:
        program = nas_addon({"history.py": "/usr/lib/astrill-nas/history.py",
                             "history.init": "/etc/init.d/astrill-history",
                             "backup.py": "/usr/lib/astrill-nas/backup.py"}) + """
[ -s /etc/astrill-nas-backup/config ] || die "Enable nightly backups first."
apk update
apk add kmod-fuse fuse-utils
python3 /usr/lib/astrill-nas/history.py enable
"""
    elif args.disable_backup_history:
        program = MUTATE + "python3 /usr/lib/astrill-nas/history.py disable\n"
    elif args.enable_backups or args.install_remote_access or args.allow_remote_dashboard or args.disable_remote_dashboard:
        try:
            if args.enable_backups:
                program = enable_backups()
            else:
                operation = "enable"
                if args.allow_remote_dashboard:
                    operation = f"dashboard {args.allow_remote_dashboard}"
                elif args.disable_remote_dashboard:
                    operation = "dashboard-off"
                program = nas_addon({"remote.py": "/usr/lib/astrill-nas/remote.py"})
                program += f"python3 /usr/lib/astrill-nas/remote.py {operation}\n"
        except OSError:
            cli.exit(2, "Extract the complete project including the nas folder.\n")
    elif args.disable_remote_access:
        program = MUTATE + "python3 /usr/lib/astrill-nas/remote.py disable\n"
    elif args.disable_backups or args.backup_now or args.list_backups or args.recover_backup:
        operation = ("disable" if args.disable_backups else "run" if args.backup_now else
                     "snapshots" if args.list_backups else "export " + args.recover_backup)
        program = "python3 /usr/lib/astrill-nas/backup.py " + operation + "\n"
    elif args.install_nas:
        try:
            program = install_nas()
        except OSError:
            cli.exit(2, "Download the complete project including the nas folder.\n")
    elif args.install_ui:
        program = MUTATE + """
[ "$(uci -q get network.astrill.proto)" = wireguard ] || die "Install the Astrill profile first."
uci -q get network.astrill.filter_dns >/dev/null || die "Use --upgrade once to migrate DNS and favorites."
__UI__
/etc/init.d/astrill-filter restart
/etc/init.d/astrill-monitor enable
/etc/init.d/astrill-monitor restart
/etc/init.d/rpcd restart
echo "Sign in to LuCI and open Services > Astrill VPN."
"""
    elif args.restore:
        remove = "rm -f " + " ".join([*UI_FILES.values(), *GATEWAY_FILES.values()]) + " /tmp/luci-indexcache*"
        remove = "if [ -x /etc/init.d/astrill-filter ]; then /etc/init.d/astrill-filter stop; /etc/init.d/astrill-filter disable; fi\n" + remove
        remove = ("if [ -x /etc/init.d/astrill-monitor ]; then /etc/init.d/astrill-monitor stop; "
                  "/etc/init.d/astrill-monitor disable; fi\n") + remove
        program = MUTATE + RESTORE.replace("schedule_reboot", remove + "\nschedule_reboot")
    else:
        program = VERIFY if args.verify else STATUS
    if args.profile or args.install_ui or args.upgrade:
        try:
            program = program.replace("__UI__", install_ui())
        except OSError:
            cli.exit(2, "Missing router files. Download the full project including the luci and gateway folders.\n")
    try:
        ssh = ["ssh", "-o", "ConnectTimeout=10"]
        target = f"root@{args.router}"
        command = [*ssh, "-T", target, "sh -s"]
        if args.recover_backup:
            try:
                dest = args.output.open("xb")
            except OSError as err:
                cli.exit(2, f"Cannot create a new local file: {err}\n")
            try:
                with dest:
                    subprocess.run(command, input=(COMMON + program).encode(), stdout=dest, check=True)
            except BaseException:
                args.output.unlink(missing_ok=True)
                raise
            print(f"Recovered snapshot in {args.output}")
            return 0
        result = subprocess.run(command, input=COMMON + program, text=True)
        if args.install_nas and result.returncode == 0:
            return subprocess.run([*ssh, "-t", target, "python3 /usr/lib/astrill-nas/setup.py"]).returncode
        return result.returncode
    except subprocess.CalledProcessError as err:
        return err.returncode
    except FileNotFoundError:
        cli.exit(2, "Install the OpenSSH client on this computer first.\n")


if __name__ == "__main__":
    sys.exit(main())
