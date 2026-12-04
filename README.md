# Astrill VPN 软路由 on a NanoPi R5C or R4S

The NanoPi R5C can provide both Ethernet and Wi-Fi for your Astrill devices. Connect its WAN port to your current router and use its LAN port for the initial setup. Devices on your original router keep their usual connection.

**Before buying hardware**, generate a WireGuard profile in your Astrill account, select a server, and test the profile on a computer using the same ISP connection. Confirm that the public IPv4 changes, then disconnect that computer's VPN before using the profile on the router. This build uses standard WireGuard. If your connection requires Astrill StealthVPN or RouterPro, choose a build that supports that protocol before buying this board. [Astrill profile instructions](https://astrill.com/wiki/Astrill_Setup_Manual:How_to_setup_WireGuard_on_Linux) · [Astrill IP check](https://www.astrill.com/what-is-my-ip)

## Bill of materials

For the **NanoPi R5C 2 GB RAM / 32 GB eMMC Wi-Fi bundle**, get the board with its case, RTL8822CE M.2 card and matching antennas. The same image also supports the 4 GB R5C. Use a 32 GB Class 10 microSD, a regulated 5 V / 3 A USB-C supply, two Ethernet cables, and a computer with Ethernet, a card reader, Python 3.8+ and OpenSSH. Both USB-A data ports are available for NAS drives. Use the powered enclosure described below for two disks. [FriendlyElec R5C hardware and wireless specifications](https://wiki.friendlyelec.com/wiki/index.php/NanoPi_R5C)

### Alternative wired R4S build

| Qty | Part | USD |
|---:|---|---:|
| 1 | FriendlyElec NanoPi R4S, standard 4 GB version, “No unique MAC address”, with fitted metal case. Two gigabit Ethernet ports. Select the standard R4S for the firmware below. | $85 ($75 board + $10 case) |
| 1 | 32 GB Class 10 microSD card | $15.99 vendor option |
| 1 | Regulated 5 V / 3 A USB-C supply including cable, with a plug for your country | $10–18 estimated |
| 2 | Cat5e or Cat6 patch cables, one each for WAN and LAN | $4–10 total estimated |
| | **Core hardware total before delivery and tax** | **$115–129** |

You also need a computer with Ethernet, a microSD reader, Python 3.8+ and the OpenSSH client for setup. Reuse existing accessories or budget about $5–12 for a reader and $10–20 for a USB Ethernet adapter. For Wi-Fi, reuse a separate access point or a spare router with AP mode. For more wired ports, add a gigabit switch and cables. Your current Astrill subscription covers the profile. [Board, power specification, case and card options](https://www.friendlyelec.com/index.php?route=product/product&product_id=284)

### Optional two-drive NAS hardware

| Qty | Part | Buying notes |
|---:|---|---|
| 1 | Powered USB 3 dual-bay SATA enclosure or dock | Choose a model that presents each disk separately. The Sabrent EC-HD2B includes its power adapter and cable and was listed at US$46.95 before tax. Use normal USB mode for file sharing. |
| 1–2 | 2.5-inch or 3.5-inch SATA hard drives or SSDs | Reuse drives with existing ext4 or exFAT data volumes. Match the enclosure to your drive type. Drive prices depend on capacity. |

The R4S has two USB-A 3.0 data ports and uses a separate USB-C power input. A powered dual-bay enclosure uses one USB-A port for both disks. Two independently powered USB enclosures can use one port each. The build exposes two independent shares. Keep another copy of files you want backed up. [FriendlyElec R4S specifications](https://wiki.friendlyelec.com/wiki/index.php/NanoPi_R4S) · [Sabrent dock specifications and price](https://sabrent.com/products/ec-hd2b)

## Prepare the gateway

1. In the Astrill member area, open **VPN Services → WireGuard configurations**. Download the tested server profile to a private directory on your computer. Keep the file out of Git. It contains your VPN private key. [Astrill instructions](https://astrill.com/wiki/Astrill_Setup_Manual:How_to_setup_WireGuard_on_Linux)
2. For the **R5C**, run `python3 install-astrill.py --download-firmware r5c` on your computer, or choose **r5c → Download verified SD image** in the desktop wizard. The downloader verifies the pinned SHA-256 before saving `R5S-R5C-Series-FriendlyWrt-25.12.img.gz`. Write that compressed image to a **blank microSD** with balenaEtcher. Confirm the target carefully because flashing erases the selected card. Insert the card into the powered-off R5C. This setup boots from microSD and leaves the 32 GB eMMC available. [FriendlyElec release](https://github.com/friendlyarm/Actions-FriendlyWrt/releases/tag/FriendlyWrt-2026-10-13) · [Manufacturer boot guide](https://wiki.friendlyelec.com/wiki/index.php/NanoPi_R5C)

   For the **R4S**, run `python3 install-astrill.py --download-firmware r4s` or download the standard **OpenWrt 25.12.6 R4S squashfs image**. The filename ends in `friendlyarm_nanopi-r4s-squashfs-sysupgrade.img.gz`. Compare the compressed file's SHA-256 with the release listing. For this exact file it is `16f938d365e267b08e82694000abb346f046f9a43257eac2fb0298126fdfd70e`. Write the image to a **blank microSD** using an image writer such as balenaEtcher. Confirm the selected card because flashing erases it. Insert it into the powered-off R4S. [Download the R4S microSD image](https://downloads.openwrt.org/releases/25.12.6/targets/rockchip/armv8/openwrt-25.12.6-rockchip-armv8-friendlyarm_nanopi-r4s-squashfs-sysupgrade.img.gz) · [Release checksums](https://downloads.openwrt.org/releases/25.12.6/targets/rockchip/armv8/) · [OpenWrt R4S installation guide](https://openwrt.org/toh/friendlyarm/nanopi_r4s_v1)
3. Leave WAN unplugged. Connect only the setup computer to the port marked **LAN**, disable its Wi-Fi temporarily, and power up the NanoPi. Open **`http://192.168.2.1` on the R5C** (stock login `root`, password `password` or blank) or `http://192.168.1.1` on the R4S over that direct cable. Set the root password in LuCI. Under **Network → Interfaces → LAN → Edit**, set the IPv4 address to **192.168.77.1**, netmask **255.255.255.0**. Save and apply. Renew the computer's DHCP lease, reopen LuCI at the new address and confirm the change if prompted. If your upstream LAN already uses this subnet, choose a different unused /24 and pass its router address with `--router` in every command below.
4. Connect **existing router LAN → NanoPi WAN**. Keep the setup computer on **NanoPi LAN**. The existing router must offer DHCP on its LAN. Check the WAN status in LuCI for an address and default gateway. During this initial setup, the stock OpenWrt LAN can use the ISP directly. Wait until verification is complete to connect household devices.

## Install with the desktop wizard

Download and extract the complete project. Keep all extracted files together. After the [first-boot steps](#prepare-the-gateway), open a desktop terminal in the project folder and run the following command. On Windows you can use `py -3` instead.

```sh
python3 install-astrill.py --wizard
```

The wizard uses Python's Tk GUI. Select your local Astrill profile and enter the router's LAN address. Review the destination, then choose **Install and reboot router**. Keep the launching terminal visible for OpenSSH's host-key and password prompts. After reconnecting, choose **Verify connection** to check the WireGuard handshake, policy rule, VPN route and forwarding configuration. The final screen links to the router dashboard and a client IP check. Continue with the client checks below to test real traffic and the kill switch.

## Router dashboard

Sign in to OpenWrt's LuCI web interface from the LAN and open **Services → Astrill VPN**. It refreshes every five seconds and displays the server, profile DNS, handshake age and traffic counters. **Stop tunnel** and **Start tunnel** control its current state. The configured tunnel starts again at boot. Stopping it interrupts client internet access. The page remains reachable from the LAN.

**Live tunnel traffic** plots download and upload rates across the last five minutes while the page is open. Each reading uses the change in WireGuard byte counters. Pausing the tab, stopping the tunnel or resetting a counter can leave gaps. The chart history stays in the browser tab and clears on reload.

Choose **Run health check** for a snapshot of the WAN link, handshake, VPN default route, LAN policy rule and any changes to the saved installation settings. A **Review** result includes a suggested next step. **Save report** downloads the timestamp and six results as a text file, with no IP addresses, server name or VPN keys. These local checks complement the client exit-IP and kill-switch tests below.

### Device usage, latency, availability and disk health

Open **Services → Router statistics** from a phone or computer. The Astrill dashboard also links to it. New installs collect automatically. On an existing gateway running the previous release, run the following from the extracted project on your LAN computer. This updates the UI and starts the collector without rebooting.

```sh
python3 install-astrill.py --install-ui
```

* **Device usage** counts IPv4 bytes forwarded between the protected LAN and Astrill, with separate upload and download totals for today, this calendar week (Monday start) and this calendar month. Expand **Daily totals** for up to 35 router-local dates. Wired and Wi-Fi clients are identified by MAC address using DHCP and the neighbor table. Unidentified addresses and ambiguous address changes appear as IP rows. A device using a new randomized MAC appears separately. Local NAS transfers, router-originated downloads and direct Tailscale file access bypass these counters.
* **Latency under load** measures a TCP connection to 1.1.1.1:443 once a minute, falling back to 9.9.9.9:443. The socket is pinned to Astrill. Compare the low-traffic median (under 1 Mbit/s combined) to the busy median (at least 5 Mbit/s) while uploading or downloading. Compare samples for the same probe and queue mode before and after enabling SQM. Sample counts are shown in parentheses. The last 30 readings also show intermediate loads. This measures a tunnel path. A particular game's server can have different latency.
* **VPN availability** shows the percentage of observed minute samples that reached a probe in the last 24 hours, plus recent outages with start time and duration. WAN-down means the WAN interface reported down. With WAN up, the collector distinguishes a missing tunnel interface from two failed VPN probes. Upstream ISP or probe failures can also produce the latter. Manually stopping the tunnel counts as unavailable. Unobserved gaps are excluded. A gap during an outage marks its end time as uncertain.
* **NAS health** checks the identity and mount of each enrolled drive every 15 minutes. It shows available space, total size, SMART pass/fail and temperature when the USB bridge exposes them. Alerts appear here and changes are sent to the router system log for a missing drive, less than 10% free, a failed SMART check, or a temperature of 55 °C or higher. A sleeping or unsupported disk may show SMART as unavailable. These are local alerts; no notification account is required.

History starts at installation. The collector keeps minute samples for 24 hours and up to 512 outage intervals for 35 days (the page lists the newest 50). It updates RAM each minute and writes a compressed history checkpoint to the boot drive every 30 minutes and on orderly shutdown. Existing history migrates on the first successful save. If the boot drive cannot accept a checkpoint, the page shows a warning while live monitoring continues in RAM. The collector retries every five minutes. Sudden power loss can lose the last interval. Traffic crossing a sampling boundary is credited to the local date on which it is read. No browsing history or packet payloads are recorded.

### Upgrade an existing gateway

Use this upgrade to add the VPN egress guard, SQM controls and DNS protection to a router installed from an earlier project ZIP.

Extract the complete project and run the command below from the computer connected to the router. It keeps the active Astrill profile, installs the DNS service from the OpenWrt package feed and reboots. Renew the client's DHCP lease afterward. New wizard installations already include these features. The smaller `--install-ui` update is available once a gateway has the new DNS configuration.

```sh
python3 install-astrill.py --router 192.168.77.1 --upgrade
```

### Ad and tracker blocking

The dashboard shows requests blocked today, using the router's local date. Counts update every few seconds and reset on reboot. **Pause ad blocking for 10 minutes** temporarily permits listed domains and expires automatically, even if the browser closes. **Resume ad blocking** ends the pause early. To fix a site persistently, enter its domain in **Allowed domains** and save. The exception includes subdomains. Changes take effect within about two seconds. Devices may keep a DNS answer until their cache expires.

The gateway filters ordinary IPv4 UDP and TCP DNS from the LAN. It advertises its LAN address over DHCP and redirects port 53 queries to the local filter. Each upstream socket is bound to the WireGuard interface. If forwarding fails, the client gets a DNS failure. The filter keeps aggregate counts in RAM and does not record client browsing histories. Apps using encrypted DNS manage their own lookups. Ads served from a site's own domain, including many video ads, may still appear.

The bundled list is an offline snapshot of AdAway's default mobile ad and analytics list. Its source, license and contributor credits are preserved in `gateway/adaway.hosts`. To update the snapshot, replace that file with the upstream hosts file and run `--install-ui` on the upgraded gateway. [AdAway list and attribution](https://github.com/AdAway/adaway.github.io/blob/master/hosts.txt)

**Quick test from a LAN computer.** Run `nslookup analytics.163.com 192.168.77.1` with the bundled list active. Expect an NXDOMAIN result and an increased blocked count. A fresh `nslookup example.com 192.168.77.1` should resolve. Stop the tunnel and repeat the second lookup. It should fail, including during a pause. Restart the tunnel and confirm it resolves again.

### Client privacy and DNS protection

The R5C inspects ordinary DNS request names, alias targets, and address records in upstream replies. Under **Services → Astrill VPN → DNS protection**, add domains to block a site and its subdomains. These blocks take precedence over the allowlist and stay active during an ad-filter pause. The reply check also rejects a public name that resolves to a local address such as your router or NAS. For an intentional split-DNS service, put its specific hostname in **Allowed domains**. A custom name block returns NXDOMAIN. A rejected reply returns REFUSED. Existing DNS cache entries can last until their TTL expires.

Enable **Use Quad9 malware filtering through Astrill** to send the router's filtered queries to Quad9's threat-blocking resolvers. This is optional because it changes who receives the queries and can affect VPN-specific hostnames. Both resolvers are reached through WireGuard. If both are unavailable, DNS fails closed. The router keeps aggregate local block counts. The count excludes decisions made by Quad9. Apps using their own encrypted DNS or connecting directly by IP can bypass domain filtering. HTTPS page contents remain encrypted. [Quad9 service details](https://docs.quad9.net/services/)

For ISP privacy, an additional firewall rule drops forwarded packets from the protected LAN whenever the outgoing interface differs from Astrill. This covers both Ethernet and wireless clients. **Run health check** checks the live rule. Use the tunnel-stop test below from a client to check actual behavior. Your ISP can still see the VPN endpoint, timing and traffic volume and may identify WireGuard. The router's own management traffic, including resolving a VPN server hostname before connection, uses the ordinary uplink.

### Quality of service for calls, games and backups

From a wired client on Astrill, measure upload and download with the network otherwise idle. Open **Services → Astrill VPN → Configure SQM QoS** (also **Network → SQM QoS**). Enable an SQM instance on **astrill** and choose **cake** with **piece_of_cake.qos**. Enter about 90% of each measured VPN speed in **kbit/s**. For a measured 100 Mbps down and 20 Mbps up, start with **90000** and **18000**. Save and apply. A new install leaves shaping off until you enter rates for your connection. Existing SQM settings are preserved.

CAKE shares capacity among flows inside the tunnel before encryption on upload and after decryption on download. Copying files locally between a laptop and the NAS stays on the LAN. To test, ping a public host from one client while a second client uploads through Astrill. Compare latency and throughput with SQM enabled and disabled. Adjust each rate if latency still spikes. Disable that SQM instance to remove the cap.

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

On the **R5C Wi-Fi bundle**, install the card and attach its antennas before power-on. The wizard and `--profile` automatically configure the detected factory radio. After reboot, join **Home-Astrill** with the unique password shown by the installer. The AP uses WPA2-AES on 2.4 GHz (channel 1, 20 MHz) and bridges clients to the same protected LAN as the Ethernet jack. Verify checks that the running AP belongs to that bridge. Turn cellular off on one phone and repeat the exit-IP and tunnel-stop tests above over Wi-Fi. Recover the password over SSH with `python3 install-astrill.py --wifi-info`. Subsequent profile refreshes preserve the wireless settings. To keep an existing radio setup or install without a card, uncheck the Wi-Fi option in the wizard or add `--wired-only` to `--profile`.

For wireless devices, connect the R4S LAN to a separate access point in bridge/AP mode using the AP manufacturer's uplink port. Disable DHCP on that AP and use a distinct SSID, such as `Home-Astrill`. Connect one phone, disable cellular for the test, and repeat the IP check before connecting the rest.

## Add one or two USB drives for local file sharing

On the R5C image, first stop **samba4** and disable its autostart in **System → Startup**. The stock image ships with its own Samba service. The NAS setup checks that it is stopped before installing the managed private shares.

1. With the VPN gateway already installed, connect the powered enclosure to a USB-A port. From your computer, run the installer below in a terminal. It adds OpenWrt's USB, filesystem and SMB packages and opens an interactive SSH session. You can install support now and rerun the command when your drives arrive.
2. Match the listed size, filesystem and UUID to your disk. Select a volume, choose **Drive1** or **Drive2**, and confirm. On first use, set a dedicated password for **astrillnas**. Repeat for a second volume or press Enter to finish. Reusing the same slot and UUID after an interrupted setup is supported.
3. The tool mounts each volume by UUID and shares only its **AstrillShare** folder. It creates that folder on the mounted disk. Existing files outside the folder stay private. Setup performs no partitioning, formatting, RAID assembly or recursive permission changes. Supported filesystems are ext4 and exFAT; keep other filesystems intact and use a supported volume for this setup.
4. On a device connected to the NanoPi LAN or its downstream Wi-Fi, open `\\192.168.77.1\Drive1` in Windows File Explorer or `smb://192.168.77.1/Drive1` in macOS Finder → Go → Connect to Server. Sign in as **astrillnas**. Use **Drive2** for the second disk. Create a small test file, disconnect and reconnect, and open it to confirm read/write access.

```sh
python3 install-astrill.py --router 192.168.77.1 --install-nas
```

In LuCI, open **Services → Network Shares** for SMB settings and **System → Mount Points** for disk mounts and space usage. SMB uses the LAN and works while the VPN is stopped. The dedicated account has write access to the shared folders. Guest access is off. You can switch a share to **Read-only** in Network Shares. For a password change, run `ssh -t root@192.168.77.1 ksmbd.adduser -u astrillnas` from your computer.

Before unplugging a disk, finish transfers, disconnect its SMB clients and unmount the volume under **System → Mount Points**. If unmount reports the disk is busy, close open files and try again. With the drive absent its shared folder is unavailable. Reconnect the drive and confirm its UUID is mounted. A missing disk does not stop the VPN or the other share. NAS mounts and SMB settings are managed separately from the VPN's `--restore`. [OpenWrt SMB service](https://github.com/openwrt/packages/tree/openwrt-25.12/net/ksmbd-tools) · [OpenWrt LuCI Network Shares](https://github.com/openwrt/luci/tree/openwrt-25.12/applications/luci-app-ksmbd)

## Nightly backups and missed-backup alerts

Once **Drive1** and **Drive2** are enrolled on two different physical disks, enable backups from a computer on the router LAN. The installer adds restic, records the disks' UUIDs, and schedules the job using the router's local time. Check **System → System** in LuCI for the timezone. The first copy runs at the next half-hour check. Subsequent nightly copies are due at **02:00**. A failed or missed copy retries every 30 minutes while the router is on.

```sh
python3 install-astrill.py --enable-backups
```

The job copies the contents of Drive1's shared `AstrillShare` folder, including `Photos` and `LaptopBackups` if present. Put laptop and photo upload jobs earlier in the evening so their files are closed before backup starts. Each completed snapshot records the versions present during that run. Restic encrypts and deduplicates them in `.astrill-nightly` at the root of Drive2, outside the writable SMB share. Old snapshots survive a source deletion. This build retains all versions. If Drive2 fills up, the next copy fails and the previous versions stay available.

**Save your recovery key somewhere private outside the router.** The repository password is generated on the NanoPi. In a private folder on your computer, use the following command to retrieve it over SSH. Store the key in a password manager or encrypted backup. You'll need it to recover directly from Drive2 if the microSD fails.

```sh
scp -O root@192.168.77.1:/etc/astrill-nas-backup/restic.password astrill-restic-recovery.key
```

Open **Services → NAS backups** for the last successful copy and the most recent error. A failed run shows an alert immediately. An uncompleted nightly run shows **overdue** one hour after its scheduled time. Alerts are local to LuCI and the router system log. Reconnect the enrolled disks and check their free space if a run fails.

**Try a restore.** Put a small file in Drive1, run the first two commands below, then use the listed snapshot ID in the third. Extract the downloaded tar into a new folder on your computer and open the test file. Recovery works with Drive2 connected even when Drive1 is missing. The download command requires a new output filename.

```sh
python3 install-astrill.py --backup-now
python3 install-astrill.py --list-backups
python3 install-astrill.py --recover-backup SNAPSHOT_ID --output recovered.tar
```

To pause the schedule, run `python3 install-astrill.py --disable-backups`. Re-enable it with `--enable-backups`. For recovery without the router, mount Drive2 on a computer that supports its filesystem and run `restic -r /path/to/Drive2/.astrill-nightly --password-file astrill-restic-recovery.key snapshots --tag nightly`, then use `restore SNAPSHOT_ID --target /path/to/recovered` in place of `snapshots --tag nightly`. [Restic restore guide](https://restic.readthedocs.io/en/stable/050_restore.html)

## Reach your files from away

Enroll at least one NAS drive first. On a computer connected to the router LAN, run the following installer. Follow the Tailscale login URL printed in the terminal and approve the NanoPi in your own private Tailscale network. Use a personal tailnet or set its access policy to the users who should reach this NAS. The package installs alongside Astrill. Check available space under **System → Software** if the package feed reports insufficient storage.

```sh
python3 install-astrill.py --install-remote-access
```

Install Tailscale on the phone or laptop you will take away and sign in to that same tailnet. On a phone, turn off home Wi-Fi for the first test and connect using mobile data. On a laptop, use another network. Use the private IPv4 address printed by the installer in place of `TAILSCALE_IP` below.

| Device | Where to connect |
|---|---|
| Windows | In File Explorer, enter `\\TAILSCALE_IP\Drive1`. |
| macOS | In Finder → Go → Connect to Server, enter `smb://TAILSCALE_IP/Drive1`. |
| iPhone or iPad | In Files → Browse → … → Connect to Server, enter `smb://TAILSCALE_IP` and select the share. |
| Android | In an SMB-capable file manager, add `TAILSCALE_IP` as the server and choose Drive1 or Drive2. |

Use **astrillnas** and its SMB password. Open a small file to verify the connection. By default, TCP port 445 is accepted on the Tailscale interface, other inbound services are dropped, and forwarding between the tailnet and the LAN is blocked. Your upstream router needs no public SMB port forward. This setup uses Tailscale for reaching your files and Astrill for the LAN's internet traffic. A client with its own VPN may need to switch its active VPN to Tailscale to connect.

Run `python3 install-astrill.py --disable-remote-access` from the LAN to disconnect the managed endpoint and return SMB to its LAN binding. If a client device is lost, remove that device in your Tailscale admin console. Backups and remote access have independent switches and remain managed separately from VPN profile restore. [Tailscale client downloads](https://tailscale.com/download) · [Tailnet access controls](https://tailscale.com/kb/1018/acls)

### Browse older backups from a phone or laptop

After enabling nightly backups, run the following once on the LAN. It mounts completed snapshots as the read-only **BackupHistory** share. Use the same Tailscale connection and SMB login as Drive1. Open a dated folder and copy the old file onto your device. The share reads from Drive2 on demand, so it needs no second copy of the files. The encrypted repository and recovery key stay outside the share.

```sh
python3 install-astrill.py --enable-backup-history
```

The share is also available on the home LAN. Use `--disable-backup-history` before unmounting Drive2, or to stop sharing history while keeping nightly backups.

### Manage the router dashboard from away

With remote NAS access working, find the **Tailscale IPv4 of the phone or laptop** you will use to manage the router. On the LAN, run the command below with that address in place of the example. The installer checks that the device is visible to the router on Tailscale and prints the router's HTTPS URL and certificate fingerprint.

```sh
python3 install-astrill.py --allow-remote-dashboard 100.80.12.34
```

On that device, connect to Tailscale and open the printed URL. For a self-signed certificate, compare the certificate's SHA-256 fingerprint to the one printed on the LAN before signing in. Use your **LuCI login** for the dashboard and your **NAS login** for files. The HTTPS rule authorizes one device. Running the command with another device replaces it. On cellular, check that you can open **Services → Astrill VPN** and **Network → SQM QoS**. A second tailnet device should still be unable to open the dashboard. If your tailnet uses custom access rules, that device also needs access to the router on TCP 443. SSH and forwarding to other home devices stay blocked.

Run `python3 install-astrill.py --disable-remote-dashboard` from the LAN to revoke remote administration while keeping remote file access. If the admin device is lost, remove it from your Tailscale account and revoke the dashboard rule. No WAN port forwarding is required.

## Change server or recover

Use **Server favorites** for routine changes. To replace the **Installed** profile, generate another full-tunnel IPv4 profile and rerun the install command with its path. A refresh uses the saved baseline and checks whether the network, DHCP or firewall settings have changed since the previous install. To diagnose a missing handshake, check the WAN address, router time, and whether the same profile works from your ISP. Disconnect the other test client before retrying. If the router has internet but package installation fails, verify its clock and package-feed reachability.

To return to the pre-install settings, disconnect downstream clients, keep the wired setup computer connected and run the command below. It restores the saved network, DHCP and firewall files and reboots. This replaces subsequent edits to those files and re-enables the original direct internet path. Restore stops the filter and removes its dashboard and service files. Saved profiles and allowlist stay in the root-only `/etc/astrill-gateway` directory for a later installation. Installed packages stay available. If the card becomes inaccessible, a fresh OpenWrt image on a second card provides independent recovery.

```sh
python3 install-astrill.py --router 192.168.77.1 --restore
```
