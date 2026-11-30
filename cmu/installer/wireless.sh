#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# One bounded SM process, after VBS and before Device Manager. Nothing is durable.
set -eu
umask 077
export LC_ALL=C PATH=/usr/bin:/bin:/usr/sbin:/sbin
R=/tmp/open-connect/feature
T=/tmp/devmgr_config_edit.xml
sha() { local v; v=$(openssl dgst -sha256 < "$1") || return; printf '%s\n' "${v##* }"; }
hex() { test "${#1}" -eq "$2" && case "$1" in *[!a-f0-9]*) false;; *) true;; esac; }
sha_is() { local d; d=$(sha "$1") && hex "$d" 64 && test "$d" = "$2"; }
absent() { test ! -e "$1" && test ! -L "$1"; }
uuid() {
    local v=$1 d
    case "$v" in ????????-????-????-????-????????????) ;; *) return 1;; esac
    for d in 1 2 3 4; do v=${v%%-*}${v#*-}; done
    test "${#v}" = 32 && case "$v" in *[!a-f0-9]*) false;; *) true;; esac
}
case "${1:-}" in
    --prepare)
        test "$#" = 2
        test "$2" = "$$"
        printf '%s\n' "$$" >&3
        IFS= read -r -t 12 permission <&4
        test "$permission" = go
        exec 3<&- 4<&-;;
    '') test "$#" = 0;;
    *) exit 64;;
esac
test "$(id -u)" = 0
test "$(readlink -f "$R")" = "$R"
test "$(stat -c '%a:%u:%g' "$R")" = 700:0:0
test "$(readlink -f /tmp/open-connect)" = /tmp/open-connect
test "$(stat -c '%a:%u:%g' /tmp/open-connect)" = 700:0:0
test -L /tmp/open-connect/boot-id
test "$(stat -c '%s:%u:%g' /tmp/open-connect/boot-id)" = 36:0:0
live_boot=$(readlink /tmp/open-connect/boot-id) || exit 1
test -f "$R/boot-id" && test ! -L "$R/boot-id" &&
    test "$(wc -c < "$R/boot-id")" -eq 37 && test "$(wc -l < "$R/boot-id")" -eq 1 || exit 1
saved_boot=$(cat "$R/boot-id") || exit 1
uuid "$live_boot" && uuid "$saved_boot" && test -n "$live_boot" && test "$live_boot" = "$saved_boot" || exit 1
absent "$R/wireless-ready"
tune_wireless() {
    local ap=/jci/nms/ap_profiles.xml sw=/jci/scripts/start_wifi.sh t
    { printf '1\n' > /proc/sys/net/ipv4/tcp_low_latency; } 2>/dev/null || :
    { printf '4096 262144 1048576\n' > /proc/sys/net/ipv4/tcp_rmem; } 2>/dev/null || :
    t=$R/ap_profiles.xml
    if test -f "$ap" && test ! -L "$ap" && test "$(readlink -f "$ap")" = "$ap" &&
        absent "$t" && absent "$t.tmp" &&
        sha_is "$ap" 300183f1fc50f7254b3fc3ac5b86f25b974f68ca255fa0317141b850ad71d534; then
        if (set -C; : > "$t.tmp"); then
            if sed -e 's/<beacon_int>100</<beacon_int>40</g' \
                -e 's/<ht_capab>\[SMPS-STATIC\]\[GF\]\[SHORT-GI-20\]\[RX-STBC1\]</<ht_capab>[SHORT-GI-20][RX-STBC1]</g' \
                -e 's/<wpa_pairwise>2</<wpa_pairwise>4</g' \
                -e 's/<logger_syslog_level>2</<logger_syslog_level>4</g' \
                -e 's/<logger_stdout_level>2</<logger_stdout_level>4</g' \
                "$ap" > "$t.tmp" &&
                sha_is "$t.tmp" 6969735cf0c102fb133a8dcdeca9142093add808a4fe40180b88ff394538bb8b &&
                chmod 644 "$t.tmp" && mv "$t.tmp" "$t"; then
                /bin/busybox mount -n -o bind "$t" "$ap" 2>/dev/null || rm -f "$t"
            else rm -f "$t.tmp"; fi
        fi
    fi
    t=$R/start_wifi.sh
    if test -f "$sw" && test ! -L "$sw" && test "$(readlink -f "$sw")" = "$sw" &&
        absent "$t" && absent "$t.tmp" &&
        sha_is "$sw" 6fd8a5da8eb8fee021c07a18400afcfc907d5141a01993fe9490ec6d6d5f9cce; then
        if (set -C; : > "$t.tmp"); then
            if {
                sed -e 's|wl12xx\.ko$|wl12xx.ko ap_ch_is_dominant=1|' \
                    -e '/^touch \/var\/run\/start_wifi_ready$/d' "$sw" &&
                cat <<'EOF'
insmod /lib/modules/3.0.35/kernel/net/ipv4/netfilter/iptable_mangle.ko 2>/dev/null || :
insmod /lib/modules/3.0.35/kernel/net/netfilter/xt_DSCP.ko 2>/dev/null || :
/usr/sbin/iptables -t mangle -A POSTROUTING -o wlan0 -j DSCP --set-dscp-class EF 2>/dev/null || :
touch /var/run/start_wifi_ready
EOF
            } > "$t.tmp" &&
                sha_is "$t.tmp" b5d538446b6baa8bd7330ebfe3f7dd98a4bc15e5f75e3350baffffef6f6d4df9 &&
                sh -n "$t.tmp" 2>/dev/null && chmod 755 "$t.tmp" && mv "$t.tmp" "$t"; then
                /bin/busybox mount -n -o bind "$t" "$sw" 2>/dev/null || rm -f "$t"
            else rm -f "$t.tmp"; fi
        fi
    fi
}
prepare_aa_wireless() {
    local bds=/jci/bds/BdsConfiguration.xml fw=/jci/scripts/jci-fw.sh wf=/lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin od=/tmp/open-connect-orig oa t src pkg
    t=$R/BdsConfiguration.xml
    if test -f "$bds" && test ! -L "$bds" && test "$(readlink -f "$bds")" = "$bds" &&
        absent "$t" && absent "$t.tmp" &&
        sha_is "$bds" 33a2450c5c932f2ae3523f21e148effcce7db8341f163f7cb72ac277d96e301d; then
        if (set -C; : > "$t.tmp"); then
            if awk '{ sub(/enableRoleSwitch="false"/, "enableRoleSwitch=\"true\"") } /^[ \t]*<\/serviceConfiguration>$/ { print "       <serialPort id=\"15\" name=\"Android Auto Wireless\" noOfInstances=\"1\" critical=\"false\" enabled=\"true\" uuidServer=\"4DE17A0052CB11E6BDF40800200C9A66\" uuidClient=\"4DE17A0052CB11E6BDF40800200C9A66\" writeDelay=\"3\"/>" } { print }' \
                "$bds" > "$t.tmp" &&
                sha_is "$t.tmp" 17c19ab8b818a1c504550ee14892c9f38092e0afb6b380bb7ddff035bb1cca04 &&
                chmod 644 "$t.tmp" && mv "$t.tmp" "$t"; then
                /bin/busybox mount -n -o bind "$t" "$bds" 2>/dev/null || rm -f "$t"
            else rm -f "$t.tmp"; fi
        fi
    fi
    t=$R/jci-fw.sh
    if test -f "$fw" && test ! -L "$fw" && test "$(readlink -f "$fw")" = "$fw" &&
        absent "$t" && absent "$t.tmp" &&
        sha_is "$fw" c1f41c3662d88f8bc2619b1799f6a5c50e0d2ba95d6ce2411067da0898ffdaa0; then
        if (set -C; : > "$t.tmp"); then
            if awk '{ print } /echo "No chain for WCP packets"/ { print "        $IPTABLES -N wcp_packets" } /--dport 53 -m state --state NEW -j ACCEPT$/ && /-p tcp/ { print "    $IPTABLES -A INPUT -p tcp -i wlan0 -s 192.168.100.0/24 --dport 5277 -m state --state NEW -j ACCEPT" }' \
                "$fw" > "$t.tmp" &&
                sha_is "$t.tmp" b2c097a37a9fcab775bba6cac33bba8081c3f64bf43e3a0e27f7da0d2ed1e448 &&
                sh -n "$t.tmp" 2>/dev/null && chmod 755 "$t.tmp" && mv "$t.tmp" "$t"; then
                /bin/busybox mount -n -o bind "$t" "$fw" 2>/dev/null || rm -f "$t"
            else rm -f "$t.tmp"; fi
        fi
    fi
    # Bind-mount the install-composed WL1285Q Soft Gemini Table 6 firmware directly
    # from /tmp/mnt/data_persist/open-connect/composed/<pkg>/ (0 KiB tmpfs, verified by
    # boot-select) when Wireless AA is enabled; Wireless CarPlay-only stays untouched.
    # Preserve a 0-byte bind-mount alias of the stock rootfs inode in a private 0700
    # directory outside /tmp/open-connect (/tmp/open-connect-orig/wl128x-fw-4-sr.bin)
    # so oc_mounts_mode() keeps rejecting all mounts under /tmp/open-connect while
    # future upgrades can still verify/recompose from the unmodified rootfs image.
    t=$R/wl128x-fw-4-sr.bin
    oa=$od/wl128x-fw-4-sr.bin
    if test -f "$wf" && test ! -L "$wf" && test "$(readlink -f "$wf")" = "$wf" &&
        test -L "$t" && src=$(readlink -f "$t") && test -n "$src" &&
        test -f "$src" && test ! -L "$src"; then
        case "$src" in
            /tmp/mnt/data_persist/open-connect/composed/*/wl128x-fw-4-sr.bin)
                pkg=${src#/tmp/mnt/data_persist/open-connect/composed/}
                pkg=${pkg%/wl128x-fw-4-sr.bin}
                if hex "$pkg" 64 && test "$(stat -c '%a:%u:%g' "$src")" = 600:0:0; then
                    if absent "$od"; then mkdir -m 700 "$od" 2>/dev/null || :; fi
                    if test -d "$od" && test ! -L "$od" && test "$(readlink -f "$od")" = "$od" &&
                        test "$(stat -c '%a:%u:%g' "$od")" = 700:0:0 && absent "$oa" &&
                        (set -C; : > "$oa"); then
                        if /bin/busybox mount -n -o bind "$wf" "$oa" 2>/dev/null; then
                            if ! /bin/busybox mount -n -o bind "$src" "$wf" 2>/dev/null; then
                                if /bin/busybox umount -n "$oa" 2>/dev/null; then
                                    rm -f "$oa" 2>/dev/null || :
                                    rmdir "$od" 2>/dev/null || :
                                fi
                            fi
                        else
                            rm -f "$oa" 2>/dev/null || :
                            rmdir "$od" 2>/dev/null || :
                        fi
                    fi
                fi;;
        esac
    fi
}
prepare_carplay() {
    sha_is /etc/devmgr_config_master.xml 9f1811e2d9a905ba9060a9c20b8d91c18aaa5c079512e3261b51cf0114fc857b || return 1
    sha_is /jci/vbs/modules/libjcimod_eem.so 0160354861d0dddf09f05dc69df95f14be074de706a4d7656166666d587439d9 || return 1
    sha_is /jci/devicemanager/libdevicemanager.so 88d6291d74fe993536ec724064b8ccfbc133b2341282b93cfc7fb2927fbbc563 || return 1
    test -f "$T" && test ! -L "$T" && test "$(readlink -f "$T")" = "$T" || return 1
    absent "$R/wireless-original.xml" && absent "$R/wireless-new.xml" || return 1
    before=$(sha "$T") && hex "$before" 64 || return 1
    id=$(stat -c '%d:%i:%a:%u:%g' "$T") || return 1
    m=$(stat -c '%a' "$T") || return 1
    o=$(stat -c '%u:%g' "$T") || return 1
    (set -C; cat "$T" > "$R/wireless-original.xml") || return 1
    sha_is "$R/wireless-original.xml" "$before" || return 1
    awk -f "$R/wireless-device.awk" "$R/wireless-original.xml" > "$R/wireless-new.xml" || return 1
    chmod "$m" "$R/wireless-new.xml" || return 1
    chown "$o" "$R/wireless-new.xml" || return 1
    test -f "$T" && test ! -L "$T" && test "$(readlink -f "$T")" = "$T" || return 1
    test "$(stat -c '%d:%i:%a:%u:%g' "$T")" = "$id" && sha_is "$T" "$before" || return 1
    mv "$R/wireless-new.xml" "$T" || return 1
}
prepare() (
    if (test -f "$R/wireless.on" && test ! -L "$R/wireless.on") || absent "$R/aa-wireless.on"; then
        prepare_carplay || exit 1
    fi
    if test -f "$R/aa-wireless.on" && test ! -L "$R/aa-wireless.on"; then
        prepare_aa_wireless
    fi
    tune_wireless
)
if test "${1:-}" = --prepare; then prepare; exit; fi
worker=; worker_done=0; group_ready=0
stop_worker() {
    test "$worker_done" = 0 || return 0
    set +u; worker=${worker:-$!}; set -u
    test -n "$worker" || return 0
    if read -r process_stat 2>/dev/null < "/proc/$worker/stat"; then
        set -- ${process_stat##*) }
        if test "$#" -ge 4 && test "$2" = "$$"; then
            if test "$group_ready" = 1 && test "$3" = "$worker" && test "$4" = "$worker"; then
                kill -9 "-$worker" 2>/dev/null || :
            else
                kill -9 "$worker" 2>/dev/null || :
            fi
        fi
    fi
    wait "$worker" 2>/dev/null || :
    worker_done=1
}
applied_policy() {
    local sz w o n cr l
    test -f "$T" && test ! -L "$T" && test "$(readlink -f "$T")" = "$T" || return 1
    sz=$(stat -c %s "$T") || return 1
    case "$sz" in ''|*[!0-9]*) return 1;; esac
    test "$sz" -le 65536 || return 1
    w=0; o=0; n=0; cr=$(printf '\r')
    while IFS= read -r l || test -n "$l"; do
        n=$((n+1)); test "$n" -le 512 || return 1
        l=${l%"$cr"}
        case "$l" in
            *bWifiSupport*) test "$l" = '<config><name>bWifiSupport</name><value>TRUE</value></config>' || return 1; w=$((w+1));;
            *bOOBSupport*) test "$l" = '<config><name>bOOBSupport</name><value>TRUE</value></config>' || return 1; o=$((o+1));;
        esac
    done < "$T"
    test "$w:$o" = 1:1
}
finish() {
    trap - EXIT
    trap ':' HUP INT TERM
    stop_worker
    applied=0
    if (test -f "$R/wireless.on" && test ! -L "$R/wireless.on") || absent "$R/aa-wireless.on"; then
        if applied_policy; then applied=1; fi
    fi
    absent "$R/wireless-applied.next" || exit 1
    (set -C; printf '%s\n' "$applied" > "$R/wireless-applied.next") || exit 1
    mv "$R/wireless-applied.next" "$R/wireless-applied" || exit 1
    (set -C; : > "$R/wireless-ready") || exit 1
    exit 0
}
trap finish EXIT
trap 'exit 1' HUP INT TERM
absent "$R/wireless-ack" && absent "$R/wireless-go" || exit 1
mkfifo "$R/wireless-ack" "$R/wireless-go"
exec 3<>"$R/wireless-ack" 4<>"$R/wireless-go"
/bin/sh -c 'exec /bin/busybox setsid /bin/sh "$1" --prepare "$$"' wireless-worker "$0" &
worker=$!
a=0; acknowledged=
while test "$a" -lt 10; do
    if IFS= read -r -t 1 acknowledged <&3; then break; fi
    a=$((a+1))
done
test "$acknowledged" = "$worker"
read -r process_stat 2>/dev/null < "/proc/$worker/stat"
set -- ${process_stat##*) }
test "$#" -ge 4
test "$2:$3:$4" = "$$:$worker:$worker"
group_ready=1
printf 'go\n' >&4
wait "$worker" || :
worker_done=1
