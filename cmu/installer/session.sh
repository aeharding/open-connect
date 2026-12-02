#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
set -eu

if test "${1:-}" = --diag-body; then
    diag_reason=${2:-}
    printf '=== SYSTEM ===\n'
    for kv in \
        loadavg:/proc/loadavg \
        thermal_c:/sys/class/thermal/thermal_zone0/temp \
        ap_ch_is_dominant:/sys/module/wl12xx/parameters/ap_ch_is_dominant \
        bt_coex_state:/sys/devices/platform/sdhci-esdhc-imx.1/mmc_host/mmc0/mmc0:0001/mmc0:0001:2/wl12xx/bt_coex_state \
        tcp_low_latency:/proc/sys/net/ipv4/tcp_low_latency \
        tcp_rmem:/proc/sys/net/ipv4/tcp_rmem \
        usb_role_mode:/proc/driver/usbroleswitch/0/mode; do
        p=${kv#*:}
        val=
        if test -r "$p" && { read -r val < "$p" || test -n "$val"; } 2>/dev/null; then
            printf '%s=%s\n' "${kv%%:*}" "$val"
        else
            printf '%s=<unavailable>\n' "${kv%%:*}"
        fi
    done

    printf '%s\n' '--- mounts ---'
    head -n 40 /proc/self/mounts 2>/dev/null || :
    printf '%s\n' '--- meminfo ---'
    head -n 18 /proc/meminfo 2>/dev/null || :
    printf '%s\n' '--- stat ---'
    head -n 8 /proc/stat 2>/dev/null || :
    printf '%s\n' '--- interrupts ---'
    awk '
        NR == 1 { ncpu = NF; print; next }
        {
            s = 0
            for (i = 2; i <= NF && i <= ncpu + 1; i++) {
                if ($i ~ /^[0-9]+$/) s += $i
                else break
            }
            if (s > 0) print
        }
    ' /proc/interrupts 2>/dev/null | head -n 60 || :

    printf '%s\n' '--- procs ---'
    for proc_dir in /proc/[0-9]*; do
        read -r comm 2>/dev/null < "$proc_dir/comm" || continue
        case "$comm" in
            carplayd|L_jciCARPLAY|L_jciAAPA|L_jciUSBMGR|L_jciVBS|L_jciNAVI|L_jciMMUI|L_jciBCA|jcinavi|lvds_service|opera|ignition|hostapd|aap_service|ipoddev_full_auth|dmserver)
                printf 'pid=%s comm=%s ' "${proc_dir##*/}" "$comm"
                awk '{ sub(/^.*\) /, ""); printf "nice=%s utime=%s stime=%s ", $17, $12, $13 }' \
                    "$proc_dir/stat" 2>/dev/null || :
                awk '/^VmRSS:/ { printf "rss=%s %s", $2, $3 }' "$proc_dir/status" 2>/dev/null || :
                printf '\n'
                ;;
        esac
    done

    printf '%s\n' '--- d_state_procs ---'
    for proc_stat in /proc/[0-9]*/stat; do
        read -r line 2>/dev/null < "$proc_stat" && printf '%s\n' "$line"
    done | awk '
        {
            p = index($0, "("); q = 0
            for (i = length($0); i > p; i--) if (substr($0, i, 1) == ")") { q = i; break }
            if (p < 3 || !q) next
            pid = substr($0, 1, p - 2)
            comm = substr($0, p + 1, q - p - 1)
            rest = substr($0, q + 2)
            n = split(rest, f, " ")
            if (n < 2 || f[1] != "D") next
            printf "pid=%s ppid=%s comm=%s state=%s", pid, f[2], comm, f[1]
            if (n >= 17) printf " nice=%s utime=%s stime=%s", f[17], f[12], f[13]
            printf "\n"
        }
    ' 2>/dev/null | head -n 24 || :

    printf '%s\n' '--- top_procs ---'
    for proc_stat in /proc/[0-9]*/stat; do
        read -r line 2>/dev/null < "$proc_stat" && printf '%s\n' "$line"
    done | awk '
        {
            p = index($0, "("); q = 0
            for (i = length($0); i > p; i--) if (substr($0, i, 1) == ")") { q = i; break }
            if (!p || !q) next
            pid = substr($0, 1, p - 2)
            comm = substr($0, p + 1, q - p - 1)
            rest = substr($0, q + 2)
            n = split(rest, f, " ")
            if (n < 17) next
            tot = f[12] + f[13]
            if (tot > 0) printf "%012d pid=%s comm=%s nice=%s utime=%s stime=%s\n", tot, pid, comm, f[17], f[12], f[13]
        }
    ' 2>/dev/null | sort -r | head -n 12 | sed 's/^[0-9]* //' || :

    if test -r /proc/bus/input/devices; then
        printf '%s\n' '--- input_devices ---'
        awk '/^(N: Name=|H: Handlers=)/' /proc/bus/input/devices 2>/dev/null | head -n 40 || :
    fi

    printf '=== NETWORK ===\n--- net_dev ---\n'
    head -n 20 /proc/net/dev 2>/dev/null || :
    printf '%s\n' '--- snmp_tcp ---'
    awk '/^Tcp:/' /proc/net/snmp 2>/dev/null || :
    printf '%s\n' '--- netstat_tcpext ---'
    awk '/^TcpExt:/' /proc/net/netstat 2>/dev/null || :
    printf '%s\n' '--- net_tcp ---'
    awk 'NR==1 || ($2 !~ /^0100007F:/ && $3 != "00000000:0000")' /proc/net/tcp 2>/dev/null | head -n 40 || :
    printf '%s\n' '--- wlan_arp ---'
    awk '$NF == "wlan0" && $1 ~ /^192\.168\.100\./' /proc/net/arp 2>/dev/null || :

    redact='serialnumber|serial[=:]|serialid|product:|manufacturer:|ssid|passphrase|psk|password|ocusb[|]|token|devicename|friendlyname|btname|vin[=:]|(^|[^a-z])imei|udid'

    printf '=== WIRELESS ===\n--- iw_info ---\n'
    timeout -t 2 /usr/sbin/iw dev wlan0 info 2>/dev/null |
        awk -v d="$redact" 'tolower($0) !~ d' | head -n 20 || :
    printf '%s\n' '--- iw_station_dump ---'
    timeout -t 2 /usr/sbin/iw dev wlan0 station dump 2>/dev/null | head -n 60 || :
    printf '%s\n' '--- iptables_dscp ---'
    timeout -t 2 /usr/sbin/iptables -t mangle -L POSTROUTING -nv 2>/dev/null | head -n 30 || :

    if test "$diag_reason" != acc_off; then
        ip=$(awk '
            $NF == "wlan0" && $1 ~ /^192\.168\.100\.[1-9][0-9]*$/ && $3 ~ /^0x[1-9a-fA-F]/ {
                split($1, octets, ".")
                if (octets[4] >= 1 && octets[4] <= 254) {
                    print $1
                    exit
                }
            }' /proc/net/arp 2>/dev/null || :)
        if test -n "$ip"; then
            printf '%s\n' '--- wlan_rtt ---'
            timeout -t 4 /bin/busybox ping -c 3 -W 1 -- "$ip" 2>/dev/null | head -n 15 || :
        fi
    fi

    printf '=== HUD / DEVMGR ===\n'
    if test -f /tmp/open-connect/feature/hud-nav.on && test ! -L /tmp/open-connect/feature/hud-nav.on; then
        printf 'hud_nav_flag=1\n'
    else
        printf 'hud_nav_flag=0\n'
    fi
    if test -f /tmp/devmgr_config_edit.xml && test ! -L /tmp/devmgr_config_edit.xml; then
        printf '%s\n' '--- devmgr_config_edit ---'
        grep -E 'NaviSupported|NaviCompId|NativeNaviSupported|bWifiSupport|bOOBSupport|uiIAPRestartChargingThreshold' \
            /tmp/devmgr_config_edit.xml 2>/dev/null | head -n 16 || :
    fi
    if test -f /tmp/devmgr_debug.txt && test ! -L /tmp/devmgr_debug.txt; then
        printf '%s\n' '--- devmgr_debug (non-ping tail) ---'
        tail -n 1000 /tmp/devmgr_debug.txt 2>/dev/null |
            awk -v d="$redact" '!/Ping handler Called/ && tolower($0) !~ d' | tail -n 80 || :
    fi

    printf '=== DMESG (tail) ===\n'
    timeout -t 2 /bin/busybox dmesg 2>/dev/null | tail -n 250 |
        awk -v d="$redact" 'tolower($0) !~ d' || :

    if test -f /var/log/running_log/log && test ! -L /var/log/running_log/log; then
        printf '=== SYSTEM LOG (filtered) ===\n'
        tail -n 6000 /var/log/running_log/log 2>/dev/null |
            awk -v d="$redact|phonebook|contact|gps|lat=|lon=|nmea" '
                /CMU_NATIVE_BYPASS|QuickStart|Disclaimer|IntroAnimation|CarPlay|carplayd|AirPlay|AAPA|aap_service|VBS|HUD|NAVI|Navi|jcinavi|NNG|Route|devmgr|ipod|wl12|wlcore|hostapd|open-connect|TouchScreen|HIDReport|BLUEGO|BDS|TUI|tuireader|evdev|InputKnob|InputTouch|PressKey|SelectDevice|ScreenResource|USBMGR|usbmgr|AOA|BCA|CDRP|NMS|PowerSource|ChargingThreshold|usbroleswitch/ &&
                !/UnderSpeed|ExceedSpeed|Unknown context CarPlayUI|\[PlatformAudio\]|LimitedUI not change|AudioFocusChangeNotify.*not support/ &&
                tolower($0) !~ d
            ' | tail -n 400 || :
    fi
    exit 0
fi

work=$1
source=$2
runtime=
token=

post_restart() (
    trap - EXIT HUP INT TERM
    R=/tmp/open-connect
    D=/tmp/mnt/data_persist/open-connect
    P=$work
    test -f "$R/selected" && test -f "$R/feature/index.html" || exit 1
    . "$work/service.sh"
    if test "${1:-}" != locked; then
        service_lock usb
    fi
    private_dir "$D" && record_read && test "$R_PHASE" = active || exit 1
    test "$(current_boot_id)" = "$R_BOOT" && test "$(cat "$R/selected")" = "$R_CURRENT" || exit 1
    grep -F -q '<meta name="open-connect-notice" content="installed"' "$R/feature/index.html" || exit 1
    file "$D/packages/$R_BACKEND/files.sha256" &&
        sha_is "$D/packages/$R_BACKEND/files.sha256" "$R_BACKEND" || exit 1
    test "$(awk '$2 != "INSTANCE" { print $1 " " $2 }' "$work/files.sha256")" = \
        "$(awk '$2 != "INSTANCE" { print $1 " " $2 }' "$D/packages/$R_BACKEND/files.sha256")" || exit 1
    ids=$(service_usb_observe "$R_NOTICE") && id=$(service_usb_source "$source") || exit 1
    case ";$ids" in
        *";$id;"*) exit 0 ;;
    esac
    exit 1
)

navigate() {
    dbus-send --address=unix:path=/tmp/dbus_hmi_socket --type=method_call \
        --print-reply --reply-timeout=3000 --dest=com.jci.OPERA_IHU_PRIMARY \
        /com/jci/OPERA_IHU_PRIMARY com.jci.opera_IHU_PRIMARY.Navigate "string:$1" >/dev/null
}

entry_live() {
    test ! -f "$runtime/closed" && test -f "$source/run.sh" &&
        test "$(readlink -f /tmp/open-connect/usb-runtime)" = "$runtime"
}

cleanup() {
    trap - EXIT HUP INT TERM
    # Native liveness polling closes this popup. Teardown never navigates Opera.
    exec 9>&-
    if test -n "$runtime" && test -d "$runtime"; then
        : > "$runtime/closed"
        sh "$runtime/usb-service.sh" stop || :
    fi
    rm -f "$work"/*
    rmdir "$work"
}

trap cleanup EXIT
trap 'exit 1' HUP INT TERM

if test -x "$work/install" && test ! -L "$work/install"; then
    for v in sda1 sdb1 sdc1 sdd1; do
        if test -f "/tmp/mnt/$v/open-connect-log" && test ! -L "/tmp/mnt/$v/open-connect-log"; then
            (timeout -t 15 sh "$work/session.sh" --diag-body usb </dev/null || :) |
                timeout -t 30 "$work/install" --write-diag usb >/dev/null 2>&1 || :
            break
        fi
    done
fi

if post_restart; then exit 0; fi
runtime=$(sh "$work/usb-service.sh")
# Done can finish while the replacement listener is being staged. Keep that
# listener for installed Settings, but do not replace its already-owned UI.
if post_restart; then exit 0; fi

# Keep the listener record compatible with older installed clients/services.
# The staged module checks the actual child and owned socket, not a claimed port.
. "$runtime/service.sh"
read -r pid start served extra < /tmp/open-connect/usb-listener
test "$served" = "$runtime" && test -z "$extra" || exit 1
if service_owns_listener "$pid" "$start" "$runtime" 15557; then
    port=15557
else
    exit 1
fi

token=$(cat "$runtime/token")
test "${#token}" -eq 32 || exit 1
case "$token" in
    *[!a-f0-9]*) exit 1 ;;
esac

entry_live || exit 0
logger -t open-connect "OCUSB|$token|start"

if test -f /tmp/open-connect/feature/runtime.js &&
    grep -F -q 'OC_USB_OFFER_V1:' /tmp/open-connect/feature/runtime.js; then
    R=/tmp/open-connect
    service_lock usb
    if post_restart locked; then exit 0; fi
    entry_live || exit 0
    service_owns_listener "$pid" "$start" "$runtime" 15557 || exit 1
    name=${runtime##*/}
    test "${#name}" -eq 14 || exit 1
    case "$name" in
        session-??????) ;;
        *) exit 1 ;;
    esac
    case "$name" in
        *[!a-zA-Z0-9-]*) exit 1 ;;
    esac
    # Discovery is offered only after final retained-stick/ownership checks,
    # serialized with Done. An older runner or suppressed session offers nothing.
    (set -C; printf '%s|%s\n' "$name" "$token" > "$runtime/offer.next")
    mv "$runtime/offer.next" "$runtime/offer"
    exec 9>&-
else
    # Stock and older installed releases have no browser-side USB receiver.
    entry_live || exit 0
    # Only node/deadline ownership must precede script delivery. The static
    # loader/popup take over cancellation; Mazda pairs evaluation with onload.
    navigate "javascript:void(setTimeout(function(){var previous=window.__ocUSBLoading;if(previous&&(previous.role!=='usb-discovery'||previous.token==='$token'))return;var old=document.getElementById('oc-maintenance-loader');if(old&&old.parentNode)old.parentNode.removeChild(old);var entry,timer,hold={role:'usb-discovery',token:'$token',get owner(){return window.OpenConnect;},cancel:function(){clearTimeout(timer);if(entry&&entry.parentNode)entry.parentNode.removeChild(entry);if(window.__ocUSBLoading===hold)delete window.__ocUSBLoading;delete hold.owner;hold.owner=null;if(hold.stop){var stop=hold.stop;hold.stop=null;stop();}}};window.__ocUSBLoading=hold;timer=setTimeout(hold.cancel,65000);if(previous)previous.cancel();utility.loadScript('../..$runtime/loader.js',{id:'oc-maintenance-loader',ocToken:'$token',ocPort:$port,ocDiscovery:hold},function(){if(entry&&entry===document.getElementById('oc-maintenance-loader')&&typeof OpenConnectUSBStart==='function')OpenConnectUSBStart(entry);});entry=document.getElementById('oc-maintenance-loader');},0))"
fi

count=0
while test "$count" -lt 300; do
    test ! -f "$runtime/closed" || exit 0
    test -f "$source/run.sh" || exit 0
    test "$(readlink -f /tmp/open-connect/usb-runtime)" = "$runtime" || exit 0
    count=$((count + 1))
    sleep 1
done
