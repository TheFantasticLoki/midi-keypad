# midi-keypad
An android app that turns an Android device into a MIDI keypad, usable to play games such as [osu!](https://github.com/ppy/osu) or other rhythm games in general.

## Two-key osu! modes

The original two-key modes and static osu!mania 4K mode remain available. The added modes are:

- **Fixed center deadzone:** Configurable gap centered on the split; touches in the gap do not send MIDI notes.
- **Adaptive split:** Learns left/right touch positions over a configurable history and moves the split between them, within a configured limit. An optional rapid-alternation strategy assigns taps outside the moving deadzone to opposite keys; other taps use touch position.
- **Adaptive buttons:** Starts with targets at one quarter and three quarters of the screen width, then moves each target toward recent taps. Target width, history size, maximum movement, deadzone, and optional rapid alternation are configurable.
- **Master mode:** Configure 2–8 keys, choose static or adaptive placement, set the deadzone and target width, assign a MIDI note to each key, and select a shared MIDI channel. Adaptive placement learns screen-wide tap clusters and moves equal-width lanes together while keeping a separate target and acceptance range for each key.

Deadzone, target width, and movement limits are percentages of screen width, so they scale with device size and orientation. Settings are retained between launches.

The fixed and adaptive modes display a live overlay of their active regions and deadzone. Adaptive overlays update as the split or button targets move.

Recognized key presses provide system haptic feedback when enabled on the device. Deadzone touches and key releases do not trigger feedback.

Master mode is selected by default and starts with two keys, adaptive placement, and an 8% screen-width deadzone on MIDI channel 3, using notes 60–61. Adaptive placement uses tap-position clusters from the whole screen, independent of which key each tap initially hits. Once distinct clusters are learned, target centers and the deadzone follow hand movement while lane widths remain equal. Taps in the deadzone do not send MIDI; other taps are accepted within the configured target width plus movement limit. The overlay shows the targets, acceptance ranges, and deadzone. The deadzone is capped as needed to leave a tappable area for every key. Key count, note assignments, channel, placement, target width, history size, movement limit, and deadzone width can all be changed from the main screen. The earlier modes remain available as legacy options.

Adaptive master lanes learn stable tap clusters from all tap locations, not zone-local histories or simultaneous tap pairs. This lets two fingers build separate clusters even when both initially land in the same key. After learning, each target follows its own tap history inside the button; the equal-width buttons move together only when multiple targets show a matching drift and are nearing their movement limits. The deadzone stays centered between learned targets, with a narrow edge margin that also filters taps. Repeated taps in or near the deadzone form a separate cluster that tracks relative to the moving gap without moving either target. The target width and movement limit define the acceptance range, so adjust them to balance forgiving taps with filtering.


## Middle-finger filter (Master mode)

Optional, off by default. It learns how your index/ring taps differ from middle-finger
taps by vertical position, pressure and contact size. With **Rescue**, deadzone taps that
clearly look like an index/ring tap are sent on the nearest key. With **Rescue + block**,
taps on a key that clearly look like a middle-finger tap are also dropped. Touches that
resemble neither (e.g. two fingers merging into one large contact) are left to the normal
position rules. See `docs/findings-2026-12.md` for the data behind it.

## Diagnostics

Tick **Diagnostics** on the main screen to show a latency readout and red markers on
dropped taps, and to save a per-touch log on the phone. On the PC:

```bash
tools/pull-taplogs.sh                     # copy logs from the phone into taplogs/
tools/replay.sh                           # replay the newest log through the current code
tools/replay.sh customDeadzonePercent=6   # ...with different settings
tools/osu_compare.py path/to/replay.osr --osu-dir /path/to/osu   # needs numpy
```

`osu_compare.py` lines a tap log up with the osu! replay of the same run (export it from
osu!lazer). It reports whether every note reached osu!, why each note was missed (no press,
early press, aim, or a touch the keypad dropped), timing and aim per section, and with
`--labels out.csv` which touches were intended and which were extra.

## Building

You need a **JDK 17** (Gradle 8.0 / AGP 8.0 can't run on newer JDKs) and the Android SDK,
either from Android Studio or via `ANDROID_HOME`. Python 3 is only needed for the tools.

```bash
JAVA_HOME=/path/to/jdk-17 ./gradlew assembleDebug testDebugUnitTest
```

Debug builds need no setup: Android signs them with this machine's debug key. A release
build without a key is left unsigned. CI (`.github/workflows/ci.yml`) runs the unit tests and
builds a debug APK on every push and pull request. The APK is attached to the workflow run.

### Tests

```bash
tools/test.sh            # JVM unit tests + Python tool tests (finds JDK 17 itself)
tools/test.sh --python   # tool tests only: seconds, no Android SDK needed
tools/test.sh --all      # also real Gradle builds checking APK signing (~1 min)
```

- **JVM** (`app/src/test`): key mapping, touch-shape filter, diagnostics, and the replay
  harness. Replaying a log with unchanged settings must reproduce the phone's decisions
  exactly, with the filter off and on.
- **Python** (`tools/tests`): `keys.py`, with keys in a temporary folder and passwords in an
  in-memory store. `osu_compare.py`, on a synthetic run with planted misses. The release
  tag parser and `replay.sh`.
- **Gradle signing** (`tools/tests/test_gradle_signing.py`): unsigned by default, managed
  keys for both build types, the CI environment taking precedence, a clear error for a
  missing password, and tests that never touch a release key.

The tests never use your real keyring or keys. `MIDI_KEYPAD_TEST_KEYRING=1` adds one round
trip through the system keyring. CI runs all of it on every push.

Docs: `docs/audit-2026-12.md` (code audit), `docs/findings-2026-12.md` (measurements).

## Signing

`tools/keys.py` creates and manages signing keys. Keystores are kept in your user config
folder (`~/.config/midi-keypad/keys` on Linux, `~/Library/Application Support/...` on macOS,
`%APPDATA%\midi-keypad\keys` on Windows). Their passwords are kept in the system keyring
(Secret Service on Linux, Keychain on macOS, Credential Manager on Windows), so nothing secret
is ever in the repository or an `.env` file. Without a keyring (`--store none`), the password
is asked for at build time.

```bash
tools/keys.py create dev                # a key for trying release builds on your phone
tools/keys.py use dev --for release     # this checkout signs release builds with it
./gradlew assembleRelease               # works from Android Studio too
tools/keys.py build release             # same, but finds JDK 17 and asks for passwords
tools/keys.py list                      # keys, fingerprints, what this checkout uses
./gradlew assembleRelease -Psigning.release=other   # a different key for one build
```

The selection is saved in `local.properties`, which isn't committed. `--for debug` signs debug
builds with a key too, useful to keep the same signature across several machines. Gradle only
looks up a key for builds of that type, so tests and debug builds never touch the release
key. Run `tools/keys.py --help` for every command (`import`, `password`, `remove`, ...).

Android only installs an update signed with the same key as the installed app. Switching
between a debug build, your own release key and the official releases means uninstalling
first, which resets the app's settings.

## Releases

Pushing a tag `vMAJOR.MINOR[.PATCH]` (e.g. `v1.2` or `v1.2.0`, or `v1.3-beta.1` for a
pre-release) runs `.github/workflows/release.yml`. It runs the tests, builds a release APK with version
name `1.2.0` and version code `10200`, signs it with the key in the repository's secrets, and
publishes it with a SHA-256 checksum as a GitHub release. If `docs/releases/<version>.md` exists
(e.g. `docs/releases/1.2.md` for `v1.2`), it becomes the release description, followed by
GitHub's generated list of changes. Commit it before pushing the tag.

Setting up a repository, the first time or for a fork:

```bash
tools/keys.py create release            # once; back it up (see below)
tools/keys.py ci release                # sets the 4 secrets on this GitHub repo via gh
git tag v1.0.0 && git push origin v1.0.0
```

(`tools/keys.py ci release --print` shows the values to enter by hand under Settings →
Secrets and variables → Actions: `RELEASE_KEYSTORE_BASE64`, `RELEASE_KEYSTORE_PASSWORD`,
`RELEASE_KEY_ALIAS`, `RELEASE_KEY_PASSWORD`.)

**Back up the release key.** Copy the `.p12` file shown by `tools/keys.py list` and its password
(`tools/keys.py password release`) to a password manager or another safe place. Without it, no
future version can be installed over the published app.

**Taking over the project:** if the previous maintainer hands you their key,
`tools/keys.py import release their-key.p12` and `tools/keys.py ci release` carry on with
it, and existing users can update normally. Without their key, create a new one. Users will
have to uninstall the old app once. Consider changing `applicationId` in `app/build.gradle`
so both apps can be installed side by side.
