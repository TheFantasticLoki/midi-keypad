#!/usr/bin/env python3
"""Line up a Diagnostics tap log with the osu! replay of the same run.

The replay holds the key presses osu! registered and the cursor position; the map holds
every note's time and position. Together with the phone's tap log this answers:

  * did every note the phone sent reach osu! (and how late)?
  * which notes were missed, and why: no press, early press, aim, or a touch the keypad
    dropped?
  * which phone touches were intended presses and which were extra (--labels writes them
    out, so the keypad's filters can be scored against real ground truth).

Usage:
  tools/osu_compare.py REPLAY.osr [--log taplogs/taps-....csv] [--map file.osu]
                       [--osu-dir ~/.local/share/osu] [--rate 0.89] [--labels out.csv]

With no --log, the newest log that started before the replay was saved is used. With no
--map, the map is found in osu!lazer's file store (--osu-dir or $OSU_DIR, default
~/.local/share/osu) by the MD5 recorded in the replay. Needs numpy.

Limitations: osu!'s judgement is approximated. Stacked-note offsets, slider ends and
ticks aren't modelled, so the miss count can be lower than the replay's.
"""
import argparse
import bisect
import csv
import datetime
import glob
import hashlib
import lzma
import math
import os
import struct
import sys
from collections import Counter

try:
    import numpy as np
except ImportError:
    sys.exit("osu_compare.py needs numpy (pip install numpy)")

MOD_DT, MOD_HT, MOD_NC = 64, 256, 512


# ---------------------------------------------------------------- replay (.osr)
def _uleb(b, i):
    result = shift = 0
    while True:
        c = b[i]
        i += 1
        result |= (c & 0x7F) << shift
        shift += 7
        if not c & 0x80:
            return result, i


def _string(b, i):
    if b[i] == 0:
        return "", i + 1
    n, i = _uleb(b, i + 1)
    return b[i:i + n].decode("utf8"), i + n


def parse_replay(path):
    with open(path, "rb") as f:
        b = f.read()
    mode, _version = struct.unpack_from("<bi", b, 0)
    i = 5
    md5, i = _string(b, i)
    player, i = _string(b, i)
    _, i = _string(b, i)
    c300, c100, c50, _geki, _katu, miss, _score, combo, _perfect, mods = \
        struct.unpack_from("<6hihbi", b, i)
    i += 23
    _, i = _string(b, i)
    ticks, length = struct.unpack_from("<qi", b, i)
    i += 12
    frames, t = [], 0
    for frame in lzma.decompress(b[i:i + length]).decode().split(","):
        if not frame:
            continue
        w, x, y, z = frame.split("|")
        if int(w) == -12345:  # RNG seed frame
            continue
        t += int(w)
        frames.append((t, float(x), float(y), int(z)))
    saved = datetime.datetime(1, 1, 1) + datetime.timedelta(microseconds=ticks // 10)
    return dict(mode=mode, md5=md5, player=player, mods=mods, combo=combo,
                counts=dict(c300=c300, c100=c100, c50=c50, miss=miss),
                saved_utc=saved.replace(tzinfo=datetime.timezone.utc), frames=frames)


def press_edges(frames):
    """Key-down moments (map ms) with the cursor position, for either osu! key."""
    out, previous = [], 0
    for t, x, y, z in frames:
        for bit in (1, 2):  # M1/K1 and M2/K2
            if z & bit and not previous & bit:
                out.append((t, x, y))
        previous = z
    return out


# ---------------------------------------------------------------- map (.osu)
def parse_map(path):
    difficulty, objects, section = {}, [], None
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        lines = f.read().splitlines()
    for line in lines:
        line = line.strip()
        if line.startswith("["):
            section = line
        elif section == "[Difficulty]" and ":" in line:
            k, v = line.split(":", 1)
            difficulty[k] = float(v)
        elif section == "[HitObjects]" and line:
            f = line.split(",")
            kind = int(f[3])
            objects.append(dict(t=int(f[2]), x=float(f[0]), y=float(f[1]),
                                kind="spinner" if kind & 8 else "slider" if kind & 2
                                else "circle"))
    return difficulty, objects


def find_map(md5, osu_dir):
    store = os.path.join(osu_dir, "files")
    if not os.path.isdir(store):
        sys.exit(f"No osu!lazer file store at {store}; pass --osu-dir or --map")
    for root, _, files in os.walk(store):
        for name in files:
            path = os.path.join(root, name)
            try:
                with open(path, "rb") as f:
                    if not f.read(18).lstrip(b"\xef\xbb\xbf").startswith(b"osu file format"):
                        continue
                    f.seek(0)
                    if hashlib.md5(f.read()).hexdigest() == md5:
                        return path
            except OSError:
                continue
    sys.exit(f"Map with MD5 {md5} not found under {store}; pass --map")


# ---------------------------------------------------------------- tap log
def parse_tap_log(path):
    """Phone presses: time (ms, phone clock), position, touch shape, decision."""
    with open(path) as f:
        rows = [r for r in csv.reader(l for l in f if not l.startswith("#"))][1:]
    presses, down = [], {}
    for r in rows:
        action, pointer, t = r[1], int(r[2]), int(r[3]) / 1e6
        if action == "ACTION_DOWN" or action.startswith("ACTION_POINTER_DOWN"):
            p = dict(t=t, x=float(r[4]) / int(r[6]), y=float(r[5]) / int(r[7]),
                     size=float(r[8]), pressure=float(r[10]), note=int(r[14]),
                     reason=r[15], hold=None)
            presses.append(p)
            down[pointer] = p
        elif action == "ACTION_UP" or action.startswith("ACTION_POINTER_UP"):
            p = down.pop(pointer, None)
            if p:
                p["hold"] = t - p["t"]
    return presses


def pick_tap_log(saved_utc, root=None):
    """Newest taplogs/taps-YYYYmmdd-HHMMSS.csv (local time) that started before the replay."""
    root = root or os.path.normpath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "taplogs"))
    saved_local = saved_utc.astimezone().replace(tzinfo=None)
    best = None
    for path in glob.glob(os.path.join(root, "taps-*.csv")):
        try:
            start = datetime.datetime.strptime(os.path.basename(path)[5:20], "%Y%m%d-%H%M%S")
        except ValueError:
            continue
        if start <= saved_local and (best is None or start > best[0]):
            best = (start, path)
    if best is None:
        sys.exit("No tap log started before the replay was saved; pass --log")
    return best[1]


# ---------------------------------------------------------------- alignment
def align(press_times, sent_times, rates):
    """Find rate and offset with phone_ms = offset + map_ms / rate."""
    rt = np.asarray(press_times, float)
    ph = np.asarray(sent_times, float)
    lo, hi = ph[0] - rt[-1] / min(rates) - 1000, ph[-1] + 1000

    def vote(rate, start, stop, width):
        d = (ph[None, :] - rt[:, None] / rate).ravel()
        d = d[(d > start) & (d < stop)]
        if not len(d):
            return 0, 0.0
        h, e = np.histogram(d, bins=np.arange(start, stop + width, width))
        k = h.argmax()
        return h[k], e[k] + width / 2

    coarse = max((vote(r, lo, hi, 8) + (r,) for r in rates), key=lambda v: v[0])
    _, offset, rate = coarse
    fine = [rate + d * 1e-4 for d in range(-30, 31)] if len(rates) > 1 else [rate]
    best = max((vote(r, offset - 200, offset + 200, 2) + (r,) for r in fine),
               key=lambda v: v[0])
    _, offset, rate = best
    # Final offset: median residual of close matches.
    p = offset + rt / rate
    i = np.clip(np.searchsorted(ph, p), 1, len(ph) - 1)
    nearest = np.where(abs(ph[i] - p) < abs(ph[i - 1] - p), ph[i], ph[i - 1])
    residual = (nearest - p)[abs(nearest - p) < 10]
    if len(residual):
        offset += float(np.median(residual))
    return rate, offset


def candidate_rates(mods, forced):
    if forced:
        return [forced]
    if mods & MOD_HT:
        return [r / 1000 for r in range(500, 1000, 5)]  # lazer allows custom speeds
    if mods & (MOD_DT | MOD_NC):
        return [r / 1000 for r in range(1005, 2005, 5)]
    return [1.0]


def nearest_gap(sorted_values, value):
    i = bisect.bisect_left(sorted_values, value)
    return min((abs(sorted_values[j] - value) for j in (i - 1, i)
                if 0 <= j < len(sorted_values)), default=float("inf"))


# ---------------------------------------------------------------- judgement
def judge(objects, presses, od, cs):
    """Approximate osu!standard judgement. Returns objects with 'result' and details."""
    w300, w100, w50 = 80 - 6 * od, 140 - 8 * od, 200 - 10 * od
    w_miss = 400
    radius = 54.4 - 4.48 * cs
    slack = 6  # stacking offsets aren't modelled
    pending = [o for o in objects if o["kind"] != "spinner"]
    for o in pending:
        o["result"] = None
    for t, x, y in presses:
        for o in pending:
            if o["result"] is not None or t > o["t"] + w50:
                continue
            if t < o["t"] - w_miss:
                break
            distance = math.hypot(x - o["x"], y - o["y"])
            if distance <= radius + slack:
                dt = t - o["t"]
                o.update(press=t, dt=dt, distance=distance,
                         result="300" if abs(dt) <= w300 else "100" if abs(dt) <= w100
                         else "50" if abs(dt) <= w50 else "miss: pressed too early")
            break  # a press only reaches the earliest unjudged note (notelock)
    for o in pending:
        if o["result"] is None:
            near = [p for p in presses if abs(p[0] - o["t"]) <= w50]
            if not near:
                o["result"] = "miss: no press"
            else:
                t, x, y = min(near, key=lambda p: abs(p[0] - o["t"]))
                d = math.hypot(x - o["x"], y - o["y"])
                o.update(press=t, dt=t - o["t"], distance=d)
                o["result"] = ("miss: aim" if d > radius + slack
                               else "miss: blocked by an earlier note")
    return pending, dict(w300=w300, w100=w100, w50=w50, radius=radius)


# ---------------------------------------------------------------- report
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("replay")
    ap.add_argument("--log")
    ap.add_argument("--map")
    ap.add_argument("--osu-dir", default=os.environ.get(
        "OSU_DIR", os.path.expanduser("~/.local/share/osu")))
    ap.add_argument("--rate", type=float, help="playback speed, e.g. 0.75 or 1.5")
    ap.add_argument("--labels", help="write phone presses with intended/extra labels here")
    args = ap.parse_args()

    replay = parse_replay(args.replay)
    if replay["mode"] != 0:
        sys.exit("Only osu!standard replays are supported")
    log_path = args.log or pick_tap_log(replay["saved_utc"])
    map_path = args.map or find_map(replay["md5"], args.osu_dir)
    difficulty, objects = parse_map(map_path)
    phone = parse_tap_log(log_path)
    edges = press_edges(replay["frames"])
    if not edges:
        sys.exit("The replay has no key presses")
    t0 = phone[0]["t"]
    sent = [p for p in phone if p["note"] >= 0]
    sent_t = [p["t"] - t0 for p in sent]

    rate, offset = align([e[0] for e in edges], sent_t, candidate_rates(replay["mods"], args.rate))
    real = lambda m: offset + m / rate          # map ms -> phone ms since log start
    to_map = lambda r: (r - offset) * rate

    c = replay["counts"]
    print(f"replay:  {os.path.basename(args.replay)}")
    print(f"         {c['c300']}x300 {c['c100']}x100 {c['c50']}x50 {c['miss']} misses, "
          f"max combo {replay['combo']}, mods {replay['mods']}")
    print(f"map:     {map_path}  (OD {difficulty.get('OverallDifficulty')}, "
          f"CS {difficulty.get('CircleSize')})")
    print(f"tap log: {log_path}")
    print(f"aligned: speed {rate:.4f}x, run starts {real(edges[0][0]) / 1000:.2f} s into the log")

    # Delivery: phone notes vs osu presses.
    osu_real = sorted(real(e[0]) for e in edges)
    run = (osu_real[0] - 1000, osu_real[-1] + 500)
    sent_run = [p for p in sent if run[0] <= p["t"] - t0 <= run[1]]
    lost = [p for p in sent_run if nearest_gap(osu_real, p["t"] - t0) > 15]
    residuals = [real(e[0]) - min(sent_t, key=lambda s: abs(s - real(e[0]))) for e in edges]
    matched = [r for r in residuals if abs(r) <= 15]
    print("\n== Delivery (phone -> osu!) ==")
    print(f"osu! presses matching a phone note within 15 ms: {len(matched)}/{len(edges)}"
          f"  (residual p50 {np.median(matched) if matched else 0:+.1f} ms)")
    print(f"phone notes during the run with no osu! press: {len(lost)}/{len(sent_run)}")
    for p in lost[:10]:
        print(f"   map {to_map(p['t'] - t0) / 1000:8.3f} s  note {p['note']}")

    # Judgement.
    reached = [o for o in objects if o["t"] <= edges[-1][0] + 200]
    judged, w = judge(reached, edges, difficulty.get("OverallDifficulty", 5),
                      difficulty.get("CircleSize", 4))
    counts = Counter(o["result"] if not o["result"].startswith("miss") else "miss"
                     for o in judged)
    print("\n== Judgement (approximate) ==")
    print(f"simulated {counts['300']}x300 {counts['100']}x100 {counts['50']}x50 "
          f"{counts['miss']} misses  (300 window +-{w['w300']:.0f} map ms, "
          f"circle radius {w['radius']:.0f} px)")
    print(Counter(o["result"] for o in judged if o["result"].startswith("miss")))

    # Keypad involvement in each miss, and labels for every phone touch.
    w50_real = w["w50"] / rate
    for p in phone:
        p["label"] = "extra"
    for o in judged:
        window = [p for p in phone if abs(p["t"] - t0 - real(o["t"])) <= w50_real]
        sent_near = [p for p in window if p["note"] >= 0]
        if "press" in o:
            candidates = [p for p in sent_near
                          if abs(p["t"] - t0 - real(o["press"])) <= 15] or sent_near
        else:
            candidates = sent_near
        if candidates:
            min(candidates, key=lambda p: abs(p["t"] - t0 - real(o["t"])))["label"] = "intended"
        elif window:
            # Nothing was sent for this note: the closest dropped touch is the likely press.
            dropped = min(window, key=lambda p: abs(p["t"] - t0 - real(o["t"])))
            dropped["label"] = "intended"
            o["keypad_drop"] = dropped
    print("\n== Misses ==")
    for o in judged:
        if not o["result"].startswith("miss"):
            continue
        detail = ""
        if "dt" in o:
            detail = f" press {o['dt']:+.0f} ms, cursor {o['distance']:.0f} px"
        drop = o.get("keypad_drop")
        if drop:
            detail += (f"  <-- KEYPAD DROPPED a touch ({drop['reason']}, "
                       f"x {drop['x']:.2f} y {drop['y']:.2f} p {drop['pressure']:.2f} "
                       f"size {drop['size']:.0f})")
        print(f"  map {o['t'] / 1000:8.3f} s {o['kind']:7} {o['result']}{detail}")

    # Only touches between the first and last note: warm-up taps before the first note
    # aren't "extra" in any useful sense.
    first, last = real(judged[0]["t"]) - w50_real, real(judged[-1]["t"]) + w50_real
    in_run = [p for p in phone if first <= p["t"] - t0 <= last]
    labels = Counter((p["label"], "sent" if p["note"] >= 0 else "dropped") for p in in_run)
    print("\n== Keypad decisions vs intent (touches from the first to the last note) ==")
    print(f"intended & sent {labels[('intended', 'sent')]}   "
          f"intended but DROPPED {labels[('intended', 'dropped')]}   "
          f"extra but SENT {labels[('extra', 'sent')]}   "
          f"extra & dropped {labels[('extra', 'dropped')]}")
    print("(intended = the touch for a note; extra = no note within the 50 window, e.g. a "
          "middle finger, or presses during sliders/spinners)")

    print("\n== Per 15 s of map: timing and aim ==")
    end = int(max(o["t"] for o in judged) / 15000) + 1
    for s in range(end):
        sec = [o for o in judged if s * 15000 <= o["t"] < (s + 1) * 15000]
        hit = [o for o in sec if "dt" in o]
        if not sec:
            continue
        timing = np.median([abs(o["dt"]) for o in hit]) if hit else float("nan")
        aim = np.median([o["distance"] for o in hit]) if hit else float("nan")
        misses = sum(o["result"].startswith("miss") for o in sec)
        print(f"  {s * 15:4d}-{s * 15 + 15:4d} s: {len(sec):4d} notes  |timing| p50 "
              f"{timing:5.1f} ms  aim p50 {aim:5.1f} px  misses {misses}")

    if args.labels:
        with open(args.labels, "w", newline="") as f:
            out = csv.writer(f)
            out.writerow(["log_ms", "map_ms", "x", "y", "pressure", "size", "hold_ms",
                          "note", "reason", "label"])
            for p in in_run:
                out.writerow([f"{p['t'] - t0:.1f}", f"{to_map(p['t'] - t0):.1f}",
                              f"{p['x']:.4f}", f"{p['y']:.4f}", f"{p['pressure']:.4f}",
                              f"{p['size']:.1f}",
                              "" if p["hold"] is None else f"{p['hold']:.1f}",
                              p["note"], p["reason"], p["label"]])
        print(f"\nlabels written to {args.labels}")


if __name__ == "__main__":
    main()
