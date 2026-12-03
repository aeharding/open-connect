#!/usr/bin/env bash
# Fast, timeout-bounded Ubuntu apt-get installer for GitHub Actions CI.
#
# Restricts apt-get strictly to the base Ubuntu archive (skipping slow/flaky
# third-party repos under /etc/apt/sources.list.d/), bounds both metadata
# updates and package downloads with hard timeouts so a throttled Azure mirror
# edge (~50 KB/s) cannot stall a job for 10+ minutes, falls back automatically
# to archive.ubuntu.com if the primary mirror stalls or fails, and runs the
# final dpkg unpack with --no-download so a timeout can never leave dpkg
# half-unpacked.
#
# Supports "pkgA|pkgB" alternative tokens, selecting the first candidate
# available in apt-cache after apt-get update.

set -euo pipefail

if [ "$#" -eq 0 ]; then
  exit 0
fi

SUDO=()
if [ "$(id -u)" -ne 0 ]; then
  SUDO=(sudo)
fi

TMP_DIR="$(mktemp -d)"
cleanup() {
  rm -rf "$TMP_DIR"
}
trap cleanup EXIT

prepare_sources() {
  local mode="$1"
  local dir="$TMP_DIR/$mode"
  mkdir -p "$dir/sources.list.d"
  : > "$dir/sources.list"

  if [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then
    if [ "$mode" = "primary" ]; then
      cp /etc/apt/sources.list.d/ubuntu.sources "$dir/sources.list.d/ubuntu.sources"
    else
      sed -E \
        -e 's#mirror\+file:[^[:space:]]+#http://archive.ubuntu.com/ubuntu/#g' \
        -e 's#https?://azure\.archive\.ubuntu\.com/ubuntu/?([[:space:]]|$)#http://archive.ubuntu.com/ubuntu/\1#g' \
        /etc/apt/sources.list.d/ubuntu.sources > "$dir/sources.list.d/ubuntu.sources"
    fi
  elif [ -f /etc/apt/sources.list ]; then
    if [ "$mode" = "primary" ]; then
      cp /etc/apt/sources.list "$dir/sources.list"
    else
      sed -E \
        -e 's#mirror\+file:[^[:space:]]+#http://archive.ubuntu.com/ubuntu/#g' \
        -e 's#https?://azure\.archive\.ubuntu\.com/ubuntu/?([[:space:]]|$)#http://archive.ubuntu.com/ubuntu/\1#g' \
        /etc/apt/sources.list > "$dir/sources.list"
    fi
  else
    return 1
  fi
}

APT_COMMON_OPTS=(
  -o Acquire::ForceIPv4=true
  -o Acquire::http::Timeout=15
  -o Acquire::https::Timeout=15
  -o Acquire::Retries=2
  -o Acquire::Languages=none
  -o Dpkg::Use-Pty=0
)

RESOLVED_PKGS=()
resolve_packages() {
  local -a opts=("$@")
  RESOLVED_PKGS=()
  local spec cand chosen
  local -a alts
  for spec in "${RAW_PKGS[@]}"; do
    if [[ "$spec" == *"|"* ]]; then
      IFS='|' read -r -a alts <<< "$spec"
      chosen="${alts[${#alts[@]}-1]}"
      for cand in "${alts[@]}"; do
        if apt-cache "${opts[@]}" show "$cand" >/dev/null 2>&1; then
          chosen="$cand"
          break
        fi
      done
      RESOLVED_PKGS+=("$chosen")
    else
      RESOLVED_PKGS+=("$spec")
    fi
  done
}

RAW_PKGS=("$@")

attempt_download() {
  local mode="$1"
  local update_timeout="$2"
  local download_timeout="$3"
  local -a opts=("${APT_COMMON_OPTS[@]}")

  if prepare_sources "$mode"; then
    opts+=(
      -o "Dir::Etc::sourcelist=$TMP_DIR/$mode/sources.list"
      -o "Dir::Etc::sourceparts=$TMP_DIR/$mode/sources.list.d"
    )
  fi

  ACTIVE_OPTS=("${opts[@]}")

  "${SUDO[@]}" timeout -v --kill-after=10 "$update_timeout" \
    apt-get "${opts[@]}" update -qq || return 1

  resolve_packages "${opts[@]}"

  "${SUDO[@]}" env DEBIAN_FRONTEND=noninteractive timeout -v --kill-after=10 "$download_timeout" \
    apt-get "${opts[@]}" install -y --no-install-recommends --download-only "${RESOLVED_PKGS[@]}" || return 1
}

ACTIVE_OPTS=()
if ! attempt_download primary 30 45; then
  echo "::warning::Primary Ubuntu apt mirror failed or timed out; retrying via archive.ubuntu.com" >&2
  "${SUDO[@]}" find /var/cache/apt/archives/partial /var/lib/apt/lists/partial \
    -mindepth 1 -maxdepth 1 -type f -delete || true
  attempt_download fallback 45 90
fi

"${SUDO[@]}" env DEBIAN_FRONTEND=noninteractive \
  apt-get "${ACTIVE_OPTS[@]}" install -y --no-install-recommends --no-download "${RESOLVED_PKGS[@]}"
