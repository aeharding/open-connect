#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later

ro=$(id -u) && ro=$ro:$(id -g) || exit 1
case "$ro" in
    :*|*:|*:*:*|*[!0-9:]*) exit 1 ;;
esac

fail() {
    printf '%s\n' "$1" >&2
    exit 1
}

sha() {
    "$P/flush" h "$1"
}

hex() {
    [ "${#1}" -eq "$2" ] && case "$1" in
        *[!a-f0-9]*) false ;;
        *) true ;;
    esac
}

sha_is() {
    local digest
    digest=$(sha "$1") && hex "$digest" 64 && [ "$digest" = "$2" ]
}

uuid() {
    tr -d '-' < /proc/sys/kernel/random/uuid
}

absent() {
    [ ! -e "$1" ] && [ ! -L "$1" ]
}

rf() {
    [ -f "$1" ] && [ ! -L "$1" ]
}

file() {
    rf "$1" && [ "$(readlink -f "$1")" = "$1" ]
}

directory() {
    [ -d "$1" ] && [ ! -L "$1" ] && [ "$(readlink -f "$1")" = "$1" ]
}

one_line() {
    file "$1" && IFS= read -r line < "$1" && [ "$(wc -c < "$1")" -eq "$((${#line} + 1))" ]
}

private_dir() {
    directory "$1" && [ "$(stat -c '%a:%u:%g' "$1")" = "700:$ro" ]
}

boot_id() {
    local value=$1 dash
    case "$1" in
        ????????-????-????-????-????????????) ;;
        *) return 1 ;;
    esac
    for dash in 1 2 3 4; do
        value=${value%%-*}${value#*-}
    done
    hex "$value" 32
}

current_boot_id() {
    local marker=${R:-/tmp/open-connect}/boot-id value
    [ -L "$marker" ] && [ "$(stat -c '%s:%u:%g' "$marker")" = "36:$ro" ] || return 1
    value=$(readlink "$marker") && boot_id "$value" || return 1
    printf '%s\n' "$value"
}

record_read() {
    local line fmt extra last_good
    one_line "$D/record" || return 1
    IFS='|' read -r fmt R_PHASE R_REV R_BACKEND R_BASE R_CURRENT R_BEFORE R_AFTER \
        last_good R_BUDGET R_OFF R_BOOT R_NOTICE extra < "$D/record" || return 1
    [ "$line" = "OC1|$R_PHASE|$R_REV|$R_BACKEND|$R_BASE|$R_CURRENT|$R_BEFORE|$R_AFTER|$last_good|$R_BUDGET|$R_OFF|$R_BOOT|$R_NOTICE" ] || return 1
    [ "$fmt" = OC1 ] && hex "$R_REV" 32 && hex "$R_BACKEND" 64 && hex "$R_BASE" 64 && hex "$R_CURRENT" 64 || return 1
    for extra in "$R_BEFORE" "$R_AFTER" "$last_good"; do
        [ "$extra" = - ] || hex "$extra" 64 || return 1
    done
    case "$R_PHASE" in
        active|removed|purge)
            [ "$R_BEFORE:$R_AFTER" = -:- ] || return 1
            ;;
        install|set|uninstall|apply)
            hex "$R_BEFORE" 64 && hex "$R_AFTER" 64 || return 1
            ;;
        *) return 1 ;;
    esac
    case "$R_BUDGET" in
        0|1|2|3) ;;
        *) return 1 ;;
    esac
    [ "$R_OFF" = - ] || boot_id "$R_OFF" || return 1
    [ "$R_BOOT" = - ] || boot_id "$R_BOOT" || return 1
    case "$R_NOTICE" in
        -|installed|removed|undone|restart) ;;
        *) return 1 ;;
    esac
}

service_usb_observe() {
    local idx=${R:-/tmp/open-connect}/feature/index.html boot saved ids= dev name num trailer
    boot=$(current_boot_id) && file "$idx" || return 1
    if saved=$(awk -v boot="$boot" '
        index($0, "<!-- OCUSB1") {
            n++
            s = $0
            if (sub(/^<!-- OCUSB1[|]/, "", s) != 1 || sub(/ -->$/, "", s) != 1 ||
                split(s, a, "[|]") != 2 || a[1] != boot || length(a[2]) > 96 ||
                (a[2] != "-" && a[2] !~ /^([0-9]+-[0-9]+([.][0-9]+)*:[0-9]+;)+$/)) {
                bad = 1
            }
            value = a[2]
            next
        }
        n && NF { bad = 1 }
        END {
            if (n != 1 || bad) exit 1
            print value
        }' "$idx"); then
        printf '%s\n' "$saved"
        return 0
    fi
    grep -Fq '<!-- OCUSB1' "$idx" && return 1
    [ "${1:-installed}" = installed ] && [ -d /sys/bus/usb/devices ] || return 1
    for dev in /sys/bus/usb/devices/[0-9]*-*; do
        name=${dev##*/}
        case "$name" in
            *[!0-9.-]*) continue ;;
        esac
        [ -r "$dev/devnum" ] || return 1
        read -r num < "$dev/devnum" || return 1
        case "$num" in
            ''|*[!0-9]*) return 1 ;;
        esac
        ids=$ids$name:$num';'
    done
    ids=${ids:--}
    [ "${#ids}" -le 96 ] || return 1
    trailer="<!-- OCUSB1|$boot|$ids -->"
    set -- $(stat -c '%s %b' "$idx")
    [ "$#" -eq 2 ] && [ "$(($2 * 512 - $1))" -ge "$((${#trailer} + 2))" ] || return 1
    printf '\n%s\n' "$trailer" >> "$idx" || return 1
    printf '%s\n' "$ids"
}

service_usb_source() {
    local path blk name num
    blk=$(awk -v path="${1%/open-connect}" '
        $2 == path { n++; b = $1 }
        END {
            if (n != 1 || b !~ /^\/dev\/sd[a-d]1$/) exit 1
            print b
        }' /proc/mounts) || return 1
    blk=${blk##*/}
    path=$(readlink -f "/sys/class/block/$blk") || return 1
    while [ -n "$path" ] && [ "$path" != /sys ]; do
        if [ -r "$path/idVendor" ] && [ -r "$path/devnum" ]; then
            name=${path##*/}
            read -r num < "$path/devnum" || return 1
            case "$num" in
                ''|*[!0-9]*) return 1 ;;
            esac
            printf '%s:%s\n' "$name" "$num"
            return 0
        fi
        path=${path%/*}
    done
    return 1
}

service_lock() {
    local tries=0
    if absent "$R"; then
        mkdir -m 700 "$R"
    fi
    private_dir "$R" || fail invalid_runtime
    if absent "$R/lock"; then
        (set -C; : > "$R/lock") 2>/dev/null || :
    fi
    file "$R/lock" && [ "$(stat -c '%u:%g' "$R/lock")" = "$ro" ] || fail invalid_lock
    exec 9<>"$R/lock"
    until flock -n -x 9; do
        [ "$1" != boot ] || fail busy
        tries=$((tries + 1))
        [ "$tries" -le 5 ] || fail busy
        sleep 1
    done
}

service_config() {
    service_role=${1:-settings}
    service_port=15555
    service_runtime=$R/runtime
    service_listener=$R/listener
    if [ "$service_role" = usb ]; then
        service_port=15557
        service_runtime=$R/usb-runtime
        service_listener=$R/usb-listener
    fi
}

pstat() {
    awk -v f="$2" '{
        if (!sub(/^.*\) /, "")) exit 1
        split($0, a, " ")
        if (f == "s") print a[1]
        else if (f == "t") print a[20]
        else if (f == "st") print a[1] ":" a[20]
        else print a[2] ":" a[20]
    }' "/proc/$1/stat" 2>/dev/null
}

proc_gone() {
    local state
    state=$(pstat "$1" s) || return 0
    [ -z "$state" ] || [ "$state" = Z ]
}

stop_listener() {
    local pid start old extra tries=0 state
    if ! absent "$service_listener"; then
        file "$service_listener" || fail invalid_listener
        read -r pid start old extra < "$service_listener" || fail invalid_listener
        case "$pid:$start" in
            *[!0-9:]*|:*) fail invalid_listener ;;
        esac
        case "$old" in
            "$R"/sessions/session-*) ;;
            *) fail invalid_listener ;;
        esac
        [ -z "$extra" ] || fail invalid_listener
        if [ -d "/proc/$pid" ]; then
            state=$(pstat "$pid" st) || return 0
            case "$state" in
                ""|:|Z:"$start") return 0 ;;
                *:"$start") ;;
                *) fail listener_replaced ;;
            esac
            if [ "$(readlink "/proc/$pid/exe" 2>/dev/null)" = /bin/busybox ] &&
                tr '\0' '\n' 2>/dev/null < "/proc/$pid/cmdline" | grep -Fq "$old/api"; then
                :
            elif proc_gone "$pid"; then
                return 0
            else
                fail listener_replaced
            fi
            kill -TERM "$pid" 2>/dev/null || proc_gone "$pid" || fail listener_stop_failed
            while ! proc_gone "$pid" && [ "$(pstat "$pid" t)" = "$start" ]; do
                tries=$((tries + 1))
                [ "$tries" -lt 4 ] || fail listener_stop_failed
                sleep 1
            done
        fi
    fi
}

service_child_matches() {
    [ "$(pstat "$1" t)" = "$2" ] &&
        [ "$(readlink "/proc/$1/exe")" = /bin/busybox ] &&
        tr '\0' '\n' < "/proc/$1/cmdline" | awk -v api="$3/api" '$0 == api { n++ } END { exit n != 1 }'
}

service_owns_listener() {
    local ino fd addr
    case "${4:-15555}" in
        15555) addr=0100007F:3CC3 ;;
        35555) addr=0100007F:8AE3 ;;
        15557) addr=0100007F:3CC5 ;;
        *) return 1 ;;
    esac
    service_child_matches "$1" "$2" "$3" || return 1
    ino=$(awk -v address="$addr" '
        $2 == address && $4 == "0A" { n++; i = $10 }
        END {
            if (n != 1) exit 1
            print i
        }' /proc/net/tcp) || return 1
    for fd in /proc/"$1"/fd/*; do
        if [ "$(readlink "$fd")" = "socket:[$ino]" ]; then
            service_child_matches "$1" "$2" "$3"
            return
        fi
    done
    return 1
}

service_tick() {
    local uptime _
    read -r uptime _ < /proc/uptime
    service_now=$((${uptime%.*} * 100 + 1${uptime#*.} - 100))
}

service_usb_retained() (
    local fmt deadline rev lease current=-
    [ -L "$1/admitted" ] && lease=$(readlink "$1/admitted") || return 1
    [ "$(stat -c %s "$1/admitted")" -eq "${#lease}" ] || return 1
    IFS='|' read -r fmt deadline rev <<LEASE
$lease
LEASE
    [ "$fmt" = OCUSB1 ] && [ "$lease" = "$fmt|$deadline|$rev" ] || return 1
    case "$deadline" in
        ''|*[!0-9]*) return 1 ;;
    esac
    [ "${#deadline}" -le 12 ] || return 1
    service_tick
    [ "$deadline" -gt "$service_now" ] && [ "$deadline" -le "$((service_now + 12000))" ] || return 1
    if ! absent "$D/record"; then
        record_read || return 1
        case "$R_PHASE" in
            active|removed) current=$R_CURRENT ;;
            *) return 1 ;;
        esac
    elif ! absent "$D"; then
        return 1
    fi
    [ "$rev" = "$current" ]
)

service_discard_child() {
    if [ -n "$2" ] && [ "$(pstat "$1" pt)" = "$$:$2" ]; then
        kill -TERM "$1" || :
        /bin/busybox usleep 10000
        if [ "$(pstat "$1" pt)" = "$$:$2" ]; then
            kill -KILL "$1" || :
        fi
        wait "$1" 2>/dev/null || :
    fi
    if [ "$(readlink "$service_runtime" 2>/dev/null || :)" = "$3" ]; then
        rm "$service_runtime"
    fi
    local ptr
    for ptr in "$service_listener" "$service_listener.next"; do
        if rf "$ptr" && [ "$(cat "$ptr")" = "$1 $2 $3" ]; then
            rm "$ptr"
        fi
    done
    if [ "${service_role:-}" = usb ] && [ -d "$3" ]; then
        : > "$3/closed"
        (exec 8>&- 9>&-; sh "$3/usb-service.sh" retire) </dev/null >/dev/null 2>&1 &
    elif [ -n "$3" ] && [ "${p_pub:-false}" != true ]; then
        service_discard_private "$3"
    fi
}

service_discard_private() {
    case "$1" in
        "$R"/sessions/session-*) ;;
        *) return 1 ;;
    esac
    private_dir "$1" || return 1
    rm -f "$1"/* "$1"/.[!.]* "$1"/..?*
    rmdir "$1"
}

service_files() {
    runtime=$(_service_files "$@")
}

_service_files() (
    set -eu
    local pkg_id=$1 kind=${2:-full} work digest name extra tok
    local expected= actual count=0 linked shared seen='|' copied= reuse_usb=false links bin
    if absent "$R/sessions"; then
        mkdir -m 700 "$R/sessions"
    fi
    private_dir "$R/sessions" || fail invalid_sessions
    work=$(mktemp -d "$R/sessions/session-XXXXXX")
    sw=$work
    trap 'service_discard_private "$sw"' EXIT
    trap 'exit 1' HUP INT TERM
    directory "$P" || fail invalid_source
    if [ "$kind" = usb ]; then
        file "$P/files.sha256" || fail invalid_source
    fi
    set --
    while read -r digest name extra; do
        hex "$digest" 64 && [ -n "$name" ] && [ -z "$extra" ] || fail invalid_manifest
        case "$name" in
            .|..|*[!a-zA-Z0-9.-]*) fail invalid_manifest ;;
        esac
        case "$seen" in
            *"|$name|"*) fail invalid_manifest ;;
        esac
        seen="$seen$name|"
        rf "$P/$name" || fail invalid_source
        if [ "$kind" = boot ]; then
            case "$name" in
                service.sh|console.sh|VERSION|api|flush|runtime.js|dialog.js|settings.js) ;;
                *) continue ;;
            esac
        fi
        count=$((count + 1))
        expected="$expected$digest *$work/$name
"
        linked=false
        case "$kind:$name" in
            boot:runtime.js|boot:dialog.js|boot:settings.js|boot:service.sh|boot:flush)
                for shared in "$R/feature/$name" "$R/ignition/$name"; do
                    if rf "$shared"; then
                        if [ "$name" = flush ] && [ "$(stat -c %a "$shared")" != 700 ]; then
                            continue
                        fi
                        ln "$shared" "$work/$name" || fail runtime_link_failed
                        linked=true
                        break
                    fi
                done
                ;;
        esac
        if [ "$linked" = false ]; then
            set -- "$@" "$P/$name"
            copied="$copied$name
"
        fi
    done < "$P/files.sha256"
    [ -z "${digest:-}${name:-}${extra:-}" ] || fail invalid_manifest
    if [ "$kind" = boot ]; then
        [ "$count" -eq 8 ] || fail incomplete_runtime
    fi
    case "$kind:${P%/*}:${P##*/}" in
        usb:/tmp:oc-usb-??????)
            if private_dir "$P" &&
                links=$(stat -c %h "$@" "$P/files.sha256") &&
                printf '%s\n' "$links" | awk '$0 != "1" { bad = 1 } END { exit bad }'; then
                reuse_usb=true
            fi
            ;;
    esac
    if [ "$reuse_usb" = true ]; then
        ln "$@" "$P/files.sha256" "$work/" || fail runtime_link_failed
        copied=
    else
        cp "$@" "$P/files.sha256" "$work/"
    fi
    set -- "$work/files.sha256"
    while IFS= read -r name; do
        if [ -n "$name" ]; then
            set -- "$@" "$work/$name"
        fi
    done <<COPIED
$copied
COPIED
    chmod 600 "$@"
    chmod 700 "$work/api" "$work/flush"
    for bin in ignition install; do
        if rf "$work/$bin"; then
            chmod 700 "$work/$bin"
        fi
    done
    sha_is "$work/files.sha256" "$pkg_id" || fail damaged_runtime
    set --
    while read -r digest name extra; do
        if rf "$work/$name"; then
            set -- "$@" "$work/$name"
        fi
    done < "$work/files.sha256"
    actual=$(openssl dgst -sha256 -r "$@") || fail damaged_runtime
    [ "$actual" = "${expected%?}" ] || fail damaged_runtime
    if [ "$kind" = usb ]; then
        uuid > "$work/token"
    else
        if absent "$R/token"; then
            uuid > "$R/token.next"
            mv "$R/token.next" "$R/token"
        fi
        file "$R/token" && [ "$(wc -c < "$R/token")" -eq 33 ] || fail token_failed
        ln "$R/token" "$work/token" || fail token_failed
    fi
    tok=$(cat "$work/token")
    hex "$tok" 32 || fail token_failed
    printf '%s\n' "$work"
    trap - EXIT HUP INT TERM
)

service_listen() {
    local work=$1 pid start deadline
    service_config "${2:-settings}"
    stop_listener
    if ! absent "$service_runtime"; then
        [ -L "$service_runtime" ] || fail invalid_runtime_pointer
    fi
    p_pid=
    p_st=
    p_wk=$work
    p_can=false
    p_pub=false
    trap 'service_discard_child "$p_pid" "$p_st" "$p_wk"' EXIT
    trap 'p_can=true' HUP INT TERM
    (
        exec 8>&- 9>&-
        exec /bin/busybox tcpsvd -E -c 4 127.0.0.1 "$service_port" \
            /bin/busybox timeout -t 180 "$work/api" "$work/token"
    ) </dev/null >"$work/service.log" 2>&1 &
    pid=$!
    start=$(pstat "$pid" t) || start=
    p_pid=$pid
    p_st=$start
    if [ "$p_can" = true ]; then
        fail listener_start_cancelled
    fi
    service_tick
    deadline=$((service_now + 100))
    until [ -n "$start" ] && service_owns_listener "$pid" "$start" "$work" "$service_port"; do
        if [ "$p_can" = true ]; then
            fail listener_start_cancelled
        fi
        service_tick
        if [ "$service_now" -ge "$deadline" ] || [ ! -d "/proc/$pid" ]; then
            fail listener_start_failed
        fi
        /bin/busybox usleep 10000
    done
    if [ "$p_can" = true ]; then
        fail listener_start_cancelled
    fi
    printf '%s %s %s\n' "$pid" "$start" "$work" > "$service_listener.next"
    ln -sfn "$work" "$service_runtime"
    p_pub=true
    mv -f "$service_listener.next" "$service_listener"
    runtime=$work
    trap 'exit 1' HUP INT TERM
    if [ "$p_can" = true ]; then
        fail listener_start_cancelled
    fi
    trap - EXIT HUP INT TERM
    unset p_pid p_st p_wk p_can p_pub
}

service_stage() {
    service_config settings
    if [ "$1" = boot ]; then
        absent "$service_runtime" || fail busy
    fi
    service_files "$2" "$1"
    service_listen "$runtime" "$1"
}

eth1_ip() {
    ip -4 addr show dev eth1 2>/dev/null
}

eth1_dhcp() {
    eth1_ip | awk '$1 == "inet" && $2 !~ /^(192\.168\.42\.1\/|127\.|169\.254\.)/ { ok = 1 } END { exit !ok }'
}

eth1_fb() {
    [ -d /sys/class/net/eth1 ] || return 0
    eth1_ip | grep -Fq 'inet 192.168.42.1/' || ip addr add dev eth1 192.168.42.1/24 2>/dev/null || :
}

eth1_busy() {
    local proc_cmd
    for proc_cmd in /proc/[0-9]*/cmdline; do
        [ -r "$proc_cmd" ] || continue
        case "$(tr '\0' ' ' 2>/dev/null < "$proc_cmd")" in
            *udhcpc*eth1*) return 0 ;;
        esac
    done
    return 1
}

eth1_wait_free() {
    local waited=0
    while eth1_busy; do
        waited=$((waited + 1))
        [ "$waited" -le 45 ] || return 1
        sleep 1
    done
}

service_eth1_dhcp() {
    set +e
    local attempt=0 hook=
    while [ ! -d /sys/class/net/eth1 ]; do
        attempt=$((attempt + 1))
        [ "$attempt" -le 20 ] || return 0
        sleep 1
    done
    sleep 2
    eth1_wait_free || return 0
    if eth1_dhcp; then
        eth1_fb
        return 0
    fi
    hook=$(mktemp "$R/.eth1-dhcp-XXXXXX") || return 0
    oc_eh=$hook
    trap 'rm -f "$oc_eh"' EXIT
    trap 'exit 1' HUP INT TERM
    cat > "$hook" <<'EOF'
#!/bin/sh
[ "$interface" = eth1 ] || exit 0
case "$1" in
    deconfig) exit 0 ;;
    bound|renew)
        /usr/share/udhcpc/default.script "$1"
        ip -4 addr show dev eth1 2>/dev/null | grep -Fq 'inet 192.168.42.1/' ||
            ip addr add dev eth1 192.168.42.1/24 2>/dev/null || :
        ;;
esac
EOF
    if ! chmod 700 "$hook"; then
        rm -f "$hook"
        trap - EXIT HUP INT TERM
        return 0
    fi
    for attempt in 1 2 3; do
        [ -d /sys/class/net/eth1 ] || break
        eth1_wait_free || break
        if eth1_dhcp; then
            eth1_fb
            break
        fi
        udhcpc -i eth1 -q -f -t 5 -T 2 -n -s "$hook"
        eth1_fb
        eth1_dhcp && break
        [ "$attempt" -lt 3 ] && sleep 4
    done
    rm -f "$hook"
    trap - EXIT HUP INT TERM
    return 0
}

service_boot() {
    set -eu
    umask 077
    D=/tmp/mnt/data_persist/open-connect
    R=/tmp/open-connect
    rd() {
        [ "$(readlink -f "$1" 2>/dev/null || :)" = "$1" ] &&
            [ "$(stat -c '%a:%u:%g' "$1")" = 700:0:0 ]
    }
    service_config settings
    test "$(id -u)" = 0
    rd "$D" && rd "$R" && rf "$R/lock" || exit 1
    notice=
    if rf "$D/record"; then
        IFS='|' read -r _ _ _ _ _ _ _ _ _ _ _ _ notice _ < "$D/record" || notice=
    fi
    [ "$notice" = installed ] || sleep 4
    exec 9<>"$R/lock"
    tries=0
    until flock -n -x 9; do
        tries=$((tries + 1))
        [ "$tries" -lt 80 ] || exit 0
        /bin/busybox usleep 100000
    done
    absent "$service_runtime" || exit 0
    rf "$D/record" && [ "$(wc -l < "$D/record")" -eq 1 ] || exit 1
    IFS='|' read -r fmt phase _ pkg _ cur before after _ _ _ boot _ extra < "$D/record"
    [ "$fmt:$phase:$before:$after" = OC1:active:-:- ] && [ -z "$extra" ] || exit 1
    [ -L "$R/boot-id" ] && [ "$(stat -c '%s:%u:%g' "$R/boot-id")" = 36:0:0 ] &&
        [ "$boot" = "$(readlink "$R/boot-id")" ] || exit 1
    hex "$pkg" 64 && hex "$cur" 64 || exit 1
    rf "$R/selected" && [ "$(cat "$R/selected")" = "$cur" ] || exit 1
    P=$D/packages/$pkg
    rd "$P" && rf "$P/files.sha256" || exit 1
    hasher=
    if rd "$R/ignition" && rf "$R/ignition/flush" && [ -x "$R/ignition/flush" ]; then
        hasher=$R/ignition/flush
    fi
    if [ -n "$hasher" ]; then
        digest=$("$hasher" h "$P/files.sha256")
    else
        digest=$(openssl dgst -sha256 < "$P/files.sha256")
    fi
    [ "${digest##* }" = "$pkg" ]
    seen='|'
    expected=
    count=0
    mandatory=0
    set --
    while read -r digest name extra; do
        hex "$digest" 64 && [ -n "$name" ] && [ -z "$extra" ] || exit 1
        case "$name" in
            .|..|*[!a-zA-Z0-9.-]*) exit 1 ;;
        esac
        case "$seen" in
            *"|$name|"*) exit 1 ;;
        esac
        seen="$seen$name|"
        case "$name" in
            service.sh|api|flush) mandatory=$((mandatory + 1)) ;;
        esac
        rf "$P/$name" || exit 1
        set -- "$@" "$P/$name"
        expected="$expected$digest *$P/$name
"
        count=$((count + 1))
        [ "$count" -le 64 ]
    done < "$P/files.sha256"
    [ "$mandatory" = 3 ] && [ -x "$P/flush" ] || exit 1
    actual_count=0
    for entry in "$P"/* "$P"/.[!.]* "$P"/..?*; do
        if absent "$entry"; then
            continue
        fi
        rf "$entry"
        actual_count=$((actual_count + 1))
    done
    [ "$actual_count" -eq "$((count + 1))" ]
    if [ -n "$hasher" ]; then
        actual=$("$hasher" H "$@")
    else
        actual=$(openssl dgst -sha256 -r "$@")
    fi
    [ "$actual" = "${expected%?}" ]
    record_read && [ "$R_PHASE:$R_BACKEND:$R_CURRENT:$R_BOOT" = "active:$pkg:$cur:$boot" ] || fail state_changed
    service_stage boot "$pkg"
    if rf "$R/access-selected" &&
        IFS= read -r acc < "$R/access-selected" &&
        hex "$acc" 64 &&
        rf "$D/snapshots/$acc/access" &&
        IFS='|' read -r _ ssh _ < "$D/snapshots/$acc/access" &&
        [ "$ssh" = 1 ]; then
        (exec 9>&-; service_eth1_dhcp) </dev/null >/dev/null 2>&1 &
    fi
}

case "${0##*/}" in
    service.sh)
        [ "${1:-}" = boot ] || exit 1
        service_boot
        ;;
esac
