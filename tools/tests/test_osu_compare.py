"""Tests for tools/osu_compare.py on a synthetic run where the right answers are known.

The scripted run: 80 circles at irregular gaps, played at HalfTime (0.75x). The phone's
clock is offset from the map's. Planted events:
  note 30  the keypad dropped the touch (deadzone), so osu! saw no press
  note 45  pressed on time but the cursor was 80 px off (aim miss)
  note 60  the phone sent it but osu! never registered it (lost in delivery)
  10 notes a middle-finger touch 25 ms after the real press, dropped (extra)
  1 press  an extra press the keypad sent between two notes far from both
"""
import csv
import datetime
import hashlib
import io
import lzma
import os
import sys
import random
import struct
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import load_tool, read, run_cli

try:
    import numpy  # noqa: F401
    osu = load_tool("osu_compare")
except (ImportError, SystemExit):
    osu = None

UTC = datetime.timezone.utc
RATE, PHONE_OFFSET = 0.75, 7000.0
OD, CS = 8.0, 4.0
POSITIONS = [(100.0, 100.0), (300.0, 200.0)]
DROPPED_NOTE, AIM_MISS_NOTE, LOST_NOTE, EXTRA_SENT_AFTER = 30, 45, 60, 70
EXTRA_DROPPED = [5, 12, 18, 25, 38, 50, 55, 66, 74, 78]


def uleb(n):
    out = bytearray()
    while True:
        c, n = n & 0x7F, n >> 7
        out.append(c | (0x80 if n else 0))
        if not n:
            return bytes(out)


def osr_string(text):
    b = text.encode()
    return b"\x0b" + uleb(len(b)) + b


def write_osr(path, frames, md5, mods=256, mode=0, counts=(77, 0, 0, 3), combo=40,
              saved=datetime.datetime(2026, 12, 25, 6, 0, tzinfo=UTC)):
    """frames: [(absolute map ms, x, y, keys)]; written as deltas plus a seed frame."""
    parts, previous = [], 0
    for t, x, y, z in frames:
        parts.append(f"{int(t - previous)}|{x}|{y}|{z}")
        previous = int(t)
    parts.append("-12345|0|0|1234")
    data = lzma.compress(",".join(parts).encode(), format=lzma.FORMAT_ALONE)
    ticks = (saved.replace(tzinfo=None) - datetime.datetime(1, 1, 1)) \
        // datetime.timedelta(microseconds=1) * 10
    c300, c100, c50, miss = counts
    blob = (struct.pack("<bi", mode, 30000019) + osr_string(md5) + osr_string("Tester")
            + osr_string("replayhash")
            + struct.pack("<6hihbi", c300, c100, c50, 0, 0, miss, 123456, combo, 0, mods)
            + osr_string("") + struct.pack("<qi", ticks, len(data)) + data
            + struct.pack("<q", 0))
    with open(path, "wb") as f:
        f.write(blob)


def map_text(notes, extra_objects=""):
    lines = ["osu file format v14", "", "[General]", "Mode: 0", "", "[Difficulty]",
             "HPDrainRate:5", f"CircleSize:{CS}", f"OverallDifficulty:{OD}",
             "ApproachRate:9", "SliderMultiplier:1.4", "SliderTickRate:1", "",
             "[HitObjects]"]
    for i, t in enumerate(notes):
        x, y = POSITIONS[i % 2]
        lines.append(f"{int(x)},{int(y)},{t},1,0,0:0:0:0:")
    return "\n".join(lines) + "\n" + extra_objects


def phone_rows(presses):
    """presses: [(phone ms, note or -1, reason, x fraction, pointer)] -> CSV text."""
    header = ["# midi-keypad tap log v1", "# device=Test sdk=37", "# customNotes=60 61",
              "seq,action,pointerId,eventTimeNs,x,y,viewW,viewH,touchMajor,touchMinor,"
              "pressure,size,orientation,pointerCount,note,reason,midiSent,inputDelayUs,"
              "handleUs,hapticUs,sendUs,toMidiUs,state"]
    events = []
    for t, note, reason, xf, pointer in presses:
        middle = note < 0
        events.append((t, "down", note, reason, xf, pointer, middle))
        events.append((t + (40 if middle else 90), "up", -1, "", xf, pointer, middle))
    events.sort(key=lambda e: e[0])
    rows, held = [], set()
    for seq, (t, kind, note, reason, xf, pointer, middle) in enumerate(events):
        if kind == "down":
            action = "ACTION_DOWN" if not held else f"ACTION_POINTER_DOWN({len(held)})"
            held.add(pointer)
        else:
            held.discard(pointer)
            action = "ACTION_UP" if not held else "ACTION_POINTER_UP(0)"
        y, p, size = (400.0, 0.3, 100.0) if middle else (560.0, 0.7, 150.0)
        rows.append(f"{seq},{action},{pointer},{int(1e12 + t * 1e6)},{xf * 2000:.1f},{y},2000,"
                    f"960,{size},{size * 0.8},{p},0.06,0.0,1,{note},{reason},"
                    f"{str(note >= 0).lower()},5000,40,300,100,500,")
    return "\n".join(header + rows) + "\n"


def scripted_run():
    rnd = random.Random(42)
    notes, t = [], 1000
    for i in range(80):
        notes.append(t)
        t += 420 if i == EXTRA_SENT_AFTER else rnd.randint(180, 400)
    real = lambda m: PHONE_OFFSET + m / RATE
    frames, phone = [], [(0.0, 60, "", 0.25, 0), (300.0, 61, "", 0.75, 0),
                         (600.0, 60, "", 0.25, 0)]  # warm-up taps before the map
    for i, t in enumerate(notes):
        jitter = rnd.uniform(-8, 8)
        x, y = POSITIONS[i % 2]
        key = 5 if i % 2 == 0 else 10
        note = 60 if i % 2 == 0 else 61
        press = t + jitter
        if i == DROPPED_NOTE:
            phone.append((real(press), -1, "deadzone", 0.5, 0))
        else:
            phone.append((real(press), note, "", 0.25 if note == 60 else 0.75, 0))
            if i != LOST_NOTE:
                if i == AIM_MISS_NOTE:
                    x += 80
                frames += [(press - 4, x, y, 0), (press, x, y, key), (press + 50, x, y, 0)]
        if i in EXTRA_DROPPED:
            phone.append((real(press + 25), -1, "deadzone", 0.5, 1))
        if i == EXTRA_SENT_AFTER:
            mid = t + 210
            phone.append((real(mid), 61, "", 0.75, 0))
            frames += [(mid - 4, 500, 350, 0), (mid, 500, 350, 10), (mid + 50, 500, 350, 0)]
    frames.sort()
    return notes, frames, phone


@unittest.skipIf(osu is None, "osu_compare.py needs numpy")
class Formats(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def path(self, name):
        return os.path.join(self.tmp.name, name)

    def test_replay_round_trip(self):
        frames = [(-50, 0, 0, 0), (100, 10.5, 20.25, 5), (150, 11, 21, 0), (400, 12, 22, 10)]
        saved = datetime.datetime(2026, 12, 25, 6, 14, 3, tzinfo=UTC)
        write_osr(self.path("r.osr"), frames, "abc123", mods=64, counts=(1, 2, 3, 4),
                  combo=9, saved=saved)
        r = osu.parse_replay(self.path("r.osr"))
        self.assertEqual((r["mode"], r["md5"], r["player"], r["mods"], r["combo"]),
                         (0, "abc123", "Tester", 64, 9))
        self.assertEqual(r["counts"], dict(c300=1, c100=2, c50=3, miss=4))
        self.assertEqual(r["frames"], [(t, float(x), float(y), z) for t, x, y, z in frames])
        self.assertEqual(r["saved_utc"], saved)

    def test_long_strings_use_multi_byte_lengths(self):
        self.assertEqual(osu._uleb(uleb(300), 0), (300, 2))
        write_osr(self.path("r.osr"), [(0, 0, 0, 0)], "x" * 200)
        self.assertEqual(osu.parse_replay(self.path("r.osr"))["md5"], "x" * 200)

    def test_press_edges_count_each_key_down_once(self):
        frames = [(0, 1, 1, 0), (10, 2, 2, 5), (20, 3, 3, 5),   # K1 held over two frames
                  (30, 4, 4, 15),                                # K2 added while K1 held
                  (40, 5, 5, 10), (50, 6, 6, 0), (60, 7, 7, 1)]  # K1 released; M1 pressed
        self.assertEqual(osu.press_edges(frames), [(10, 2, 2), (30, 4, 4), (60, 7, 7)])

    def test_map_parsing_and_object_kinds(self):
        extra = "256,192,5000,12,0,6000,0:0:0:0:\n50,60,7000,2,0,B|100:100,1,100\n"
        with open(self.path("m.osu"), "w", encoding="utf-8-sig") as f:  # with a BOM
            f.write(map_text([1000, 2000], extra))
        difficulty, objects = osu.parse_map(self.path("m.osu"))
        self.assertEqual((difficulty["OverallDifficulty"], difficulty["CircleSize"]), (OD, CS))
        self.assertEqual([o["kind"] for o in objects], ["circle", "circle", "spinner", "slider"])
        self.assertEqual(objects[1]["t"], 2000)

    def test_finds_map_by_md5_in_lazer_file_store(self):
        text = map_text([1000]).encode("utf-8-sig")
        store = self.path("osu/files/ab")
        os.makedirs(store)
        for name, data in (("abcd", text), ("other", b"osu file format v14\nnope"),
                           ("image", b"\x89PNG....")):
            with open(os.path.join(store, name), "wb") as f:
                f.write(data)
        md5 = hashlib.md5(text).hexdigest()
        self.assertEqual(osu.find_map(md5, self.path("osu")), os.path.join(store, "abcd"))

    def test_picks_newest_tap_log_started_before_the_replay(self):
        local = datetime.datetime(2026, 12, 25, 0, 14).astimezone()
        for name in ("taps-20261224-230000.csv", "taps-20261225-000825.csv",
                     "taps-20261225-003000.csv", "notes.csv"):
            open(self.path(name), "w").close()
        self.assertEqual(osu.pick_tap_log(local.astimezone(UTC), self.tmp.name),
                         self.path("taps-20261225-000825.csv"))

    def test_tap_log_presses_and_hold_times(self):
        with open(self.path("t.csv"), "w") as f:
            f.write(phone_rows([(0, 60, "", 0.25, 0), (20, -1, "deadzone", 0.5, 1)]))
        presses = osu.parse_tap_log(self.path("t.csv"))
        self.assertEqual([(p["note"], p["reason"]) for p in presses],
                         [(60, ""), (-1, "deadzone")])
        self.assertAlmostEqual(presses[0]["x"], 0.25)
        self.assertAlmostEqual(presses[0]["hold"], 90)
        self.assertAlmostEqual(presses[1]["hold"], 40)


@unittest.skipIf(osu is None, "osu_compare.py needs numpy")
class Judgement(unittest.TestCase):
    def judge(self, presses, objects):
        objs = [dict(t=t, x=x, y=y, kind="circle") for t, x, y in objects]
        return osu.judge(objs, presses, OD, CS)

    def test_windows_follow_overall_difficulty(self):
        _, w = self.judge([], [])
        self.assertEqual((w["w300"], w["w100"], w["w50"]), (32, 76, 120))
        self.assertAlmostEqual(w["radius"], 54.4 - 4.48 * CS)

    def test_timing_grades(self):
        objects = [(1000 * i, 100, 100) for i in range(1, 6)]
        presses = [(1000 + 32, 100, 100, ), (2000 - 33, 100, 100), (3000 + 76, 100, 100),
                   (4000 + 119, 100, 100), (5000 - 300, 100, 100)]
        judged, _ = self.judge(presses, objects)
        self.assertEqual([o["result"] for o in judged],
                         ["300", "100", "100", "50", "miss: pressed too early"])

    def test_aim_and_no_press(self):
        judged, _ = self.judge([(1000, 160, 100)], [(1000, 100, 100), (2000, 100, 100)])
        self.assertEqual([o["result"] for o in judged], ["miss: aim", "miss: no press"])
        self.assertEqual(judged[0]["distance"], 60)

    def test_notelock_blocks_a_press_meant_for_the_next_note(self):
        # The first note is still unjudged when the press lands on the second one.
        judged, _ = self.judge([(1100, 300, 100)], [(1000, 100, 100), (1150, 300, 100)])
        self.assertEqual([o["result"] for o in judged], ["miss: aim",
                                                         "miss: blocked by an earlier note"])

    def test_spinners_are_not_judged(self):
        objs = [dict(t=1000, x=0, y=0, kind="spinner")]
        judged, _ = osu.judge(objs, [], OD, CS)
        self.assertEqual(judged, [])


@unittest.skipIf(osu is None, "osu_compare.py needs numpy")
class Alignment(unittest.TestCase):
    def test_recovers_speed_and_offset(self):
        notes, frames, phone = scripted_run()
        edges = [e[0] for e in osu.press_edges(frames)]
        sent = sorted(t for t, note, *_ in phone if note >= 0)
        rate, offset = osu.align(edges, sent, osu.candidate_rates(osu.MOD_HT, None))
        self.assertAlmostEqual(rate, RATE, places=3)
        self.assertAlmostEqual(offset, PHONE_OFFSET, delta=2)

    def test_candidate_rates_by_mod(self):
        self.assertEqual(osu.candidate_rates(0, None), [1.0])
        self.assertEqual(osu.candidate_rates(osu.MOD_HT, 0.9), [0.9])
        self.assertTrue(all(r < 1 for r in osu.candidate_rates(osu.MOD_HT, None)))
        self.assertTrue(all(r > 1 for r in osu.candidate_rates(osu.MOD_DT, None)))
        self.assertIn(1.5, osu.candidate_rates(osu.MOD_NC, None))


@unittest.skipIf(osu is None, "osu_compare.py needs numpy")
class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        notes, frames, phone = scripted_run()
        cls.notes = notes
        d = cls.tmp.name
        with open(os.path.join(d, "map.osu"), "w") as f:
            f.write(map_text(notes))
        write_osr(os.path.join(d, "run.osr"), frames, "unused")
        with open(os.path.join(d, "taps.csv"), "w") as f:
            f.write(phone_rows(phone))
        cls.labels = os.path.join(d, "labels.csv")
        cls.code, cls.out, cls.err = run_cli(
            osu, os.path.join(d, "run.osr"), "--log", os.path.join(d, "taps.csv"),
            "--map", os.path.join(d, "map.osu"), "--labels", cls.labels)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.assertEqual(self.code, 0, self.err)

    def section(self, title):
        return self.out.split(f"== {title}")[1].split("\n== ")[0]

    def test_alignment_line(self):
        self.assertIn("aligned: speed 0.7500x", self.out)

    def test_delivery_finds_the_one_lost_note(self):
        delivery = self.section("Delivery")
        self.assertIn("presses matching a phone note within 15 ms: 79/79", delivery)
        self.assertIn("with no osu! press: 1/", delivery)
        lost = [float(l.split()[1]) * 1000 for l in delivery.splitlines() if "note 6" in l]
        self.assertEqual(len(lost), 1)
        self.assertAlmostEqual(lost[0], self.notes[LOST_NOTE], delta=10)  # press jitter

    def test_misses_and_their_causes(self):
        misses = [l for l in self.section("Misses").splitlines() if "miss" in l]
        self.assertEqual(len(misses), 3, misses)
        by_time = {round(float(l.split()[1]) * 1000): l for l in misses}
        self.assertIn("miss: no press", by_time[self.notes[DROPPED_NOTE]])
        self.assertIn("KEYPAD DROPPED a touch (deadzone", by_time[self.notes[DROPPED_NOTE]])
        self.assertIn("miss: aim", by_time[self.notes[AIM_MISS_NOTE]])
        self.assertIn("cursor 80 px", by_time[self.notes[AIM_MISS_NOTE]])
        self.assertIn("miss: no press", by_time[self.notes[LOST_NOTE]])
        self.assertNotIn("KEYPAD", by_time[self.notes[LOST_NOTE]])

    def test_simulated_counts(self):
        self.assertIn("simulated 77x300 0x100 0x50 3 misses", self.out)

    def test_intent_counts(self):
        self.assertIn("intended & sent 79   intended but DROPPED 1   extra but SENT 1   "
                      "extra & dropped 10", self.out)

    def test_labels_file(self):
        rows = list(csv.DictReader(io.StringIO(read(self.labels))))
        self.assertEqual(len(rows), 91, "warm-up taps before the first note are left out")
        dropped_intended = [r for r in rows if r["label"] == "intended" and r["note"] == "-1"]
        self.assertEqual(len(dropped_intended), 1)
        self.assertAlmostEqual(float(dropped_intended[0]["map_ms"]),
                               self.notes[DROPPED_NOTE], delta=10)
        self.assertTrue(all(float(r["pressure"]) < 0.5 for r in rows
                            if r["label"] == "extra" and r["note"] == "-1"))


@unittest.skipIf(osu is None, "osu_compare.py needs numpy")
class Errors(unittest.TestCase):
    def test_non_standard_mode_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            write_osr(os.path.join(d, "taiko.osr"), [(0, 0, 0, 0)], "x", mode=1)
            code, _, err = run_cli(osu, os.path.join(d, "taiko.osr"), "--log", "x", "--map", "y")
        self.assertNotEqual(code, 0)

    def test_missing_map_store_says_what_to_pass(self):
        with tempfile.TemporaryDirectory() as d:
            write_osr(os.path.join(d, "r.osr"), [(0, 0, 0, 5)], "md5")
            with open(os.path.join(d, "t.csv"), "w") as f:
                f.write(phone_rows([(0, 60, "", 0.25, 0)]))
            code, _, _ = run_cli(osu, os.path.join(d, "r.osr"), "--log",
                                 os.path.join(d, "t.csv"), "--osu-dir", d)
        self.assertNotEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
