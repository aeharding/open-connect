        # Open Connect: one native worker, one deadline and a join before SM.
        oc_result=1
        oc_pid=
        oc_frame=
        oc_released=false
        oc_launched=false
        oc_deadline=0
        if read -r oc_tick oc_idle < /proc/uptime; then
            oc_deadline=$((${oc_tick%.*} * 100 + 1${oc_tick#*.} - 100 + 2500))
            oc_result=95
        fi

        oc_remaining() {
            oc_wait=0
            if read -r oc_tick oc_idle < /proc/uptime; then
                oc_wait=$(((oc_deadline - (${oc_tick%.*} * 100 + 1${oc_tick#*.} - 100)) / 100))
            fi
        }

        oc_wait_worker() {
            if wait "$oc_pid"; then oc_result=0; else oc_result=$?; fi
            oc_pid=
        }

        oc_gate_worker() {
            oc_remaining
            test "$oc_wait" -gt 0 || return 1
            oc_launched=true
            /bin/busybox timeout -t "$oc_wait" /usr/bin/open-connect-boot-select select-gated \
                </dev/null 1>&8 8>&- 7>&- &
            oc_pid=$!
            oc_read=false
            if IFS= read -r -n 1 -t 1 oc_frame <&7; then oc_read=true; fi
            if test "$oc_read:$oc_frame" = true:G; then
                oc_released=true
                oc_result=1 # Pending join; never enter shell recovery concurrently.
                return 0
            fi
            # Keep both endpoints valid until a delayed frame has been resolved.
            oc_wait_worker
            if test "$oc_read" != true && test -z "$oc_frame"; then
                oc_remaining
                case "$oc_result" in
                    0|2|95)
                        if test "$oc_wait" -gt 0; then
                            if IFS= read -r -n 1 -t 1 oc_frame <&7; then oc_read=true; fi
                        fi
                        ;;
                esac
            fi
            case "$oc_read:$oc_frame:$oc_result" in
                true:J:95|true:J:0|true:J:2|true:G:0|true:G:2) ;;
                false::64) oc_result=95 ;; # Known old select ABI: usage, no effects.
                *) oc_result=1 ;;
            esac
            return 0
        }

        oc_diag_run() {
            sh -c '
                set -eu
                umask 077
                D=/tmp/mnt/data_persist/open-connect
                R=/tmp/open-connect
                B=$R/diag-bin
                F=$R/ignition/flush
                [ "$(readlink -f "$D")" = "$D" ]
                [ "$(stat -c %a:%u:%g "$D")" = 700:0:0 ]
                [ -d "$R" ] && [ ! -L "$R" ]
                [ "$(readlink -f "$R")" = "$R" ]
                [ "$(stat -c %a:%u:%g "$R")" = 700:0:0 ]
                [ -f "$D/record" ] && [ ! -L "$D/record" ]
                IFS="|" read -r _ _ _ pkg _ < "$D/record"
                [ "${#pkg}" -eq 64 ]
                case "$pkg" in *[!a-f0-9]*) exit 1 ;; esac
                need_stage=1
                if [ -e "$B" ] || [ -L "$B" ]; then
                    [ -d "$B" ] && [ ! -L "$B" ]
                    [ "$(readlink -f "$B")" = "$B" ]
                    [ "$(stat -c %a:%u:%g "$B")" = 700:0:0 ]
                    [ -f "$B/pkg" ] && [ ! -L "$B/pkg" ]
                    [ "$(stat -c %a:%u:%g "$B/pkg")" = 600:0:0 ]
                    [ -f "$B/install" ] && [ ! -L "$B/install" ]
                    [ "$(stat -c %a:%u:%g "$B/install")" = 700:0:0 ]
                    [ -f "$B/session.sh" ] && [ ! -L "$B/session.sh" ]
                    [ "$(stat -c %a:%u:%g "$B/session.sh")" = 700:0:0 ]
                    staged_pkg=
                    staged_extra=
                    stamp_ok=0
                    if {
                        if IFS= read -r staged_pkg; then
                            if IFS= read -r staged_extra; then false; else [ -z "$staged_extra" ]; fi
                        else
                            false
                        fi
                    } < "$B/pkg" && [ "${#staged_pkg}" -eq 64 ]; then
                        case "$staged_pkg" in *[!a-f0-9]*) ;; *) stamp_ok=1 ;; esac
                    fi
                    [ "$stamp_ok" = 1 ]
                    if [ "$staged_pkg" = "$pkg" ]; then
                        need_stage=0
                    fi
                fi
                if [ "$need_stage" = 1 ]; then
                    P=$D/packages/$pkg
                    [ "$(readlink -f "$P")" = "$P" ]
                    [ "$(stat -c %a:%u:%g "$P")" = 700:0:0 ]
                    [ -f "$P/files.sha256" ] && [ ! -L "$P/files.sha256" ]
                    [ -f "$F" ] && [ -x "$F" ] && [ ! -L "$F" ]
                    [ "$("$F" h "$P/files.sha256")" = "$pkg" ]
                    tmp=
                    old=
                    trap '\''if [ -n "$tmp" ]; then rm -rf "$tmp"; fi; if [ -n "$old" ]; then rm -rf "$old"; fi'\'' EXIT
                    trap '\''exit 1'\'' HUP INT TERM
                    tmp=$(mktemp -d "$R/.diag-XXXXXX")
                    chmod 700 "$tmp"
                    for f in install session.sh; do
                        [ -f "$P/$f" ] && [ ! -L "$P/$f" ]
                        exp=$(awk -v k="$f" '\''$2 == k { n++; print $1 } END { exit n != 1 }'\'' "$P/files.sha256")
                        cp "$P/$f" "$tmp/$f"
                        chmod 700 "$tmp/$f"
                        [ "$("$F" h "$tmp/$f")" = "$exp" ]
                    done
                    printf '\''%s\n'\'' "$pkg" > "$tmp/pkg"
                    chmod 600 "$tmp/pkg"
                    if [ -d "$B" ]; then
                        old=$(mktemp -d "$R/.diag-XXXXXX")
                        chmod 700 "$old"
                        mv "$B" "$old/prev"
                        if mv "$tmp" "$B"; then
                            tmp=
                            rm -rf "$old"
                            old=
                        else
                            mv "$old/prev" "$B" 2>/dev/null || :
                            exit 1
                        fi
                    else
                        mv "$tmp" "$B"
                        tmp=
                    fi
                fi
                (timeout -t 15 sh "$B/session.sh" --diag-body "$1" || :) | timeout -t 30 "$B/install" --write-diag "$1"
            ' _ "$1" </dev/null >/dev/null 2>&1
        }

        oc_finish_selection() {
            if [ "$oc_result" = 0 ]; then
                SMCFG_NORMALMODE=/tmp/open-connect/feature/sm.conf
                SMCFG_WCPMODE=/tmp/open-connect/feature/sm_WCP.conf
            fi
            case "$oc_result" in
                0|2)
                    if [ -d /tmp/open-connect/ignition ] && [ ! -L /tmp/open-connect/ignition ]; then
                        (
                            unset LD_LIBRARY_PATH LD_PRELOAD LD_AUDIT ENV BASH_ENV
                            PATH=/usr/bin:/bin:/usr/sbin:/sbin
                            export PATH
                            exec 7>&- 8>&- 9>&-
                            [ -f /tmp/open-connect/ignition/ignition ] &&
                                [ ! -L /tmp/open-connect/ignition/ignition ] &&
                                [ -x /tmp/open-connect/ignition/ignition ] &&
                                exec /tmp/open-connect/ignition/ignition
                        ) </dev/null >/dev/null 2>&1 &
                        (
                            unset LD_LIBRARY_PATH LD_PRELOAD LD_AUDIT ENV BASH_ENV
                            PATH=/usr/bin:/bin:/usr/sbin:/sbin
                            export PATH
                            exec 7>&- 8>&- 9>&-
                            umask 077
                            usb_seen=0
                            boot_tries=0
                            acc_on=0
                            acc_off_sent=0
                            ticks=0
                            armed=0
                            mark_last=-1
                            mark_cd=0
                            while [ -L /tmp/open-connect/boot-id ]; do
                                if [ "$mark_cd" -gt 0 ]; then
                                    mark_cd=$((mark_cd - 1))
                                fi
                                has_usb=0
                                for v in sda1 sdb1 sdc1 sdd1; do
                                    if [ -f "/tmp/mnt/$v/open-connect-log" ] && [ ! -L "/tmp/mnt/$v/open-connect-log" ]; then
                                        has_usb=1
                                        break
                                    fi
                                done
                                acc=
                                read -r acc < /sys/class/gpio/ACC_Sense/value 2>/dev/null || :
                                if [ "$has_usb" = 1 ]; then
                                    if [ "$armed" = 0 ] || [ ! -f /tmp/open-connect/diag-armed ] || [ -L /tmp/open-connect/diag-armed ]; then
                                        armed=0
                                        if [ -d /tmp/open-connect ] && [ ! -L /tmp/open-connect ] &&
                                            [ "$(stat -c %a:%u:%g /tmp/open-connect 2>/dev/null)" = 700:0:0 ]; then
                                            if [ ! -f /tmp/open-connect/diag-armed ] || [ -L /tmp/open-connect/diag-armed ] ||
                                                [ "$(stat -c %a:%u:%g /tmp/open-connect/diag-armed 2>/dev/null)" != 600:0:0 ]; then
                                                rm -f /tmp/open-connect/diag-armed 2>/dev/null || :
                                                (set -C; : > /tmp/open-connect/diag-armed) 2>/dev/null || :
                                            fi
                                            if [ -f /tmp/open-connect/diag-armed ] && [ ! -L /tmp/open-connect/diag-armed ] &&
                                                [ "$(stat -c %a:%u:%g /tmp/open-connect/diag-armed 2>/dev/null)" = 600:0:0 ]; then
                                                armed=1
                                            fi
                                        fi
                                    fi
                                    if [ "$acc" = 0 ] && [ "$acc_on" = 1 ] && [ "$acc_off_sent" = 0 ]; then
                                        sleep 1
                                        acc=
                                        read -r acc < /sys/class/gpio/ACC_Sense/value 2>/dev/null || :
                                        if [ "$acc" = 0 ]; then
                                            acc_off_sent=1
                                            ticks=0
                                            oc_diag_run acc_off || :
                                        fi
                                    else
                                        if [ "$acc_off_sent" = 0 ] && [ "$usb_seen" = 0 ] && [ "$boot_tries" -lt 5 ]; then
                                            boot_tries=$((boot_tries + 1))
                                            ticks=0
                                            if oc_diag_run boot; then
                                                usb_seen=1
                                            fi
                                        fi
                                        mark_ran=0
                                        if [ "$acc" != 0 ] && [ -d /tmp/open-connect ] && [ ! -L /tmp/open-connect ] &&
                                            { [ -e /tmp/open-connect/diag-mark.req ] || [ -L /tmp/open-connect/diag-mark.req ]; }; then
                                            if [ "$(stat -c %a:%u:%g /tmp/open-connect 2>/dev/null)" = 700:0:0 ]; then
                                                mark_ok=0
                                                if [ -f /tmp/open-connect/diag-mark.req ] && [ ! -L /tmp/open-connect/diag-mark.req ] &&
                                                    [ "$(stat -c %a:%u:%g /tmp/open-connect/diag-mark.req 2>/dev/null)" = 600:0:0 ]; then
                                                    mark_ok=1
                                                fi
                                                rm -f /tmp/open-connect/diag-mark.req 2>/dev/null || :
                                                if [ "$mark_ok" = 1 ]; then
                                                    mark_due=0
                                                    mark_now=-1
                                                    if read -r mark_up _ < /proc/uptime 2>/dev/null; then
                                                        case "$mark_up" in
                                                            *[!0-9.]*|*.*.*|""|.*|0[0-9]*) ;;
                                                            *.*)
                                                                mark_s=${mark_up%.*}
                                                                mark_f=${mark_up#*.}
                                                                case "$mark_f" in
                                                                    [0-9][0-9]) mark_now=$((mark_s * 100 + 1$mark_f - 100)) ;;
                                                                    [0-9]) mark_now=$((mark_s * 100 + mark_f * 10)) ;;
                                                                    *) mark_now=$((mark_s * 100)) ;;
                                                                esac
                                                                ;;
                                                            *) mark_now=$((mark_up * 100)) ;;
                                                        esac
                                                    fi
                                                    if [ "$mark_now" -ge 0 ]; then
                                                        if [ "$mark_last" -lt 0 ] || [ $((mark_now - mark_last)) -ge 2000 ]; then
                                                            mark_last=$mark_now
                                                            mark_due=1
                                                        fi
                                                    elif [ "$mark_cd" -eq 0 ]; then
                                                        mark_cd=10
                                                        mark_due=1
                                                    fi
                                                    if [ "$mark_due" = 1 ]; then
                                                        logger -t open-connect "diag_mark reason=mark" 2>/dev/null || :
                                                        ticks=0
                                                        mark_ran=1
                                                        oc_diag_run mark || :
                                                    fi
                                                fi
                                            fi
                                        fi
                                        if [ "$acc" = 1 ]; then
                                            acc_on=1
                                            acc_off_sent=0
                                            if [ "$mark_ran" = 0 ]; then
                                                ticks=$((ticks + 1))
                                                if [ "$ticks" -ge 30 ]; then
                                                    ticks=0
                                                    oc_diag_run periodic || :
                                                fi
                                            fi
                                        fi
                                    fi
                                else
                                    if [ "$armed" = 1 ] || [ -e /tmp/open-connect/diag-armed ] || [ -L /tmp/open-connect/diag-armed ] ||
                                        [ -e /tmp/open-connect/diag-mark.req ] || [ -L /tmp/open-connect/diag-mark.req ]; then
                                        if [ -d /tmp/open-connect ] && [ ! -L /tmp/open-connect ] &&
                                            [ "$(stat -c %a:%u:%g /tmp/open-connect 2>/dev/null)" = 700:0:0 ]; then
                                            rm -f /tmp/open-connect/diag-armed /tmp/open-connect/diag-mark.req 2>/dev/null || :
                                        fi
                                        armed=0
                                    fi
                                    usb_seen=0
                                    boot_tries=0
                                    ticks=0
                                    if [ "$acc" = 1 ]; then
                                        acc_on=1
                                        acc_off_sent=0
                                    fi
                                fi
                                sleep 2
                            done
                        ) </dev/null >/dev/null 2>&1 &
                    fi
                    ;;
            esac
        }

        if test "$oc_result" = 95 && test -f /usr/bin/open-connect-boot-select && test ! -L /usr/bin/open-connect-boot-select && test -x /usr/bin/open-connect-boot-select; then
            oc_directory=$(mktemp -d /tmp/.open-connect-gate-XXXXXX) || oc_directory=
            if test -n "$oc_directory" && test -d "$oc_directory" && test ! -L "$oc_directory"; then
                if mkfifo -m 600 "$oc_directory/control"; then
                    if oc_gate_worker 7<>"$oc_directory/control" 8>"$oc_directory/control"; then :; else oc_result=1; fi
                    rm "$oc_directory/control"
                fi
                rmdir "$oc_directory"
            fi
            # A setup failure before launch may use the historical sync entry.
            if test "$oc_launched" = false; then
                oc_remaining
                if test "$oc_wait" -gt 0; then
                    if timeout -t "$oc_wait" /usr/bin/open-connect-boot-select select; then oc_result=0; else oc_result=$?; fi
                else
                    oc_result=1
                fi
            fi
        fi

        if test "$oc_result" = 95; then
            oc_remaining
            if test "$oc_wait" -gt 0; then
                if timeout -t "$oc_wait" sh -c 'set -eu
umask 077
test "$(id -u)" = 0
awk '\''$2 == "/tmp/mnt/data_persist/open-connect" || index($2, "/tmp/mnt/data_persist/open-connect/") == 1 || $2 == "/tmp/open-connect" || index($2, "/tmp/open-connect/") == 1 { bad = 1 } $2 == "/" { if ($1 == "rootfs" && $3 == "rootfs" && $4 == "rw" && !r && !rf) rf++; else if ($1 == "/dev/ffx01p1" && $3 == "relfs" && $4 == "ro,noatime") r++; else bad = 1 } $2 == "/tmp/mnt/data_persist" { if ($1 != "/dev/mmcblk0p2" || $3 != "relfs") bad = 1; d++; split($4, a, ","); for (i in a) if (a[i] == "rw") rw++ } END { exit bad || r != 1 || d != 1 || rw != 1 }'\'' /proc/self/mounts
D=/tmp/mnt/data_persist/open-connect
R=/tmp/open-connect
test "$(readlink -f "$D")" = "$D"
test "$(stat -c '\''%a:%u:%g'\'' "$D")" = 700:0:0
if test ! -e "$R" && test ! -L "$R"; then mkdir -m 700 "$R"; fi
test "$(readlink -f "$R")" = "$R"
test "$(stat -c '\''%a:%u:%g'\'' "$R")" = 700:0:0
test -f "$D/record"
test ! -L "$D/record"
test "$(wc -l < "$D/record")" -eq 1
IFS="|" read -r format phase rev package rest < "$D/record"
test "$format" = OC1
test "${#package}" -eq 64
case "$package" in *[!a-f0-9]*) exit 1 ;; esac
P=$D/packages/$package
test "$(readlink -f "$P")" = "$P"
test "$(stat -c '\''%a:%u:%g'\'' "$P")" = 700:0:0
test -f "$P/files.sha256"
test ! -L "$P/files.sha256"
test -f "$P/install"
test ! -L "$P/install"
test -x "$P/install"
digest=$(openssl dgst -sha256 < "$P/files.sha256")
test "${digest##* }" = "$package"
inst_exp=$(awk '\''$2 == "install" { n++; print $1 } END { exit n != 1 }'\'' "$P/files.sha256")
test "${#inst_exp}" -eq 64
case "$inst_exp" in *[!a-f0-9]*) exit 1 ;; esac
rec=$(mktemp -d "$R/.recover-XXXXXX")
trap '\''rm -rf "$rec"'\'' EXIT
trap '\''exit 1'\'' HUP INT TERM
cp "$P/install" "$rec/install"
chmod 700 "$rec/install"
inst_got=$(openssl dgst -sha256 < "$rec/install")
test "${inst_got##* }" = "$inst_exp"
"$rec/install" --boot-recover "$P" "$rec"
'; then
                    oc_remaining
                    if test "$oc_wait" -gt 0 && test -f /usr/bin/open-connect-boot-select && test ! -L /usr/bin/open-connect-boot-select && test -x /usr/bin/open-connect-boot-select; then
                        if timeout -t "$oc_wait" /usr/bin/open-connect-boot-select select; then oc_result=0; else oc_result=$?; fi
                    else
                        oc_result=1
                    fi
                else
                    oc_result=1
                fi
            else
                oc_result=1
            fi
        fi

        if test "$oc_released" = true; then
            oc_oem_start=
            read -r oc_oem_start oc_idle < /proc/uptime || oc_oem_start=
        else
            oc_finish_selection
        fi
