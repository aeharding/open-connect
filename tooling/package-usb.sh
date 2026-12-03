#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copy authored files verbatim. Generated text is limited to checksum data and VERSION metadata.
set -eu
umask 022
LC_ALL=C
TZ=UTC
export LC_ALL TZ
out=$1
case "$out" in /*) ;; *) out=$PWD/$out;; esac
test -f "$out/api" || { echo 'Build with make release.' >&2; exit 1; }
if [ "${OC_VERSION+set}" = set ]; then
    version=$OC_VERSION
else
    version=$(cat cmu/installer/VERSION)
fi
case "$version" in ''|.*|-*|*[!a-zA-Z0-9.-]*) exit 1;; esac
test "${#version}" -le 62 || exit 1
root_dir=open-connect-$version-usb
test ! -e "$out/usb" && test ! -L "$out/usb" || { echo 'Choose a fresh OUT directory.' >&2; exit 1; }
mkdir "$out/usb"
mkdir "$out/usb/$root_dir"
set -- cmu/installer/usb-root/*.up
test "$#" -eq 1
test -f "$1"
test ! -L "$1"
cp "$1" cmu/installer/usb-root/jci-autoupdate "$out/usb/$root_dir/"
package=$out/usb/$root_dir/open-connect
mkdir "$package"
for file in run.sh session.sh service.sh usb-service.sh loader.js runtime.js maintenance.js dialog.js settings.js carplay.js \
    console.sh startup-hook.sh startup-join.sh carplayd-wrap.sh aap-service-wrap.sh nng-speed.sh \
    system-hook.js base-logging.js defer-gap2.sh defer-nav.sh ui-profile.awk ui-modules.tsv wireless.sh wireless-device.awk preferences.awk services.tsv sm-profile.awk KENATIA-LICENSE; do
    cp "cmu/installer/$file" "$package/$file"
done
printf '%s\n' "$version" > "$package/VERSION"
cp cmu/features/disclaimer/layout.txt "$package/layout.txt"
for file in api install flush boot-select ignition touch-disable.so carplay-touch.so carplay-dialog.so aa.so aa-nms.so aa-tcp.so usbmgr.so native.bin branch.bin sizes.bin layout.bin vui-path.bin mmui-path.bin mmui-sizes.bin mmui-length.bin mmui-pointer.bin mmui-count-pointer.bin; do
    cp "$out/$file" "$package/$file"
done
cp LICENSE "$package/LICENSE"
(
    cd "$package"
    for file in *; do
        test "$file" != files.sha256 || continue
        digest=$(openssl dgst -sha256 < "$file")
        printf '%s  %s\n' "${digest##* }" "$file"
    done > files.sha256
)
name=$root_dir.zip
archive=$out/$name
test ! -e "$archive"
test ! -L "$archive"
(
    cd "$out/usb"
    find "$root_dir" -type d -exec chmod a-st,u=rwx,go=rx {} +
    find "$root_dir" -type f -exec chmod 0644 {} +
    find "$root_dir" -exec touch -t 202601010000 {} +
    find "$root_dir" | LC_ALL=C sort | zip -q -X -@ "$archive"
)
digest=$(openssl dgst -sha256 < "$archive")
printf '%s  %s\n' "${digest##* }" "$name" > "$out/SHA256SUMS"
printf '%s\n' "$archive"
