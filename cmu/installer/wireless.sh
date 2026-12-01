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
bind_composed() {
    # Bind-mount an install-composed file directly from
    # /tmp/mnt/data_persist/open-connect/composed/<pkg>/<name> (0 KiB tmpfs,
    # verified by boot-select) while preserving a 0-byte bind-mount alias of
    # the unmodified rootfs inode in /tmp/open-connect-orig/<name> (0700 dir
    # outside /tmp/open-connect so oc_mounts_mode keeps rejecting all mounts
    # under /tmp/open-connect while future upgrades still verify stock inputs).
    local name=$1 dst=$2 mode=$3 od=/tmp/open-connect-orig oa t src pkg
    t=$R/$name
    oa=$od/$name
    test -f "$dst" && test ! -L "$dst" && test "$(readlink -f "$dst")" = "$dst" || return 0
    test -L "$t" && src=$(readlink -f "$t") && test -n "$src" || return 0
    test -f "$src" && test ! -L "$src" || return 0
    case "$src" in
        /tmp/mnt/data_persist/open-connect/composed/*/"$name")
            pkg=${src#/tmp/mnt/data_persist/open-connect/composed/}
            pkg=${pkg%/"$name"}
            hex "$pkg" 64 && test "$(stat -c '%a:%u:%g' "$src")" = "$mode:0:0" || return 0
            if absent "$od"; then mkdir -m 700 "$od" 2>/dev/null || :; fi
            test -d "$od" && test ! -L "$od" && test "$(readlink -f "$od")" = "$od" &&
                test "$(stat -c '%a:%u:%g' "$od")" = 700:0:0 && absent "$oa" || return 0
            (set -C; : > "$oa") || return 0
            if /bin/busybox mount -n -o bind "$dst" "$oa" 2>/dev/null; then
                if ! /bin/busybox mount -n -o bind "$src" "$dst" 2>/dev/null; then
                    if /bin/busybox umount -n "$oa" 2>/dev/null; then
                        rm -f "$oa" 2>/dev/null || :
                        rmdir "$od" 2>/dev/null || :
                    fi
                fi
            else
                rm -f "$oa" 2>/dev/null || :
                rmdir "$od" 2>/dev/null || :
            fi;;
    esac
}
tune_wireless() {
    { printf '1\n' > /proc/sys/net/ipv4/tcp_low_latency; } 2>/dev/null || :
    { printf '4096 262144 1048576\n' > /proc/sys/net/ipv4/tcp_rmem; } 2>/dev/null || :
    bind_composed ap_profiles.xml /jci/nms/ap_profiles.xml 600
    bind_composed start_wifi.sh /jci/scripts/start_wifi.sh 700
}
prepare_aa_wireless() {
    bind_composed BdsConfiguration.xml /jci/bds/BdsConfiguration.xml 600
    bind_composed jci-fw.sh /jci/scripts/jci-fw.sh 700
    bind_composed wl128x-fw-4-sr.bin /lib/firmware/ti-connectivity/wl128x-fw-4-sr.bin 600
}
is_wireless() { test -f "$R/wireless.on" && test ! -L "$R/wireless.on"; }
is_aa_wireless() { test -f "$R/aa-wireless.on" && test ! -L "$R/aa-wireless.on"; }
is_hud_nav() { test -f "$R/hud-nav.on" && test ! -L "$R/hud-nav.on"; }
prepare_devmgr() {
    local wl=0 hn=0 ver patch flavor dm_sha before id m o
    if is_wireless; then wl=1; fi
    if is_hud_nav; then hn=1; fi
    test -f /jci/version.ini && test ! -L /jci/version.ini || return 1
    ver=$(grep '^JCI_SW_VER=' /jci/version.ini 2>/dev/null) || return 1
    patch=$(grep '^JCI_SW_VER_PATCH=' /jci/version.ini 2>/dev/null) || return 1
    flavor=$(grep '^JCI_SW_FLAVOR=' /jci/version.ini 2>/dev/null) || return 1
    test "$patch" = 'JCI_SW_VER_PATCH="A"' || return 1
    case "$flavor|$ver" in
        'JCI_SW_FLAVOR="cmu150_NA"|JCI_SW_VER="MAZ_CMU-150_74.00.324"')
            dm_sha=9f1811e2d9a905ba9060a9c20b8d91c18aaa5c079512e3261b51cf0114fc857b;;
        'JCI_SW_FLAVOR="cmu150_EU"|JCI_SW_VER="MAZ_CMU-150_74.00.324"'|\
        'JCI_SW_FLAVOR="cmu150_ADR"|JCI_SW_VER="MAZ_CMU-150_74.00.333"')
            dm_sha=54edd9874f89fd7fa497f9a07f1bdb4af4e0ce1f0805f030f827568ff10c99d2;;
        *) return 1;;
    esac
    sha_is /etc/devmgr_config_master.xml "$dm_sha" || return 1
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
    awk -v wireless="$wl" -v hud_nav="$hn" -f "$R/wireless-device.awk" "$R/wireless-original.xml" > "$R/wireless-new.xml" || return 1
    chmod "$m" "$R/wireless-new.xml" || return 1
    chown "$o" "$R/wireless-new.xml" || return 1
    test -f "$T" && test ! -L "$T" && test "$(readlink -f "$T")" = "$T" || return 1
    test "$(stat -c '%d:%i:%a:%u:%g' "$T")" = "$id" && sha_is "$T" "$before" || return 1
    mv "$R/wireless-new.xml" "$T" || return 1
}
prepare() (
    # Fail-open on wireless=0 so an unexpected devmgr XML mismatch never blocks
    # non-wireless startup (hud-nav and #339 charging threshold are best-effort
    # when Wireless CarPlay is disabled); fail-closed when Wireless CarPlay is on.
    prepare_devmgr || { if is_wireless; then exit 1; fi; }
    if is_aa_wireless; then
        prepare_aa_wireless
    fi
    if is_wireless || is_aa_wireless; then
        tune_wireless
    fi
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
    local sz w o c nv nid n cr l expect_navi
    test -f "$T" && test ! -L "$T" && test "$(readlink -f "$T")" = "$T" || return 1
    sz=$(stat -c %s "$T") || return 1
    case "$sz" in ''|*[!0-9]*) return 1;; esac
    test "$sz" -le 65536 || return 1
    expect_navi=FALSE
    if is_hud_nav; then expect_navi=TRUE; fi
    w=0; o=0; c=0; nv=0; nid=0; n=0; cr=$(printf '\r')
    while IFS= read -r l || test -n "$l"; do
        n=$((n+1)); test "$n" -le 512 || return 1
        l=${l%"$cr"}
        case "$l" in
            *bWifiSupport*) test "$l" = '<config><name>bWifiSupport</name><value>TRUE</value></config>' || return 1; w=$((w+1));;
            *bOOBSupport*) test "$l" = '<config><name>bOOBSupport</name><value>TRUE</value></config>' || return 1; o=$((o+1));;
            *'>NaviSupported<'*) test "$l" = "<config><name>NaviSupported</name><value>$expect_navi</value></config>" || return 1; nv=$((nv+1));;
            *'>NaviCompId<'*)
                if test "$expect_navi" = TRUE; then
                    test "$l" = '<config><name>NaviCompId</name><value>21845</value></config>' || return 1
                else
                    case "$l" in
                        '<config><name>NaviCompId</name><value>'*'</value></config>') ;;
                        *) return 1;;
                    esac
                fi
                nid=$((nid+1));;
            *uiIAPRestartChargingThreshold*) test "$l" = '<config><name>uiIAPRestartChargingThreshold</name><value>101</value></config>' || return 1; c=$((c+1));;
        esac
    done < "$T"
    test "$w:$o:$nv:$nid:$c" = 1:1:1:1:1
}
finish() {
    trap - EXIT
    trap ':' HUP INT TERM
    stop_worker
    applied=0
    if is_wireless; then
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
