# Astrill VPN 软路由 on a NanoPi R4S

Build a wired OpenWrt gateway for the devices you want on Astrill. Plug its WAN port into your current router and its LAN port into a computer, switch, or separate Wi-Fi access point. Devices on your original router keep their usual connection.

**Before buying hardware**, generate a WireGuard profile in your Astrill account, select a server, and test the profile on a computer using the same ISP connection. Confirm that the public IPv4 changes, then disconnect that computer's VPN before using the profile on the router. This build uses standard WireGuard. If your connection requires Astrill StealthVPN or RouterPro, choose a build that supports that protocol before buying this board. [Astrill profile instructions](https://astrill.com/wiki/Astrill_Setup_Manual:How_to_setup_WireGuard_on_Linux) · [Astrill IP check](https://www.astrill.com/what-is-my-ip)

## Bill of materials

| Qty | Part | USD |
|---:|---|---:|
| 1 | FriendlyElec NanoPi R4S, standard 4 GB version, “No unique MAC address”, with fitted metal case. Two gigabit Ethernet ports. Select the standard R4S for the firmware below. | $85 ($75 board + $10 case) |
| 1 | 32 GB Class 10 microSD card | $15.99 vendor option |
| 1 | Regulated 5 V / 3 A USB-C supply including cable, with a plug for your country | $10–18 estimated |
| 2 | Cat5e or Cat6 patch cables, one each for WAN and LAN | $4–10 total estimated |
| | **Core hardware total before delivery and tax** | **$115–129** |

You also need a computer with Ethernet, a microSD reader, Python 3.8+ and the OpenSSH client for setup. Reuse existing accessories or budget about $5–12 for a reader and $10–20 for a USB Ethernet adapter. For Wi-Fi, reuse a separate access point or a spare router with AP mode. For more wired ports, add a gigabit switch and cables. Your current Astrill subscription covers the profile. [Board, power specification, case and card options](https://www.friendlyelec.com/index.php?route=product/product&product_id=284)

## Prepare the gateway

1. In the Astrill member area, open **VPN Services → WireGuard configurations**. Download the tested server profile to a private directory on your computer. Keep the file out of Git. It contains your VPN private key. [Astrill instructions](https://astrill.com/wiki/Astrill_Setup_Manual:How_to_setup_WireGuard_on_Linux)
2. Download the standard **OpenWrt 25.12.6 R4S squashfs image**. The filename ends in `friendlyarm_nanopi-r4s-squashfs-sysupgrade.img.gz`. Compare the compressed file's SHA-256 with the release listing. For this exact file it is `16f938d365e267b08e82694000abb346f046f9a43257eac2fb0298126fdfd70e`. Write the image to a **blank microSD** using an image writer such as balenaEtcher. Confirm the selected card because flashing erases it. Insert it into the powered-off R4S. [OpenWrt image and checksum](https://downloads.openwrt.org/releases/25.12.6/targets/rockchip/armv8/) · [OpenWrt R4S installation guide](https://openwrt.org/toh/friendlyarm/nanopi_r4s_v1)
3. Leave WAN unplugged. Connect only the setup computer to the port marked **LAN**, disable its Wi-Fi temporarily, and power up the R4S. Open `http://192.168.1.1` over that direct cable. Set the root password in LuCI. Under **Network → Interfaces → LAN → Edit**, set the IPv4 address to **192.168.77.1**, netmask **255.255.255.0**. Save and apply. Renew the computer's DHCP lease, reopen LuCI at the new address and confirm the change if prompted. If your upstream LAN already uses this subnet, choose a different unused /24 and pass its router address with `--router` in every command below.
4. Connect **existing router LAN → R4S WAN**. Keep the setup computer on **R4S LAN**. The existing router must offer DHCP on its LAN. Check the R4S WAN status in LuCI for an address and default gateway. During this initial setup, the stock OpenWrt LAN can use the ISP directly. Wait until verification is complete to connect household devices.

## Install with the desktop wizard

Download and extract the complete project. Keep the installer, `setup_wizard.py` and the `luci` and `gateway` folders together. After the [first-boot steps](#prepare-the-gateway), open a desktop terminal in the project folder and run the following command. On Windows you can use `py -3` instead.

```sh
python3 install-astrill.py --wizard
```

The wizard uses Python's Tk GUI. Select your local Astrill profile and enter the router's LAN address. Review the destination, then choose **Install and reboot router**. Keep the launching terminal visible for OpenSSH's host-key and password prompts. After reconnecting, choose **Verify connection** to check the WireGuard handshake, policy rule, VPN route and forwarding configuration. The final screen links to the router dashboard and a client IP check. Continue with the client checks below to test real traffic and the kill switch.

## Router dashboard

Sign in to OpenWrt's LuCI web interface from the LAN and open **Services → Astrill VPN**. It refreshes every five seconds and displays the server, filter upstream DNS, handshake age and traffic counters. **Stop tunnel** and **Start tunnel** control its current state. The configured tunnel starts again at boot. Stopping it interrupts client internet access. The page remains reachable from the LAN.

**Live tunnel traffic** plots download and upload rates across the last five minutes while the page is open. Each reading uses the change in WireGuard byte counters. Pausing the tab, stopping the tunnel or resetting a counter can leave gaps. The chart history stays in the browser tab and clears on reload.

Choose **Run health check** for a snapshot of the WAN link, handshake, VPN default route, LAN policy rule and any changes to the saved installation settings. A **Review** result includes a suggested next step. **Save report** downloads the timestamp and five results as a text file, with no IP addresses, server name or VPN keys. These local checks complement the client exit-IP and kill-switch tests below.

### Upgrade an existing gateway

Extract the complete project and run the command below from the computer connected to the router. It keeps the active Astrill profile, installs the DNS service from the OpenWrt package feed and reboots. Renew the client's DHCP lease afterward. New wizard installations already include these features. The smaller `--install-ui` update is available once a gateway has the new DNS configuration.

```sh
python3 install-astrill.py --router 192.168.77.1 --upgrade
```

### Ad and tracker blocking

The dashboard shows requests blocked today, using the router's local date. Counts update every few seconds and reset on reboot. **Pause for 10 minutes** temporarily permits listed domains and expires automatically, even if the browser closes. **Resume filtering** ends the pause early. To fix a site persistently, enter its domain in **Allowed domains** and save. The exception includes subdomains. Changes take effect within about two seconds. Devices may keep a DNS answer until their cache expires.

The gateway filters ordinary IPv4 UDP and TCP DNS from the LAN. It advertises its LAN address over DHCP and redirects port 53 queries to the local filter. Each upstream socket is bound to the WireGuard interface. If forwarding fails, the client gets a DNS failure. The filter keeps aggregate counts in RAM and does not record client browsing histories. Apps using encrypted DNS manage their own lookups. Ads served from a site's own domain, including many video ads, may still appear.

The bundled list is an offline snapshot of AdAway's default mobile ad and analytics list. Its source, license and contributor credits are preserved in `gateway/adaway.hosts`. To update the snapshot, replace that file with the upstream hosts file and run `--install-ui` on the upgraded gateway. [AdAway list and attribution](https://github.com/AdAway/adaway.github.io/blob/master/hosts.txt)

**Quick test from a LAN computer.** Run `nslookup analytics.163.com 192.168.77.1` with the bundled list active. Expect an NXDOMAIN result and an increased blocked count. A fresh `nslookup example.com 192.168.77.1` should resolve. Stop the tunnel and repeat the second lookup. It should fail, including during a pause. Restart the tunnel and confirm it resolves again.

### Server favorites

Your first profile appears as **Installed**. In LuCI over HTTPS, enter a name, choose another Astrill WireGuard export, and click **Save favorite**. If you normally use HTTP for LuCI, import the key over SSH with the command below. Each favorite stores its complete peer, credentials, addresses, and DNS settings privately on the gateway.

```sh
python3 install-astrill.py --router 192.168.77.1 --save-favorite ~/Downloads/tokyo.conf --name Tokyo
```

Select a saved profile and choose **Switch server**. Existing connections may drop briefly. The router applies the change without a reboot. Check the new handshake and client exit IP. If a server is unreachable, switch back to **Installed** or another working favorite from the LAN. The selected profile and allowlist survive reboot.

## Install from the command line

In a terminal in the installer directory, substitute the actual path to the exported profile. On Windows, use `py -3` in place of `python3` if needed.

```sh
python3 install-astrill.py --check ~/Downloads/astrill.conf
python3 install-astrill.py --router 192.168.77.1 --profile ~/Downloads/astrill.conf
```

The first command checks the local file. The second logs into the router over SSH, installs WireGuard from the official package feed when needed, saves the three original config files in `/root/astrill-before-install`, applies the new settings and reboots. Authenticate with the router's root password or SSH key. The installer reads your Astrill profile locally and sends the required fields through that SSH connection. It needs no Astrill account password.

OpenWrt supplies LAN DHCP. The gateway filters client DNS and uses the active profile's IPv4 resolvers, with Cloudflare `1.1.1.1` as the default for a profile without IPv4 DNS. The LAN policy rule and firewall direct client internet traffic into WireGuard. A second LAN rule returns unreachable if the VPN route disappears during a switch. IPv6 advertisements and DHCPv6 are disabled on LAN. The router uses its ordinary uplink for its own package downloads, time synchronization and endpoint DNS. Check the VPN exit from a **client**.

## Verify before connecting other devices

1. After the reboot, renew the setup computer's DHCP lease. With Wi-Fi and any other VPN disconnected, confirm its default gateway is `192.168.77.1`. Open a new public website, then run the status command below. Expect a recent handshake, increasing transfer counters, a default route via `astrill` in table 51820, and forwarding destination `astrill`.
2. On that computer, compare its current public IPv4 to the Astrill exit you tested earlier. Use a DNS leak test to check the reported resolver operator. The ISP resolver should be absent. An IPv6 connectivity test should show no public IPv6 on this LAN. [Astrill IP check](https://www.astrill.com/what-is-my-ip) · [DNS leak test](https://www.dnsleaktest.com/) · [IPv6 test](https://test-ipv6.com/)
3. Test the kill switch with **WAN still plugged in**. Use the commands below to stop the tunnel, try a new HTTPS connection by numeric IPv4 from the client, and bring the tunnel back. The HTTPS check must fail while the tunnel is stopped. Local SSH must still work. After starting the tunnel, repeat the public IP check and confirm browsing returns.

```sh
python3 install-astrill.py --router 192.168.77.1 --status
ssh root@192.168.77.1 ifdown astrill
curl -4 --noproxy '*' --connect-timeout 5 --max-time 8 https://1.1.1.1/
ssh root@192.168.77.1 ifup astrill
```

For wireless devices, connect the R4S LAN to a separate access point in bridge/AP mode using the AP manufacturer's uplink port. Disable DHCP on that AP and use a distinct SSID, such as `Home-Astrill`. Connect one phone, disable cellular for the test, and repeat the IP check before connecting the rest.

## Change server or recover

Use **Server favorites** for routine changes. To replace the **Installed** profile, generate another full-tunnel IPv4 profile and rerun the install command with its path. A refresh uses the saved baseline and checks whether the network, DHCP or firewall settings have changed since the previous install. To diagnose a missing handshake, check the WAN address, router time, and whether the same profile works from your ISP. Disconnect the other test client before retrying. If the router has internet but package installation fails, verify its clock and package-feed reachability.

To return to the pre-install settings, disconnect downstream clients, keep the wired setup computer connected and run the command below. It restores the saved network, DHCP and firewall files and reboots. This replaces subsequent edits to those files and re-enables the original direct internet path. Restore stops the filter and removes its dashboard and service files. Saved profiles and allowlist stay in the root-only `/etc/astrill-gateway` directory for a later installation. Installed packages stay available. If the card becomes inaccessible, a fresh OpenWrt image on a second card provides independent recovery.

```sh
python3 install-astrill.py --router 192.168.77.1 --restore
```
