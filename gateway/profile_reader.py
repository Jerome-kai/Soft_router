import base64
import binascii
import configparser
import ipaddress
import re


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


def parse_profile(stream):
    parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#", ";"))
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
