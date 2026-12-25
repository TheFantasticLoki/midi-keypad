#!/usr/bin/env bash
# Replay a Diagnostics tap log through the current MultiKeyMapping code on the PC.
#   tools/replay.sh [path/to/taps-....csv] [setting=value ...]
# With no path, replays the newest log in taplogs/.
# Fetch logs from the phone first with tools/pull-taplogs.sh.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
pkg="$root/app/src/main/java/gay/nihil/lena/midikeypad"
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
javac -nowarn -d "$out" \
    "$pkg/MultiKeyMapping.java" "$pkg/ScreenTapContext.java" "$pkg/KeypadModes.java" "$pkg/TouchShapeFilter.java" \
    "$root/app/src/test/java/gay/nihil/lena/midikeypad/TapLogReplay.java"
# With no log given (or only setting=value overrides), use the newest pulled log.
if [[ $# -eq 0 || "$1" == *=* ]]; then
    newest="$(ls -t "$root"/taplogs/*.csv 2>/dev/null | head -1 || true)"
    if [[ -z "$newest" ]]; then
        echo "No logs in $root/taplogs/ - run tools/pull-taplogs.sh first." >&2
        exit 1
    fi
    echo "Replaying newest log: ${newest#$root/}"
    set -- "$newest" "$@"
fi
if [[ ! -f "$1" ]]; then
    echo "No such log: $1" >&2
    echo "Available logs:" >&2
    ls -1t "$root"/taplogs/*.csv 2>/dev/null | sed "s|^$root/|  |" >&2 || echo "  (none - run tools/pull-taplogs.sh)" >&2
    exit 1
fi
java -cp "$out" gay.nihil.lena.midikeypad.TapLogReplay "$@"
