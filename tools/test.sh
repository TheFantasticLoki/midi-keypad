#!/usr/bin/env bash
# Run the test suite.
#   tools/test.sh            JVM unit tests (app code, replay harness) + Python tool tests
#   tools/test.sh --all      also the Gradle signing integration tests (builds APKs, ~1 min)
#   tools/test.sh --python   only the Python tool tests (seconds; no Android SDK needed)
#   tools/test.sh --jvm      only the JVM unit tests
# Extra opt-in: MIDI_KEYPAD_TEST_KEYRING=1 also round-trips a test entry through your real
# system keyring (and deletes it again).
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
python="${PYTHON:-python3}"
jvm=1 py=1 gradle_tests=0
case "${1:-}" in
    "") ;;
    --all) gradle_tests=1 ;;
    --python) jvm=0 ;;
    --jvm) py=0 ;;
    *) sed -n '2,8p' "$0" >&2; exit 2 ;;
esac

# Gradle 8.0 / AGP 8.0 need JDK 17; find one if JAVA_HOME isn't set.
if [[ -z "${JAVA_HOME:-}" ]]; then
    jdk="$("$python" -c "import sys; sys.path.insert(0, '$root/tools'); import keys; print(keys.find_jdk() or '')" 2>/dev/null || true)"
    [[ -n "$jdk" ]] && export JAVA_HOME="$jdk" && echo "Using JAVA_HOME=$jdk"
fi

status=0
if (( jvm )); then
    echo "== JVM unit tests"
    (cd "$root" && ./gradlew -q testDebugUnitTest) || status=1
    "$python" - "$root/app/build/test-results/testDebugUnitTest" <<'PY' || true
import glob, re, sys
total = failed = 0
for path in glob.glob(sys.argv[1] + "/TEST-*.xml"):
    head = re.search(r"<testsuite [^>]*>", open(path).read()).group(0)
    get = lambda k: int(re.search(rf'{k}="(\d+)"', head).group(1))
    total += get("tests"); failed += get("failures") + get("errors")
print(f"{total} JVM tests, {failed} failed")
PY
fi
if (( py )); then
    echo "== Python tool tests"
    if ! "$python" -c "import numpy" 2>/dev/null; then
        echo "(numpy isn't installed: the osu_compare tests will be skipped; pip install numpy)"
    fi
    MIDI_KEYPAD_GRADLE_TESTS="$gradle_tests" "$python" -m unittest discover \
        -s "$root/tools/tests" -t "$root/tools/tests" || status=1
fi
if (( status )); then
    echo "FAILED" >&2
else
    echo "All tests passed."
fi
exit $status
