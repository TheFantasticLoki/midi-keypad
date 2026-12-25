# Findings from recorded sessions — December 2026

Data: 7 Diagnostics tap logs from one player (2-key osu!, ring + index fingers, Pixel 9
Pro, USB MIDI), about 7,800 presses in total, most of them from real maps. Master mode,
adaptive lanes, 10% deadzone. Analysed with `tools/replay.sh` and ad-hoc scripts; every
replay with the recorded settings reproduced the phone's decisions 100%.

## Latency (Pixel 9 Pro, USB)

| Stage | p50 | p95 |
|---|---|---|
| Kernel input timestamp → app touch listener | ~5.1 ms | ~9 ms |
| App → MIDI handed to the system (after the reorder fix) | ~0.5 ms | ~0.9 ms |
| Kernel → MIDI | ~5.7 ms | ~8.5–10 ms |

- The app's own share was 1.14 ms p50 before haptics moved after the MIDI send, ~0.5 ms after.
- Kernel → app has a ~3 ms floor and is *slower* after idle gaps (isolated taps ~5.7 ms
  vs ~4.7 ms inside fast runs), so it isn't main-thread contention. An ADPF performance
  hint made no measurable difference. This is Android's input pipeline; only a different
  input path could change it (rewrite research).
- Touchscreen hardware time (scan + firmware) isn't included and needs a camera to measure.
- Touch sample interval ~3.1 ms (~320 Hz).

## The middle finger touches the screen constantly

- Roughly 30–38% of all contacts are middle-finger touches, and the deadzone drops them.
- Most land 8–30 ms *after* a ring/index press while that finger is still down (sympathetic
  movement). In streams, many land 4–25 ms *before* the real press instead.
- At the moment of touch they differ from index/ring touches:

| Feature | Index / ring (p10–p90) | Middle (p10–p90) |
|---|---|---|
| Vertical position (fraction of height) | 0.49–0.63 | 0.38–0.49 (longer finger, lands higher) |
| Pressure | 0.41–1.00 | 0.22–0.56 |
| Contact size (touchMajor) | 129–199 px | 87–140 px |
| Hold time (only known on release) | ~120 ms | ~40 ms |

- Horizontal position alone overlaps: middle touches spread over 41–56% of the width and
  cut into both keys' inner edges.

## What the touch-shape filter does

`TouchShapeFilter` learns both profiles online (finger profile from taps the position rules
accept, middle profile from taps they drop in the deadzone) and overrides the position
decision only for clear cases. With an outlier guard (touches resembling neither profile are
left to the position rules), it rescues ~0.3% of presses and blocks ~0.3% across the logs.
The blocks are all light, small touches; the rescues are firm, full-size ones.

**Giant contacts:** about 0.5% of presses are 300–525 px at full pressure, probably the
middle and index fingers merging into one blob during hard double presses. Some are held like
sliders. The first filter version blocked them; this caused a double tap where neither note
was sent. The outlier guard fixes it.

## Streams: the remaining misses look like middle-finger taps

- 44 dropped taps fall exactly into a hole in an alternating stream's rhythm (neighboring
  sent notes ~2 beats apart, usually on the same key, with the dropped tap at the midpoint).
  They are almost certainly intended.
- Their touch looks like a middle finger (height 0.45, pressure 0.29, 109 px, center of the
  screen). They cluster in long stream sections: 13 in one 40-second stretch. Most likely the
  middle finger takes over some index/ring beats in long streams, or the finger lands as a
  light, high fingertip tap.
- No real-time rule separates them. At the moment of touch, an on-beat center tap is followed
  by the real press 4–25 ms later about 90% of the time (124 vs 14 cases). Sending it at once
  would mostly create double notes. Waiting 40 ms before sending would recover ~20 taps (40 ms
  late) and create ~7 doubles across all logs: not worth it now.
- For the rewrite: treat this as a *player-model* problem (which finger is on which beat),
  not a hit-test problem. Hold time, lead/lag relative to the other finger, and rhythm would
  all be inputs, and some decisions might need a short, configurable delay.

## End-to-end check against an osu! replay

One run (LATHI [null], OD 10, HalfTime at a custom 0.89× speed) was lined up against its
osu!lazer replay. The replay stores the key presses osu! registered plus the cursor
position, and the map gives every note's time. The alignment fits the playback speed and the
offset between clocks.

- 752 of osu!'s 760 recorded presses match a note the phone sent: 697 within 6 ms, residual
  p10/p50/p90 −5 / −0.5 / +3 ms (game-frame jitter). Of 765 notes sent during the run, 12 of
  the 13 without a match fell in the first second, before osu! records input; one was mid-run.
  So USB MIDI → ALSA → osu! delivered essentially everything, promptly.
- Only 1 of 694 notes had no press at all in its 50 window. A simulated judgement gets 21 of the
  32 misses; every one of those had an on-time press (mostly within ±30 ms) with the cursor
  44–145 px from the center (circle radius 37). The run was lost to aim in the dense sections.
  Timing error there rose from ~7–8 ms to 13–21 ms (p50), and aim error from ~12 px to ~20 px.
- On easy sections, timing error was 7–8 ms p50 at OD 10, a sign the keypad is consistent.

**osu!lazer MIDI quirk (Linux):** osu!'s MIDI library (alsa-sharp) left an earlier ALSA
sequencer client alive but unread after reconnecting to the phone. Its input pool filled (200 of
200 cells) and 499 deliveries to it failed. The live client never queued more than 2 events, so
this didn't affect play, but if osu! ever kept reading from the stale client, every note would be
lost. Restarting osu! after re-plugging or switching the phone's USB mode avoids it. Check with
`cat /proc/asound/seq/clients`.

## Other

- Two fingers on the same key: 9 presses in ~5,400 (0.17%) sent nothing because that note
  was already held. For 2-key osu! the better behavior is to send the free key, not to
  retrigger, because retriggering would release a held slider.
- The deadzone width setting barely matters on its own: going from 10% to 6% changed 9 of
  1,578 decisions. The hidden margin and the target limits decide most drops (see the audit).
