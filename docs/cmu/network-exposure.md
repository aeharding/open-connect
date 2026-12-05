# CMU Network Exposure Qualification

This page records the network-exposure qualification for **Mazda Connect
74.00.324A North America (`cmu150_NA`)** required by
[#58](https://github.com/aeharding/open-connect/issues/58) before designing or
shipping optional online updates in
[#54](https://github.com/aeharding/open-connect/issues/54).

**Current answer:**

1. **IPv6 has no firewall on v74 (critical finding).** `/jci/scripts/jci-fw.sh`
   never loads `ip6_tables.ko` or `ip6table_filter.ko` (even though both
   modules ship on the rootfs), while `net.ipv6.conf.all.disable_ipv6 = 0`,
   `net.ipv6.conf.default.disable_ipv6 = 0`, and `accept_ra = 1`. Live probing
   from an authorized bench peer over `eth1` confirmed that **`dbus-daemon`
   (`:::3001`, HMI D-Bus) and `carplayd` (`:::7000`) are directly reachable
   over IPv6**. `wlan0` is protected at boot only because
   `/jci/scripts/start_wifi.sh` sets `net.ipv6.conf.wlan0.disable_ipv6 = 1`
   outside TestMode — any hotspot/update mode **must** set
   `net.ipv6.conf.default.disable_ipv6 = 1` and
   `net.ipv6.conf.wlan0.accept_ra = 0` before switching modes (closing the
   interface-recreation race) and assert `wlan0` IPv6 disabled throughout,
   rather than assuming `ip6tables` is active.
2. **Stock `/usr/bin/curl` cannot speak HTTPS at all (critical finding).**
   Live execution of `curl --version` showed `curl 7.23.1` is compiled with
   **zero SSL/TLS support** (`Protocols: dict ftp gopher http imap pop3 rtsp
   smtp`). Stock `OpenSSL 1.0.1u` (2016) lacks TLS 1.3 and built-in hostname
   verification, and `/etc/ssl/certs/cacert.pem` (136 certs observed live;
   identified as a 2012 Mozilla bundle in prior offline header inspection)
   fails modern GitHub certificate chains. Online updates **must** ship an Open
   Connect-owned statically linked modern TLS client with a current CA bundle
   plus embedded-key signature verification — without modifying Mazda's shared
   libraries or rootfs CA store.
3. **Hotspot-client firewall traps exist in `jci-fw.sh`.** `wcp_packets`
   matches `-i wlan0 -s 192.168.100.0/24` (and Open Connect's composed
   `jci-fw.sh` adds a direct `INPUT` rule for TCP `5277` from
   `192.168.100.0/24`), so a hotspot or home Wi-Fi using `192.168.100.0/24`
   would expose CarPlay/AA ports unless those rules are removed during client
   mode. `jci-fw.sh` also leaves `wlan0` inbound DHCP (`68 -> 67`) and DNS
   (`53`) open unconditionally in `INPUT`, and Mazda's
   `/data/integration/developer_mode_on_flag` skips `jci-fw.sh` completely —
   leaving IPv4 netfilter modules unloaded (unfiltered, functionally equivalent
   to `INPUT ACCEPT`, with no `filter` table registered) — while launching
   `/usr/sbin/httpd -p 80 -h /jci/gui`.
4. **Remaining live gate:** Direct `WIFI_SetMode(100, 1)` on `cmu-bench` kept
   `wlan0` in AP mode (`192.168.100.1/24`), so **live hotspot-client (`STA`)
   capture and peer probing remain pending** until Connected Services Wi-Fi
   client selection is wired in [#54](https://github.com/aeharding/open-connect/issues/54).

Findings below explicitly distinguish **Observed** (live read-only `cmu-bench`
capture and peer probing), **Source-backed** (inspected v74 scripts/configs and
offline checks), and **Proposed** (update-mode requirements for `#54`).

---

## Test environment & provenance

- **Observed target:** `cmu-bench` running **74.00.324A NA (`cmu150_NA`)**,
  kernel `Linux 3.0.35 #1 SMP PREEMPT Fri Jan 31 16:29:43 JST 2020 armv7l`,
  build `202002141740` / `jci-cmu_01.00.110`.
- **Active configuration during capture:** Open Connect installed
  (`sm -f /tmp/open-connect/feature/sm.conf`) with Wireless CarPlay
  (`wireless=1`) and Wireless Android Auto (`aa-wireless=1`) enabled, an ASIX
  USB-to-Ethernet adapter attached as `eth1` on an isolated lab VLAN, and
  opt-in bench SSH public-key access active for read-only inspection. Where
  Open Connect's runtime services or install-composed `/jci/scripts/jci-fw.sh`
  differ from stock OEM firmware, those deviations are noted explicitly.
- **Peer-reachability probe:** TCP connect probes to `eth1`'s DHCP IPv4
  address and `eth1`'s SLAAC IPv6 ULA address in `fd00::/8` were sent from an
  authorized bench host on the same lab VLAN and logged in
  `runs/network-exposure-2026-12-04/peer-reachability-probe.txt`. Over IPv4,
  `36000` succeeded (`OPEN`) while all other probed TCP ports (`3000`, `3001`,
  `7000`, `3722`, `2011`, `6010`, `7035`, `2700`, `2800`, `5277`) returned
  non-zero (`CLOSED/FILTERED` in the probe wrapper, which did not log timeout
  vs RST separately; `2766` was omitted from the probe loop). Live CMU state
  explains those failures: `iptables` `INPUT` policy is `DROP` on `eth1` (and
  `192.168.100.1:5277` is also not bound on `eth1`). Over IPv6 ULA, `3001` and
  `7000` succeeded (`OPEN`), whereas `36000` returned non-zero
  (`CLOSED/FILTERED` in the wrapper; consistent with `sshd_config`'s
  `AddressFamily inet` and no `:::36000` listener). No persistent modifications
  were made to flash.
- **Live capture & probe provenance:** Private gitignored raw captures and
  probe transcripts are archived under `runs/network-exposure-2026-12-04/`
  (`cmu-net-exposure-carplay.txt`, `cmu-net-exposure-configs.txt`,
  `cmu-net-exposure-client.txt`, and `peer-reachability-probe.txt`).
- **Prior offline source provenance:** Private exact-source hashes and offline
  CA verification records referenced in
  [#58](https://github.com/aeharding/open-connect/issues/58) are
  `runs/firmware74-research/network-exposure-result.json`,
  `https-inventory.json`, and `old-ca-github-check.json`.

---

## Measured interfaces, routes & sysctls (Observed)

In Wireless CarPlay / Wireless Android Auto AP mode on `cmu-bench`:

| Interface | State | Observed addresses | Notes |
| --- | --- | --- | --- |
| `lo` | `UP` | `127.0.0.1/8`, `::1/128` | Loopback only. |
| `usb0` | `UP` (no carrier) | None | USB gadget network interface; unaddressed in AP mode. |
| `eth1` | `UP` | Lab VLAN DHCP IPv4 `/24` + `192.168.42.1/24` fallback; SLAAC IPv6 GUA `/64`, ULA `/64`, and `fe80::/64` | Loaded by `start_network.sh` (`usbnet.ko`, `asix.ko`, `start_eth1_dhcp.sh`). Receives IPv6 RAs and default route automatically because `disable_ipv6 = 0` and `accept_ra = 1`. |
| `wlan0` | `UP` (`type AP`) | `192.168.100.1/24`, **no IPv6 address** | TI `wl12xx` SoftAP (`hostapd` + `udhcpd`). Protected from IPv6 auto-configuration by `wlan0.disable_ipv6 = 1`. |
| `mon.wlan0` | `UP` | None (`ieee802.11/radiotap`) | Monitor interface created by `hostapd`. |

`eth0` (`smsc.ko`, `fec.ko`, `ifplugd`) is only loaded when
`/data/integration/eth0_on_flag` exists and was absent on `cmu-bench`.

Relevant kernel `sysctl` values observed on `cmu-bench`:

| Sysctl | Value | Security implication |
| --- | --- | --- |
| `net.ipv4.ip_forward`, `net.ipv4.conf.{all,default,eth1,wlan0}.forwarding` | `0` | CMU does not route IPv4 between `wlan0` and `eth1`. |
| `net.ipv6.conf.{all,default,eth1,wlan0}.forwarding` | `0` | CMU does not route IPv6 between interfaces. |
| `net.ipv6.conf.all.disable_ipv6` | `0` | IPv6 stack is globally enabled. |
| `net.ipv6.conf.default.disable_ipv6` | `0` | Any newly created or re-initialized interface inherits IPv6 enabled. |
| `net.ipv6.conf.eth1.disable_ipv6` | `0` | `eth1` configures link-local + SLAAC IPv6 addresses with no firewall. |
| `net.ipv6.conf.{all,default,eth1,wlan0}.accept_ra{,_defrtr,_pinfo}` | `1` | Router Advertisements auto-configure IPv6 prefixes and default routes whenever `disable_ipv6 = 0`. |
| `net.ipv6.conf.wlan0.disable_ipv6` | `1` | Set once at boot by `/jci/scripts/start_wifi.sh` unless `/data_persist/testmode.conf` equals `TDE_TRIG_TEST_MODE`. |

---

## Measured listening socket inventory (Observed)

Live `netstat -tulnp` correlated against `ps` on `cmu-bench` recorded **31
listening socket entries** (24 TCP, 7 UDP) across three exposure classes.

### Wildcard IPv6 listeners (`:::`) — unfiltered by firewall

Because `ip6_tables.ko` is never loaded, these sockets accept connections from
**any link-local or routed IPv6 peer** on any interface where `disable_ipv6 = 0`:

| Proto | Local address | Process / service | Config / role | Live `eth1` IPv4 probe | Live `eth1` IPv6 probe |
| --- | --- | --- | --- | --- | --- |
| `tcp6` | `:::3001` | `dbus-daemon` | HMI D-Bus (`/etc/dbus-1/hmi.conf`: `<listen>tcp:port=3001,bind=*</listen>`; `<auth>`/`<policy>` not captured) | Non-zero (`CLOSED/FILTERED`; `INPUT DROP`, dual-stack unverified) | **OPEN (reachable)** |
| `tcp6` | `:::7000` | `carplayd` | AirPlay / CarPlay RTSP & HTTP control server (IPv6-only socket) | N/A (IPv6-only; see `0.0.0.0:7000`) | **OPEN (reachable)** |
| `udp6` | `:::5353` | `mdnsd` | mDNS / Bonjour responder (IPv6-only socket) | N/A (IPv6-only; see `0.0.0.0:5353`) | Not probed (no IPv6 filter) |
| `udp6` | `:::44644` | `mdnsd` | mDNS ephemeral UDP port (varies per boot; IPv6-only socket) | N/A (IPv6-only) | Not probed (no IPv6 filter) |

On Linux, binding wildcard `0.0.0.0` and wildcard `:::` on the same TCP port
succeeds only when the IPv6 socket has **`IPV6_V6ONLY = 1`** (otherwise
`bind()` fails with `EADDRINUSE`). Because `carplayd` binds both
`0.0.0.0:7000` and `:::7000`, `:::7000` is an **IPv6-only (`IPV6_V6ONLY = 1`)**
listener paired with a separate IPv4 listener (`0.0.0.0:7000`); inbound IPv4
traffic to port `7000` is handled by `0.0.0.0:7000` under IPv4 `iptables`,
while native IPv6 traffic bypasses `iptables` entirely. Likewise, `mdnsd`
(`mDNSResponder`) binds separate IPv4 (`0.0.0.0:5353`, `0.0.0.0:39030`) and
IPv6 (`:::5353`, `:::44644`) sockets. By contrast, `dbus-daemon` (`:::3001`)
has no separate IPv4 listener and defaults to dual-stack on Linux unless
`net.ipv6.bindv6only = 1` or `IPV6_V6ONLY = 1` is set — neither was verified
in this capture, and external `eth1` IPv4 probes hit `INPUT DROP` before
reaching the socket layer.

### Wildcard & non-loopback IPv4 listeners — subject to `iptables` `INPUT`

| Proto | Local address | Process / service | Role | `iptables` policy (`wlan0` AP / non-`wlan0`) | Live `eth1` IPv4 probe |
| --- | --- | --- | --- | --- | --- |
| `tcp` | `0.0.0.0:36000` | `/usr/sbin/sshd` | OpenSSH (`AddressFamily inet`, pubkey-only; IPv6 probe returned non-zero / `CLOSED/FILTERED`, no `:::36000` listener) | `DROP` on `wlan0` / `ACCEPT` on all non-`wlan0` (`eth1`, `usb0`, `eth0` if enabled) | **OPEN** |
| `tcp` | `0.0.0.0:3000` | `dbus-daemon` | Service D-Bus (`/etc/dbus-1/service.conf`: `<listen>tcp:port=3000,bind=*</listen>`; `<auth>`/`<policy>` not captured) | `DROP` / `DROP` | Non-zero (`CLOSED/FILTERED`; `INPUT DROP`) |
| `tcp` | `0.0.0.0:7000` | `carplayd` | CarPlay AirPlay server (IPv4) | `ACCEPT` (`wcp_packets`, `192.168.100.0/24`) / `DROP` | Non-zero (`CLOSED/FILTERED`; `INPUT DROP`) |
| `tcp` | `0.0.0.0:3722` | `carplayd` | CarPlay auxiliary control/event socket | `DROP` / `DROP` | Non-zero (`CLOSED/FILTERED`; `INPUT DROP`) |
| `tcp` | `192.168.100.1:5277` | `aap_service` | Google Wireless Android Auto TCP server | `ACCEPT` (`192.168.100.0/24`, Open Connect composed rule) / `DROP` | Non-zero (`CLOSED/FILTERED`; `INPUT DROP` and not bound on `eth1`) |
| `tcp` | `0.0.0.0:2011` | `/jci/natp/bin/natp` | Telematics / NATP daemon | `DROP` / `DROP` | Non-zero (`CLOSED/FILTERED`; `INPUT DROP`) |
| `tcp` | `0.0.0.0:6010` | `/jci/natp/bin/natp` | Telematics / NATP daemon | `DROP` / `DROP` | Non-zero (`CLOSED/FILTERED`; `INPUT DROP`) |
| `tcp` | `0.0.0.0:7035` | `/jci/vim/vim_app` | Vehicle Interface Manager | `DROP` / `DROP` | Non-zero (`CLOSED/FILTERED`; `INPUT DROP`) |
| `tcp` | `0.0.0.0:2700` | `L_jciMMUI` (`sm_svclauncher`) | MMUI service | `DROP` / `DROP` | Non-zero (`CLOSED/FILTERED`; `INPUT DROP`) |
| `tcp` | `0.0.0.0:2766` | `L_jciDbapi` (`sm_svclauncher`) | DBAPI service | `DROP` / `DROP` | Not probed (omitted from loop; `INPUT DROP`) |
| `tcp` | `0.0.0.0:2800` | `L_jciAppsdk` (`sm_svclauncher`) | AppSDK service | `DROP` / `DROP` | Non-zero (`CLOSED/FILTERED`; `INPUT DROP`) |
| `udp` | `0.0.0.0:67` | `udhcpd` | SoftAP DHCP server (`/tmp/udhcpd-wlan0.conf`) | `ACCEPT` (`wlan0`, `sport 68 -> dport 67`) / `DROP` | Not probed (`INPUT DROP`) |
| `udp` | `0.0.0.0:5353` (×3) | `mdnsd` | mDNS responder | `ACCEPT` (`wcp_packets`, `192.168.100.0/24`) / `DROP` | Not probed (`INPUT DROP`) |
| `udp` | `0.0.0.0:39030` | `mdnsd` | mDNS ephemeral UDP port (varies per boot) | `ACCEPT` (`wcp_packets`, `32768:61000`) / `DROP` | Not probed (`INPUT DROP`) |

### Loopback-only IPv4 listeners (`127.0.0.1`) — local IPC only

Eleven IPv4 TCP sockets bind strictly to `127.0.0.1` and are not reachable from
external interfaces:

| Local address(es) | Process / service | Role |
| --- | --- | --- |
| `127.0.0.1:2904`, `127.0.0.1:9091` | `/jci/sm/sm` | Service Manager |
| `127.0.0.1:5000` | `L_settings` (`svc-com-jci-cpp-settings.so`) | Settings service (`--uri=server:// --proxy=tcpip://`); loopback only despite `wcp_packets` opening TCP `5000` for AirPlay |
| `127.0.0.1:5354` | `mdnsd` | Local mDNS control socket |
| `127.0.0.1:15555` | `busybox` | Open Connect Settings API (`busybox tcpsvd`, per-boot token; absent on stock firmware) |
| `127.0.0.1:39949`, `127.0.0.1:51628` | `L_jciDbapi` (`svcjcidbapi.so`) | Ephemeral loopback IPC sockets |
| `127.0.0.1:34170`, `127.0.0.1:60181` | `L_jciAppsdk` (`svcjciappsdk.so`) | Ephemeral loopback IPC sockets |
| `127.0.0.1:48158`, `127.0.0.1:54710` | `L_jciMMUI` (`mmui.so`) | Ephemeral loopback IPC sockets |

---

## Effective firewall policy & reachability matrix

### Boot-time network & firewall decision path (Source-backed + Observed)

```mermaid
flowchart TD
    Boot["start_network.sh"] --> DevFlag{"/data/integration/developer_mode_on_flag exists?"}
    DevFlag -->|"Yes"| DevBranch["Start /usr/sbin/httpd -p 80 -h /jci/gui; SKIP jci-fw.sh (no filter table / unfiltered)"]
    DevFlag -->|"No, arg == UCP"| UcpBranch["jci-fw.sh start (INPUT/FORWARD DROP, empty wcp_packets in composed script)"]
    DevFlag -->|"No, WCP / default"| WcpBranch["jci-fw.sh start WCP (INPUT/FORWARD DROP + populated wcp_packets)"]
    DevBranch --> Sshd["Start /usr/sbin/sshd (0.0.0.0:36000) and eth1 DHCP"]
    UcpBranch --> Sshd
    WcpBranch --> Sshd

    Wifi["start_wifi.sh"] --> TestMode{"/data_persist/testmode.conf == TDE_TRIG_TEST_MODE?"}
    TestMode -->|"Yes"| KeepV6["wlan0 keeps default disable_ipv6 = 0 (UNFILTERED IPv6)"]
    TestMode -->|"No"| DisV6["Set net.ipv6.conf.wlan0.disable_ipv6 = 1"]
```

In short: `/jci/scripts/start_network.sh` only runs `jci-fw.sh` when
`/data/integration/developer_mode_on_flag` is absent, and `jci-fw.sh` only
configures IPv4 `iptables` (`filter` table). IPv6 filtering is never enabled;
`wlan0` relies solely on `start_wifi.sh` setting `disable_ipv6 = 1` outside
TestMode.

### Effective IPv4 `iptables` policy (Observed in WCP mode)

`jci-fw.sh start WCP` loads IPv4 netfilter modules (`x_tables`, `ip_tables`,
`iptable_filter`, `nf_conntrack`, `xt_state`, `nf_defrag_ipv4`,
`nf_conntrack_ipv4`, `xt_tcpudp`, `xt_limit`), leaves `nat` and `mangle` tables
empty (`ACCEPT`), sets `INPUT DROP`, `FORWARD DROP`, and `OUTPUT ACCEPT`, and
installs these `INPUT` rules in order (with `NMS_svc` calling `jci-fw.sh
wcpset` when the AP starts):

1. `-i lo -j ACCEPT`
2. `-m state --state INVALID -j DROP`
3. `-i wlan0 -s 192.168.100.0/24 -j wcp_packets` *(inserted by `wcpset`, removed by `wcpdelete`)*:
   - `tcp -i wlan0 ESTABLISHED,RELATED` rate-limited via `hashlimit`
     (`1667/sec`, displayed as `2000/sec` due to kernel tick quantization,
     `burst 1000`, `mode dstip`, `name 25Mbps`) → `ACCEPT`; excess → `REJECT`
     (`icmp-port-unreachable`).
   - `udp dpt:5353`, `tcp dpt:5000`, `tcp dpt:7000`, `tcp dpts:32768:61000`,
     `udp dpts:32768:61000` → `ACCEPT`.
4. `-m state --state RELATED,ESTABLISHED -j ACCEPT`
5. `-p tcp -i wlan0 --dport 36000 -m state --state NEW,ESTABLISHED -j DROP`
6. `-p tcp --dport 36000 -m state --state NEW,ESTABLISHED -j ACCEPT`
7. `-p udp -i wlan0 --sport 68 --dport 67 -j ACCEPT` and
   `-p tcp -i wlan0 --sport 68 --dport 67 -j ACCEPT`
8. `-p udp -i wlan0 --dport 53 -m state --state NEW -j ACCEPT` and
   `-p tcp -i wlan0 --dport 53 -m state --state NEW -j ACCEPT`
9. *(Open Connect composed `jci-fw.sh` only; absent in stock OEM `jci-fw.sh`)*
   `-p tcp -i wlan0 -s 192.168.100.0/24 --dport 5277 -m state --state NEW -j ACCEPT`
10. `-p icmp --icmp-type echo-request -j DROP`

`OUTPUT` allows `lo`, drops `INVALID`, and defaults to `ACCEPT`.

### Subtle `jci-fw.sh` hazards for hotspot client mode

Inspecting the live rules and script source revealed five operational hazards
that [#54](https://github.com/aeharding/open-connect/issues/54) must handle
explicitly:

1. **`192.168.100.0/24` subnet collision and non-idempotent `wcpset`/`wcpdelete`:**
   Because rule 3 matches `-i wlan0 -s 192.168.100.0/24`, joining a phone
   hotspot or home LAN that uses `192.168.100.0/24` while a `wcp_packets` jump
   remains active exposes `5353/udp`, `5000/tcp`, `7000/tcp`, and
   `32768–61000/tcp+udp` to every peer on that network — and subjects inbound
   TCP replies from that subnet to the `wcp_packets` hashlimit/REJECT rule
   ahead of generic `ESTABLISHED,RELATED`. Moreover, `jci-fw.sh wcpset`
   unconditionally inserts `-I INPUT 3` without deduplicating, while
   `jci-fw.sh wcpdelete` runs `$IPTABLES -D INPUT` only **once** (leaving
   duplicate jump rules if `wcpset` ran twice) and — because `jci-fw.sh` has no
   `set -e` and ends unconditionally with `exit 0` — **masks `$IPTABLES -D`'s
   non-zero error status** when no matching rule exists. Looping on
   `jci-fw.sh wcpdelete` would therefore hang indefinitely.
2. **Open Connect's TCP `5277` rule sits outside `wcp_packets`:** In Open
   Connect's install-composed `jci-fw.sh` (`cmu/installer/core/oc-compose.c`),
   the Wireless Android Auto rule (`-i wlan0 -s 192.168.100.0/24 --dport 5277`)
   is appended directly to `INPUT`, so `jci-fw.sh wcpdelete` does **not**
   remove it. While `aap_service` binds specifically to `192.168.100.1:5277`
   (which is typically the router/gateway address rather than a DHCP client
   lease), update mode should still gate or remove the `5277` rule in client
   mode rather than relying on address non-overlap (or move TCP `5277` inside
   `wcp_packets` in `oc-compose.c`, where `wcp_packets` already exists in both
   `WCP` and `UCP` branches, to unify gating cleanly).
3. **Unconditional `wlan0` DHCP (`68 -> 67`) and DNS (`53`) rules:** Rules 7–8
   remain active in `INPUT` regardless of Wi-Fi mode. In hotspot client mode,
   `udhcpd` (which binds wildcard `0.0.0.0:67`) must be stopped so nothing
   listens on UDP `67` (avoiding both rogue-DHCP LAN disruption and attack
   surface), and update mode should verify zero processes listen on port `67`
   or `53` bound to `0.0.0.0` or `wlan0`.
4. **Mazda `developer_mode_on_flag` skips the entire IPv4 firewall:** If
   `/data/integration/developer_mode_on_flag` exists, `start_network.sh` never
   runs `jci-fw.sh`, leaving IPv4 netfilter modules (`x_tables.ko`,
   `ip_tables.ko`, `iptable_filter.ko`) unloaded and no IPv4 `filter` table
   registered (completely unfiltered, functionally equivalent to `INPUT ACCEPT`,
   though `iptables -L INPUT` fails or returns empty output rather than
   printing `policy ACCEPT`). It also starts `/usr/sbin/httpd -p 80 -h
   /jci/gui`, exposing every wildcard IPv4 listener (`80`, `36000`, `3000`,
   `7000`, `3722`, `2011`, `6010`, `7035`, `2700`, `2766`, `2800`, plus `3001`
   if dual-stack under Linux's default `bindv6only = 0`) on every interface
   including `wlan0`. Note that Open Connect's own **Developer options**
   (UART/SSH) **never** create `developer_mode_on_flag` and leave `jci-fw.sh`
   intact.
5. **Never call `jci-fw.sh stop` or `jci-fw.sh restart`:** `do_stop` flushes
   all rules and sets `INPUT ACCEPT` / `FORWARD ACCEPT`, and `restart` invokes
   `do_stop` followed by `do_start` **without** the `WCP` argument (leaving a
   momentary wide-open window and wiping `wcp_packets`).

### Effective IPv6 policy (Observed)

- Rootfs ships the IPv6 netfilter modules under
  `/lib/modules/3.0.35/kernel/net/ipv6/netfilter/` (`ip6_tables.ko`,
  `ip6table_filter.ko`, `ip6table_mangle.ko`, `ip6table_raw.ko`,
  `ip6_queue.ko`, `nf_conntrack_ipv6.ko`, `nf_defrag_ipv6.ko`, and `ip6t_*`),
  **but neither `start_network.sh` nor `jci-fw.sh` ever loads them**.
- `ip6tables -L -n -v` produced no table output (empty stdout; the IPv6
  `filter` table is not registered in the kernel).
- As a result, **IPv6 has zero packet filtering on the CMU**. Any interface
  without `disable_ipv6 = 1` auto-configures `fe80::/64` and SLAAC prefixes
  (`accept_ra = 1`) and directly exposes `:::3001` (`dbus-daemon` HMI bus),
  `:::7000` (`carplayd`), and `:::5353` / ephemeral UDP6 (`mdnsd`).

### Peer-reachability matrix by mode

| Mode / interface | Evidence basis | Reachable IPv4 services | Reachable IPv6 services | Notes |
| --- | --- | --- | --- | --- |
| **`eth1` (USB-Ethernet, normal WCP mode)** | **Observed** (live probe from bench peer; `runs/network-exposure-2026-12-04/peer-reachability-probe.txt`) | `36000/tcp` (`sshd`, pubkey-only) **OPEN**; `3000`, `3001`, `7000`, `3722`, `2011`, `6010`, `7035`, `2700`, `2800`, `5277` returned non-zero (`CLOSED/FILTERED` in wrapper; `iptables INPUT DROP`, and `5277` not bound on `eth1`); `2766` not probed (`INPUT DROP`) | **`3001/tcp` (`dbus-daemon` HMI) and `7000/tcp` (`carplayd`) DIRECTLY OPEN**; `36000/tcp` returned non-zero (`CLOSED/FILTERED` in wrapper; no `:::36000` listener / `AddressFamily inet`); `5353/udp` + ephemeral `mdnsd` unfiltered | `eth1` has `disable_ipv6 = 0` and no `ip6tables`. Bench SSH is opt-in dev access, not a production dependency. |
| **`wlan0` CarPlay / AA AP mode (`192.168.100.1/24`)** | **Observed** (live rules, sysctls & socket table) | `67/udp` (`udhcpd`, `sport 68`), `5353/udp`, `7000/tcp`, `32768–61000/tcp+udp` (`mdnsd` ephemeral + AirPlay dynamic ports), `5277/tcp` (`aap_service`, composed rule). `36000/tcp` explicitly `DROP`ped. | **None** while `wlan0.disable_ipv6 = 1` holds | `5000/tcp` and `53/tcp+udp` are permitted by `iptables`, but no wildcard daemon listened on them at capture (`L_settings` bound `127.0.0.1:5000` only). |
| **Mazda `developer_mode_on_flag` branch** | **Source-backed** (`start_network.sh`; not triggered live) | **All** wildcard IPv4 listeners (`80/tcp` `httpd`, `36000/tcp` `sshd` even on `wlan0`, `3000`, `7000`, `3722`, `2011`, `6010`, `7035`, `2700`, `2766`, `2800`, `67/udp`, `5353/udp`, plus `3001/tcp` if dual-stack under default `bindv6only = 0`) | Same as above (`disable_ipv6` governed separately by `start_wifi.sh` / interface default) | `start_network.sh` skips `jci-fw.sh` entirely, leaving IPv4 netfilter modules unloaded (unfiltered, functionally equivalent to `INPUT ACCEPT`, with no `filter` table registered). Updater must fail closed unless it positively verifies `Chain INPUT (policy DROP`, `Chain FORWARD (policy DROP`, and `wlan0` TCP `36000` `DROP` ahead of wildcard `36000` `ACCEPT` (and refuse if `developer_mode_on_flag` exists or `iptables` fails/returns empty output). |
| **`wlan0` hotspot client (`STA`) mode** | **Source-backed + partial live attempt** (`WIFI_SetMode(100, 1)` stayed in AP mode) | **Pending live check.** With all `wcp_packets` jumps drained + `5277` gated + `udhcpd` stopped + AP bring-up quiesced: **0** inbound listeners expected. Without removing `wcp_packets` on a `192.168.100.0/24` hotspot: CarPlay/AA ports exposed. | **None if `default.disable_ipv6 = 1`, `wlan0.accept_ra = 0`, and `wlan0.disable_ipv6 = 1` hold** across AP→STA switch; **critical exposure (`3001`, `7000`)** if `wlan0` is recreated while `default.disable_ipv6 = 0` or IPv6 is re-enabled | Must be measured live with peer probing across AP → STA → AP and reboot once `#54` wires Connected Services Wi-Fi client mode. |

### Note on live `WIFI_SetMode(100, 1)` attempt

Invoking `WIFI_SetMode(100, 1)` on `cmu-bench` (`74.00.324A NA`, where Mazda's
Connected Services UI variant is not yet wired and Wireless CarPlay/AA AP mode
was active) restarted `udhcpd`/`hostapd` (new PIDs) but left `wlan0` in
`type AP` on `192.168.100.1/24` with `wcp_packets` active and
`wlan0.disable_ipv6 = 1` — and Open Connect's Wireless AA supervisor
(`cmu/features/aa/wireless.c`) also actively calls `WIFI_SetMode(100, 2)` when
a paired phone connects. Consequently, live STA (`managed`) mode behavior —
`wpa_supplicant`, DHCP client (`udhcpc`), `/etc/resolv.conf`, `wlan0`
`disable_ipv6` persistence across interface mode switches, AP-bring-up
quiescing, and hotspot peer reachability — remains unmeasured and is a
mandatory follow-up gate before `#54` ships.

---

## TLS, `curl`, OpenSSL & CA trust inventory (Observed + Source-backed)

Live inspection on `cmu-bench` (`74.00.324A NA`) established that stock CMU
HTTP/TLS tooling **cannot** be reused for GitHub Releases downloads:

| Component | Observed version / artifact | Measured facts |
| --- | --- | --- |
| `/usr/bin/curl` | `curl 7.23.1 (arm-oe-linux-gnueabi) libcurl/7.23.1 zlib/1.2.5` | **Compiled WITHOUT SSL/TLS/HTTPS support:** `Protocols: dict ftp gopher http imap pop3 rtsp smtp`; `Features: Largefile libz`. Stock `curl` cannot initiate HTTPS at all. |
| `/usr/bin/openssl` | `OpenSSL 1.0.1u  22 Sep 2016` (built `Fri Feb 14 18:03:59 2020`, `linux-armv4`, `OPENSSLDIR: "/usr/lib/ssl"`) | Upstream EOL since December 2016; **TLS 1.2 maximum** (no TLS 1.3), obsolete cipher/curve defaults, and lacks built-in hostname verification (`X509_VERIFY_PARAM_set1_host` arrived in OpenSSL 1.0.2). |
| `/etc/ssl/certs/cacert.pem` | `214,312` bytes, `136` certificates (`Feb 14 2020` build mtime; sole file in `/etc/ssl/certs/`) | Observed live: `214,312` bytes and `136` certificates. Prior offline header inspection (`https-inventory.json`, [#58](https://github.com/aeharding/open-connect/issues/58)) identified it as a **2012 Mozilla CA bundle**, and offline host-controlled testing (`old-ca-github-check.json`, [#58](https://github.com/aeharding/open-connect/issues/58)) confirmed it fails certificate verification for GitHub, the GitHub API, and GitHub release-asset endpoints; a current trust store passed. |

This supersedes the earlier offline assumption in
[#54](https://github.com/aeharding/open-connect/issues/54) that swapping
`cacert.pem` for stock `curl` might be sufficient: even with a current CA
bundle, stock `/usr/bin/curl` has no HTTPS protocol handler compiled in, and
stock `OpenSSL 1.0.1u` is unsuitable for modern internet TLS. Consistent with
[#58](https://github.com/aeharding/open-connect/issues/58), Open Connect must
**not** replace Mazda's shared libraries (`libssl`/`libcrypto`) or
`/etc/ssl/certs/cacert.pem`.

---

## Reachable component risk & mitigation review

Following [#58](https://github.com/aeharding/open-connect/issues/58), component
age alone is not treated as proof of a specific exploit; risk is scoped to
actual reachability and concrete mitigations:

| Component | Actual reachability | Risk summary | Required mitigation |
| --- | --- | --- | --- |
| **IPv6 stack + absent `ip6tables`** (`dbus-daemon` `:::3001`, `carplayd` `:::7000`, `mdnsd` `:::5353`) | **Live-confirmed reachable** over `eth1` IPv6; blocked on `wlan0` only by `wlan0.disable_ipv6 = 1` | Any link-local or SLAAC peer on an IPv6-enabled interface bypasses `iptables` and establishes TCP connections directly to the HMI D-Bus daemon (`:::3001`) and `carplayd` (`:::7000`). (Only the `<listen>` lines of `/etc/dbus-1/{hmi,service}.conf` were captured; D-Bus `<auth>`/`<policy>` rules — e.g., whether `ANONYMOUS` TCP auth is enabled — were not inspected, so unauthenticated bus invocation remains unverified beyond confirmed TCP reachability.) | Set `net.ipv6.conf.default.disable_ipv6 = 1` and `net.ipv6.conf.wlan0.accept_ra = 0` before switching modes, assert `wlan0.disable_ipv6 = 1` and zero non-loopback IPv6 addresses on `wlan0` before/after the switch (optionally loading `ip6_tables` + `ip6table_filter` with `INPUT`/`FORWARD` `DROP` as defense-in-depth); never assume `ip6tables` is active. On bench/LANs, avoid attaching `eth1` to untrusted IPv6 networks. |
| **`carplayd` (`7000`, `32768–61000`), `mdnsd` (`5353`), `aap_service` (`5277`)** | Reachable on `wlan0` from `192.168.100.0/24` while AP rules are active | Safe on the CMU's own WPA2-PSK AP (paired phones only), but exposed to arbitrary LAN/hotspot peers if an external hotspot uses `192.168.100.0/24`. | Quiesce CarPlay / Wireless AA AP bring-up for update mode, drain **all** `wcp_packets` jump rules in `INPUT` (verifying zero remain; `wcpdelete` removes only one rule and is non-idempotent), and remove/gate TCP `5277` during hotspot client mode (or move `5277` inside `wcp_packets` in `oc-compose.c`); check presence before restoring AP rules to avoid duplicates with `NMS_svc`. |
| **`udhcpd` (`67/udp`) & unconditional `wlan0` `67`/`53` rules** | `jci-fw.sh` permits inbound `wlan0` `68->67` and `53` in all modes | Leaving `udhcpd` active in client mode would both serve rogue DHCP on the hotspot/LAN and expose BusyBox `udhcpd` to peers. | Stop `udhcpd` in client mode and verify no process binds port `67` or `53` on `0.0.0.0` or `wlan0`. |
| **`/usr/sbin/sshd` (`36000/tcp`, `AddressFamily inet`)** | Started unconditionally at boot by `start_network.sh`; `DROP`ped on `wlan0`, `ACCEPT`ed on all non-`wlan0` interfaces (`eth1`, `usb0`, and `eth0` if enabled) | `sshd_config` authorizes `/config-mfg/authorized_keys` (plus any opt-in owner/bench key path when enabled) and sets `PermitRootLogin yes`, `PubkeyAuthentication yes`, `PasswordAuthentication no`, `ChallengeResponseAuthentication no`, `PermitEmptyPasswords yes`, `UsePrivilegeSeparation no`, `StrictModes no`, `AllowAgentForwarding yes`, `AllowTcpForwarding yes`, and `Banner /config-mfg/fgsn.dat` (pre-auth disclosure of the factory serial number on wired interfaces). Do **not** infer unauthenticated root login (`PasswordAuthentication` and `ChallengeResponseAuthentication` are both `no`, so pubkey auth is required), though lack of privilege separation increases pre-auth bug impact on wired interfaces. | Keep `wlan0` TCP `36000` `DROP` ahead of wildcard `36000` `ACCEPT`; never depend on SSH for updates; keep Developer SSH opt-in (`Off` by default) and wired-only. Record exact `sshd -V` string during follow-up advisory triage. |
| **Mazda `developer_mode_on_flag` (`/usr/sbin/httpd :80`)** | Inactive on stock & Open Connect installs | Skips `jci-fw.sh`, leaving IPv4 netfilter modules unloaded (unfiltered, functionally equivalent to `INPUT ACCEPT`, with no `filter` table registered) and exposing every wildcard service + plaintext HTTP `/jci/gui` on all interfaces. | Updater fails closed if `/data/integration/developer_mode_on_flag` exists, if `iptables` fails or returns empty output, or unless it positively verifies `Chain INPUT (policy DROP`, `Chain FORWARD (policy DROP`, and `wlan0` TCP `36000` `DROP` ahead of wildcard `36000` `ACCEPT`. |
| **Stock `curl 7.23.1` / `OpenSSL 1.0.1u` / `cacert.pem` (2012 Mozilla bundle per `https-inventory.json`)** | Outbound only (if invoked) | `curl` has no HTTPS support; `OpenSSL 1.0.1u` is EOL with no TLS 1.3 or 1.0.2+ hostname verification; the 2012 CA store rejects GitHub. | Never call stock `curl` or link OEM `libssl` for online updates; use an Open Connect-owned modern static TLS client + current CA bundle + embedded-key signing. |
| **`Linux 3.0.35` IPv4/802.11 (`wl12xx`), `wpa_supplicant`, DHCP client, DNS** | Directly exposed to hotspot AP / gateway in client mode even with `INPUT DROP` | Old kernel and wireless client daemons cannot be wholesale upgraded without OEM firmware changes; L2 Wi-Fi, ARP, DHCP, DNS, and `ESTABLISHED` TCP traffic still reach kernel/client parsers. | Keep client mode strictly **explicit, user-initiated, and parked-only** (minimal exposure window); prefer owner-controlled personal hotspot or trusted home Wi-Fi (noting hotspot/NAT is useful separation, not the security boundary); record exact `wpa_supplicant` / DHCP client versions for advisory review once live client mode runs. |

---

## Update-mode security architecture requirements for `#54` (Proposed)

Any online updater implemented under
[#54](https://github.com/aeharding/open-connect/issues/54) must satisfy all of
the following requirements before qualification:

### 1. Zero externally reachable management services & pre-flight checks

- Require **no** externally reachable SSH, HTTP, or control daemon on the CMU;
  bench/Developer SSH remains strictly opt-in and non-required.
- Refuse to enter update mode (fail closed) unless all of the following are
  **positively verified** (treating any command error, unloaded table, or empty
  `iptables` output as unsafe):
  - `/data/integration/developer_mode_on_flag` does **not** exist;
  - `iptables -L -n -v` succeeds (`-v` is required so the `in`/`out` interface
    columns appear) and explicitly reports both `Chain INPUT (policy DROP` and
    `Chain FORWARD (policy DROP` (never check negatively for `policy ACCEPT`,
    which fails open when `iptable_filter.ko` is unloaded);
  - the `INPUT` chain contains the `-i wlan0` TCP `36000` `DROP` rule **ahead
    of** the wildcard TCP `36000` `ACCEPT` rule; and
  - `net.ipv6.conf.wlan0.disable_ipv6` is `1` and `wlan0` holds zero
    non-loopback IPv6 addresses.

### 2. Mode-transition firewall & IPv6 discipline (preserving projection)

- **Entering hotspot update mode (`wlan0` STA):**
  1. **Quiesce CarPlay / Wireless Android Auto AP bring-up** (including Open
     Connect's Wireless AA supervisor in `cmu/features/aa/wireless.c`, which
     actively calls `WIFI_SetMode(100, 2)` when a paired phone connects) for
     the full duration of update mode so a paired phone cannot flip `wlan0`
     back into AP mode mid-update.
  2. **Close the IPv6 TOCTOU race before switching modes:** set
     `net.ipv6.conf.default.disable_ipv6 = 1` (so a recreated `wlan0` inherits
     IPv6 disabled without disturbing existing `eth1`/`lo`) and
     `net.ipv6.conf.wlan0.accept_ra = 0` **before** switching `wlan0` to client
     mode, then positively verify `net.ipv6.conf.wlan0.disable_ipv6 = 1` and
     zero non-loopback IPv6 addresses on `wlan0` after the transition. Never
     assume `ip6tables` is loaded; optionally load the shipped `ip6_tables.ko`
     and `ip6table_filter.ko` with `INPUT DROP` and `FORWARD DROP` as
     defense-in-depth.
  3. **Drain all `wcp_packets` jumps (handling non-idempotency):** because
     `jci-fw.sh wcpset` inserts unconditionally and `jci-fw.sh wcpdelete`
     removes only one rule while masking `$IPTABLES -D` errors with an
     unconditional `exit 0` (never use `jci-fw.sh wcpdelete` as a loop
     condition!), invoke `/usr/sbin/iptables -D INPUT -i wlan0 -s 192.168.100.0/24 -j wcp_packets`
     directly in a bounded loop and positively verify via `iptables -L INPUT -n -v`
     that zero `wcp_packets` jump rules remain so a `192.168.100.0/24` hotspot
     cannot hit `wcp_packets`.
  4. **Gate Open Connect's TCP `5277` rule:** remove or gate the `INPUT`
     `-i wlan0 -s 192.168.100.0/24 --dport 5277` rule while in client mode
     (or move TCP `5277` inside `wcp_packets` in `oc-compose.c` to unify gating
     across both `WCP` and `UCP` modes).
  5. **Verify DHCP/DNS sockets are absent:** stop `udhcpd` and verify no
     process listens on port `67` or `53` **bound to `0.0.0.0` or `wlan0`**
     (`udhcpd` binds wildcard `0.0.0.0:67`).
  6. Never invoke `jci-fw.sh stop` or `jci-fw.sh restart`.
- **Returning to CarPlay / Wireless Android Auto mode (`wlan0` AP):**
  - Check whether the `wcp_packets` jump rule is already present (avoiding
    duplicates with `NMS_svc`) before calling `jci-fw.sh wcpset` (when Wireless
    CarPlay — or Wireless Android Auto if TCP `5277` is moved into
    `wcp_packets` — is enabled), check before restoring the `wlan0`
    `192.168.100.0/24` TCP `5277` rule (when Wireless Android Auto is enabled
    and kept directly in `INPUT`), and re-enable CarPlay / Wireless AA AP
    supervision. Do not apply blind port closures that break OEM projection.

### 3. Open Connect-owned unprivileged TLS downloader & current CA bundle

- Ship a **maintained, statically linked ARMv7 HTTPS client** (e.g., backed by
  **mbedTLS 3.6 LTS** or **rustls**) with an **Open Connect-scoped current root
  CA bundle** inside Open Connect's own storage — leaving
  `/etc/ssl/certs/cacert.pem` and all OEM shared libraries untouched. Because
  the CMU runs `Linux 3.0.35` and `getrandom(2)` was added in Linux 3.17, the
  client's CSPRNG must fall back cleanly to `/dev/urandom` on `ENOSYS`.
- Enforce **TLS 1.2+ / TLS 1.3**, strict certificate chain validation, SNI +
  SAN hostname matching, and **certificate time validity** (fail closed if the
  CMU wall clock is unset/implausible, such as `1970-01-01` after a cold boot
  without GPS/time sync; never disable date checks).
- **Allowlist redirect origins rather than hardcoding static IPs:** GitHub
  Releases API (`api.github.com`) and release downloads redirect to GitHub's
  CDN object hosts (e.g., `objects.githubusercontent.com` /
  `release-assets.githubusercontent.com`), and hotspot operation requires
  normal DHCP (`67/68`), DNS (`53`), and valid time rather than a brittle
  static `github.com` IP rule. Enforce an explicit HTTPS host allowlist across
  redirects, forbid HTTPS→HTTP downgrades, cap redirect depth, and enforce
  strict connect/idle/total timeouts and maximum response sizes.
- Run network download **unprivileged** where feasible (non-root UID/GID with
  write access restricted to a bounded temporary staging directory, separate
  from privileged installation).

### 4. Independent cryptographic verification before privileged writes

- Embed an **Open Connect release signing public key** (e.g., Ed25519) in the
  installed local verification binary.
- Before any privileged write or staging commit, the installer independently
  verifies:
  1. The release manifest signature against the embedded project key (so a
     compromised CA, CDN, or DNS server cannot forge an update).
  2. Exact SHA-256 digest of the downloaded release package against the signed
     manifest.
  3. Exact firmware/region compatibility (`74.00.324A NA`, `74.00.324A EU`,
     `74.00.333A ADR`), version/anti-rollback policy, compressed and
     **uncompressed** extraction size limits (zip-bomb defense), and strict
     archive member validation (safe relative paths only; rejecting symlinks,
     hardlinks, device nodes, `..` traversal, duplicate archive members, and
     unexpected entries).
- **Never** execute downloaded scripts directly and **never** expose a
  TLS-verification bypass flag.
- Feed the verified package into the **same staging and parked-only activation
  transaction path** used by USB updates, keeping USB offline maintenance and
  recovery completely independent of networking and the GUI.

### 5. Required fault-injection qualification before shipping `#54`

Before online updates leave experimental status, qualify every failure mode on
`cmu-bench` and confirm **installed behavior, settings, and CarPlay/AA state
remain unchanged** after each failure:

- Partial, interrupted, timed-out, or oversized downloads
- Unsigned, malformed, tampered, wrong-target, or downgraded packages
- Invalid/expired/self-signed TLS certificates and unset CMU clock (`1970-01-01`)
- Unexpected redirect hostnames, redirect loops, and HTTPS→HTTP downgrades
- Offline network, captive portal responses, and DNS resolution failures
- ACC OFF / sudden power loss mid-download and mid-Wi-Fi-mode-switch
  (confirming clean recovery to CarPlay/AA AP mode with firewall and IPv6
  invariants intact on the next cold boot)

---

## Scope & remaining qualification limits

- **Measured live on `cmu-bench` (`74.00.324A NA`):** Interface/route/sysctl
  state, full `netstat -tulnp` socket-to-process inventory, live IPv4
  `iptables` filter/nat/mangle rules, absence of IPv6 netfilter tables, live
  `eth1` IPv4 + IPv6 peer-reachability probing (confirming IPv6 exposure of
  `:::3001` and `:::7000`), and live `curl` / `OpenSSL` / `cacert.pem`
  inventory.
- **Not yet measured live (required follow-up gates):**
  1. **Live `wlan0` hotspot-client (`STA`) qualification** once
     [#54](https://github.com/aeharding/open-connect/issues/54) wires Connected
     Services Wi-Fi client mode: actual `wpa_supplicant` / DHCP client
     processes and sockets, `/etc/resolv.conf`, `default.disable_ipv6 = 1` and
     `wlan0.disable_ipv6 = 1` persistence across AP → STA → AP and reboot,
     CarPlay / Wireless AA AP quiescing, draining `wcp_packets` / `5277`
     gating, and live peer-reachability probing over the hotspot subnet
     (including a `192.168.100.0/24` hotspot subnet collision test).
  2. **Live verification of Mazda's `developer_mode_on_flag` branch** (currently
     source-backed from `start_network.sh`).
  3. **Live on-CMU HTTPS fetch & fault-injection suite** using the future
     statically linked Open Connect TLS downloader against GitHub Releases and
     CDN redirects.
  4. **Targeted advisory & config check** against exact live binary versions of
     `sshd`, `dbus-daemon` (including full `/etc/dbus-1/{hmi,service}.conf`
     `<auth>`/`<policy>` rules), `wpa_supplicant`, and the DHCP client once
     client mode is captured.
  5. **EU `74.00.324A` and ADR `74.00.333A` script parity** (live bench capture
     covers NA `74.00.324A` only; real-car validation remains pending).
- **Security boundary honesty:** A phone hotspot or home NAT provides useful
  network separation, **not** the security boundary. This qualification scopes
  Open Connect's claim to the updater design and measured CMU network exposure;
  it does not claim to eliminate every pre-existing vulnerability in Mazda's
  `Linux 3.0.35` firmware.
