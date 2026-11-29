#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Boot-scoped NNG navigation speed-restriction unlock (touch=3).
# Verifies stock /jci/nng/NNG_debugging_OFF.ini before bind-mounting RAM config;
# never writes to /data and always signals nng-ready/exits 0 so jcinavi starts.
set -eu
umask 022

src=/jci/nng/NNG_debugging_OFF.ini
dst=/tmp/open-connect/feature/nng-speed.ini
ready=/tmp/open-connect/feature/nng-ready
flush=/tmp/open-connect/ignition/flush

finish() {
    if [ ! -e "$ready" ] && [ ! -L "$ready" ]; then
        (set -C; printf 'ready\n' > "$ready") 2>/dev/null || :
    fi
}
trap finish EXIT

if [ -f "$src" ] && [ ! -L "$src" ] && [ "$(readlink -f "$src")" = "$src" ] &&
    [ -x "$flush" ] && [ ! -L "$flush" ] &&
    [ ! -e "$dst" ] && [ ! -L "$dst" ] && [ ! -e "$dst.tmp" ] && [ ! -L "$dst.tmp" ] &&
    [ "$("$flush" h "$src")" = 9944e7ba918a731759349e95e5330a7ba332537e3d37fd8a223b283920dbdc28 ]; then
    if (set -C; printf '!version:0\n\n[jci]\nenable_speedrestriction=0\n' > "$dst.tmp") &&
        chmod 644 "$dst.tmp" && mv "$dst.tmp" "$dst"; then
        /bin/busybox mount -n -o bind "$dst" "$src" 2>/dev/null || rm -f "$dst"
    else
        rm -f "$dst.tmp"
    fi
fi
exit 0
