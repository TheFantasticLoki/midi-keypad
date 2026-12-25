#!/usr/bin/env bash
# Copy Diagnostics tap logs from the connected phone into ./taplogs/
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$root/taplogs"
adb pull /sdcard/Android/data/gay.nihil.lena.midikeypad/files/taplogs/. "$root/taplogs/"
ls -l "$root/taplogs"
