#!/usr/bin/env bash
# Replay a Diagnostics tap log through the current MultiKeyMapping code on the PC.
#   tools/replay.sh path/to/taps-....csv [setting=value ...]
# Fetch logs from the phone first with tools/pull-taplogs.sh.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
pkg="$root/app/src/main/java/gay/nihil/lena/midikeypad"
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
javac -nowarn -d "$out" \
    "$pkg/MultiKeyMapping.java" "$pkg/ScreenTapContext.java" "$pkg/KeypadModes.java" \
    "$root/app/src/test/java/gay/nihil/lena/midikeypad/TapLogReplay.java"
java -cp "$out" gay.nihil.lena.midikeypad.TapLogReplay "$@"
