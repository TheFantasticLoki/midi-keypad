package gay.nihil.lena.midikeypad;

import java.io.BufferedReader;
import java.io.FileReader;
import java.io.IOException;
import java.io.PrintStream;
import java.io.Reader;
import java.io.StringReader;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;

/**
 * Replays a tap log recorded with the Diagnostics option through MultiKeyMapping on the
 * PC, and summarizes drops, positions and latency.
 *
 * <pre>
 * tools/replay.sh taps-20261224-201500.csv                       # replay as recorded
 * tools/replay.sh taps-….csv customDeadzonePercent=4 maxShiftPercent=15   # what-if
 * </pre>
 *
 * Replaying with the recorded settings on unchanged code must reproduce the phone's
 * decisions exactly; the "agreement" line checks that. Changing the mapping code or a
 * setting then shows how the same real taps would have been treated.
 */
public final class TapLogReplay {
    static final class Row {
        String action;
        int pointerId;
        long eventTimeNs;
        float x;
        float y;
        int viewW;
        int viewH;
        float touchMajor;
        float pressure;
        int note;
        String reason;
        long inputDelayUs;
        long hapticUs;
        long sendUs;
        long toMidiUs;

        boolean isPress() {
            return action.equals("ACTION_DOWN") || action.startsWith("ACTION_POINTER_DOWN");
        }

        boolean isRelease() {
            return action.equals("ACTION_UP") || action.startsWith("ACTION_POINTER_UP");
        }
    }

    static final class Log {
        final Map<String, String> header = new LinkedHashMap<>();
        final List<Row> rows = new ArrayList<>();
    }

    static Log parse(Reader source) throws IOException {
        Log log = new Log();
        BufferedReader reader = new BufferedReader(source);
        String line;
        boolean sawColumns = false;
        while ((line = reader.readLine()) != null) {
            if (line.startsWith("# ")) {
                // Settings are "# key=value" with no space in the key; other comments are skipped.
                int eq = line.indexOf('=');
                if (eq > 2 && line.substring(2, eq).indexOf(' ') < 0) {
                    log.header.put(line.substring(2, eq), line.substring(eq + 1));
                }
                continue;
            }
            if (!sawColumns) {
                sawColumns = true; // column names
                continue;
            }
            String[] f = line.split(",", 23);
            if (f.length < 23) {
                continue;
            }
            Row r = new Row();
            r.action = f[1];
            r.pointerId = Integer.parseInt(f[2]);
            r.eventTimeNs = Long.parseLong(f[3]);
            r.x = Float.parseFloat(f[4]);
            r.y = Float.parseFloat(f[5]);
            r.viewW = Integer.parseInt(f[6]);
            r.viewH = Integer.parseInt(f[7]);
            r.touchMajor = Float.parseFloat(f[8]);
            r.pressure = Float.parseFloat(f[10]);
            r.note = Integer.parseInt(f[14]);
            r.reason = f[15];
            r.inputDelayUs = Long.parseLong(f[17]);
            r.hapticUs = Long.parseLong(f[19]);
            r.sendUs = Long.parseLong(f[20]);
            r.toMidiUs = Long.parseLong(f[21]);
            log.rows.add(r);
        }
        return log;
    }

    static int intSetting(Map<String, String> s, String key, int fallback) {
        String v = s.get(key);
        return v == null ? fallback : Integer.parseInt(v.trim());
    }

    static MultiKeyMapping buildMapping(Map<String, String> s) {
        int keyCount = intSetting(s, "customKeyCount", MultiKeyMapping.MIN_KEYS);
        int[] notes = new int[keyCount];
        String noteList = s.get("customNotes");
        String[] parts = noteList == null ? new String[0] : noteList.trim().split(" ");
        for (int i = 0; i < keyCount; i++) {
            notes[i] = i < parts.length ? Integer.parseInt(parts[i]) : 60 + i;
        }
        // Same defaults as KeypadActivity.
        MultiKeyMapping mapping = new MultiKeyMapping(notes,
                intSetting(s, "customDeadzonePercent", 8),
                intSetting(s, "historySize", 12),
                intSetting(s, "maxShiftPercent", 8),
                intSetting(s, "customLayout", MultiKeyMapping.ADAPTIVE_LANES),
                !"false".equals(s.get("screenContextEnabled")),
                intSetting(s, "targetWidthPercent", 40));
        mapping.setTouchFilter(intSetting(s, "touchFilterMode", TouchShapeFilter.OFF),
                intSetting(s, "touchFilterThreshold", 4));
        return mapping;
    }

    static void report(Log log, Map<String, String> overrides, PrintStream out) {
        Map<String, String> settings = new LinkedHashMap<>(log.header);
        settings.putAll(overrides);
        out.println("settings: " + settings);

        List<Row> presses = new ArrayList<>();
        for (Row r : log.rows) {
            if (r.isPress() && !"no_midi_port".equals(r.reason)) {
                presses.add(r);
            }
        }
        if (presses.isEmpty()) {
            out.println("no presses with an open MIDI port in this log");
            return;
        }
        long t0 = presses.get(0).eventTimeNs;

        // --- recorded decisions ---
        out.println();
        out.println("== As recorded on the phone ==");
        summarizeDecisions(presses, recordedNotes(presses), recordedReasons(presses), t0, out);

        // --- replay ---
        boolean master = intSetting(settings, "mode", 0) == KeypadModes.MASTER;
        if (master) {
            MultiKeyMapping mapping = buildMapping(settings);
            int[] notes = new int[presses.size()];
            String[] reasons = new String[presses.size()];
            int agree = 0;
            for (int i = 0; i < presses.size(); i++) {
                Row r = presses.get(i);
                Integer n = mapping.noteForTouch(r.x, r.y, r.viewW, r.viewH, r.pressure,
                        r.touchMajor, r.eventTimeNs / 1_000_000L);
                notes[i] = n == null ? -1 : n;
                String reason = mapping.getLastRejectReason();
                reasons[i] = reason == null ? "" : reason;
                if (notes[i] == r.note) {
                    agree++;
                }
            }
            out.println();
            out.println("== Replayed with " + (overrides.isEmpty()
                    ? "recorded settings" : "overrides " + overrides) + " ==");
            out.printf(Locale.US, "agreement with phone: %d/%d presses (%.1f%%)%s%n",
                    agree, presses.size(), 100.0 * agree / presses.size(),
                    overrides.isEmpty() && agree != presses.size()
                            ? "  <-- replay does not match the phone; results below are suspect"
                            : "");
            summarizeDecisions(presses, notes, reasons, t0, out);
        } else {
            out.println();
            out.println("(mode " + settings.get("mode") + " is a legacy mode; replay supports "
                    + "Master mode only, recorded stats above)");
        }

        // --- latency, from the recording ---
        out.println();
        out.println("== Latency (recorded, ms) ==   p50     p95     p99     max");
        latencyLine(out, "kernel->app", presses, r -> r.inputDelayUs);
        latencyLine(out, "app->MIDI", presses, r -> r.toMidiUs);
        latencyLine(out, "kernel->MIDI", presses,
                r -> r.toMidiUs < 0 ? -1 : r.inputDelayUs + r.toMidiUs);
        latencyLine(out, "MIDI send", presses, r -> r.sendUs);
        latencyLine(out, "haptic call", presses, r -> r.hapticUs);
        holdTimes(log, out);
    }

    private static int[] recordedNotes(List<Row> presses) {
        int[] notes = new int[presses.size()];
        for (int i = 0; i < notes.length; i++) {
            notes[i] = presses.get(i).note;
        }
        return notes;
    }

    private static String[] recordedReasons(List<Row> presses) {
        String[] reasons = new String[presses.size()];
        for (int i = 0; i < reasons.length; i++) {
            reasons[i] = presses.get(i).reason;
        }
        return reasons;
    }

    private static void summarizeDecisions(List<Row> presses, int[] notes, String[] reasons,
                                           long t0, PrintStream out) {
        int dropped = 0;
        int rescued = 0;
        Map<String, Integer> byReason = new TreeMap<>();
        Map<Integer, Integer> byNote = new TreeMap<>();
        int[] histAll = new int[50];
        int[] histDropped = new int[50];
        TreeMap<Long, int[]> perMinute = new TreeMap<>();
        List<Long> gapAccepted = new ArrayList<>();
        List<Long> gapDropped = new ArrayList<>();
        List<Float> majorAccepted = new ArrayList<>();
        List<Float> majorDropped = new ArrayList<>();
        long previousPressNs = -1;
        for (int i = 0; i < presses.size(); i++) {
            Row r = presses.get(i);
            boolean drop = notes[i] < 0;
            int bin = Math.max(0, Math.min(49, (int) (r.x / r.viewW * 50)));
            histAll[bin]++;
            long minute = (r.eventTimeNs - t0) / 60_000_000_000L;
            int[] m = perMinute.get(minute);
            if (m == null) {
                m = new int[2];
                perMinute.put(minute, m);
            }
            m[0]++;
            long gapMs = previousPressNs < 0 ? -1 : (r.eventTimeNs - previousPressNs) / 1_000_000L;
            previousPressNs = r.eventTimeNs;
            if (drop) {
                dropped++;
                histDropped[bin]++;
                m[1]++;
                String reason = reasons[i] == null || reasons[i].isEmpty() ? "rejected" : reasons[i];
                byReason.merge(reason, 1, Integer::sum);
                if (gapMs >= 0) {
                    gapDropped.add(gapMs);
                }
                majorDropped.add(r.touchMajor);
            } else {
                byNote.merge(notes[i], 1, Integer::sum);
                if ("rescued".equals(reasons[i])) {
                    rescued++;
                }
                if (gapMs >= 0) {
                    gapAccepted.add(gapMs);
                }
                majorAccepted.add(r.touchMajor);
            }
        }
        out.printf(Locale.US, "presses %d  sent %d  dropped %d (%.2f%%)  by reason %s%n",
                presses.size(), presses.size() - dropped, dropped,
                100.0 * dropped / presses.size(), byReason);
        out.println("notes sent: " + byNote
                + (rescued > 0 ? "  (" + rescued + " rescued by touch shape)" : ""));
        StringBuilder minutes = new StringBuilder("dropped per minute:");
        for (Map.Entry<Long, int[]> e : perMinute.entrySet()) {
            minutes.append(String.format(Locale.US, " %d:%d/%d", e.getKey(),
                    e.getValue()[1], e.getValue()[0]));
        }
        out.println(minutes);
        out.println("ms since previous press, p50/p95: sent " + p50p95(gapAccepted)
                + "  dropped " + p50p95f(gapDropped));
        out.println("touchMajor px, p50/p95:            sent " + p50p95f(majorAccepted)
                + "  dropped " + p50p95f(majorDropped));
        out.println("tap position across the screen (2% bins, # = sent, x = dropped):");
        int max = 1;
        for (int c : histAll) {
            max = Math.max(max, c);
        }
        for (int row = 8; row >= 1; row--) {
            StringBuilder sb = new StringBuilder("  |");
            for (int b = 0; b < 50; b++) {
                double level = (row - 0.5) * max / 8.0;
                sb.append(histDropped[b] >= level ? 'x' : histAll[b] >= level ? '#' : ' ');
            }
            out.println(sb.append('|'));
        }
        out.println("  0%                      50%                     100%");
    }

    private interface Field {
        long get(Row r);
    }

    private static void latencyLine(PrintStream out, String name, List<Row> rows, Field f) {
        List<Long> values = new ArrayList<>();
        for (Row r : rows) {
            long v = f.get(r);
            if (v >= 0) {
                values.add(v);
            }
        }
        if (values.isEmpty()) {
            out.printf(Locale.US, "%-14s  (none)%n", name);
            return;
        }
        long[] sorted = sortedArray(values);
        out.printf(Locale.US, "%-14s %7.2f %7.2f %7.2f %7.2f   (n=%d)%n", name,
                pct(sorted, 50) / 1000.0, pct(sorted, 95) / 1000.0, pct(sorted, 99) / 1000.0,
                sorted[sorted.length - 1] / 1000.0, sorted.length);
    }

    private static void holdTimes(Log log, PrintStream out) {
        Map<Integer, Long> downAt = new HashMap<>();
        List<Long> holds = new ArrayList<>();
        for (Row r : log.rows) {
            if (r.isPress()) {
                downAt.put(r.pointerId, r.eventTimeNs);
            } else if (r.isRelease()) {
                Long t = downAt.remove(r.pointerId);
                if (t != null) {
                    holds.add((r.eventTimeNs - t) / 1000);
                }
            }
        }
        if (!holds.isEmpty()) {
            long[] sorted = sortedArray(holds);
            out.printf(Locale.US, "%-14s %7.2f %7.2f %7.2f %7.2f   (n=%d, finger down->up)%n",
                    "hold time", pct(sorted, 50) / 1000.0, pct(sorted, 95) / 1000.0,
                    pct(sorted, 99) / 1000.0, sorted[sorted.length - 1] / 1000.0,
                    sorted.length);
        }
    }

    private static String p50p95(List<Long> values) {
        if (values.isEmpty()) {
            return "-";
        }
        long[] s = sortedArray(values);
        return pct(s, 50) + "/" + pct(s, 95);
    }

    private static <T extends Number> String p50p95f(List<T> values) {
        if (values.isEmpty()) {
            return "-";
        }
        double[] s = new double[values.size()];
        for (int i = 0; i < s.length; i++) {
            s[i] = values.get(i).doubleValue();
        }
        Arrays.sort(s);
        return String.format(Locale.US, "%.0f/%.0f",
                s[Math.max(0, (int) Math.ceil(0.5 * s.length) - 1)],
                s[Math.max(0, (int) Math.ceil(0.95 * s.length) - 1)]);
    }

    private static long[] sortedArray(List<Long> values) {
        long[] s = new long[values.size()];
        for (int i = 0; i < s.length; i++) {
            s[i] = values.get(i);
        }
        Arrays.sort(s);
        return s;
    }

    private static long pct(long[] sorted, double p) {
        int rank = (int) Math.ceil(p / 100.0 * sorted.length) - 1;
        return sorted[Math.max(0, Math.min(sorted.length - 1, rank))];
    }

    public static void main(String[] args) throws IOException {
        if (args.length == 0) {
            System.err.println("usage: TapLogReplay <tap log .csv> [setting=value ...]");
            System.exit(2);
        }
        Map<String, String> overrides = new LinkedHashMap<>();
        for (int i = 1; i < args.length; i++) {
            int eq = args[i].indexOf('=');
            if (eq <= 0) {
                System.err.println("bad override (want key=value): " + args[i]);
                System.exit(2);
            }
            overrides.put(args[i].substring(0, eq), args[i].substring(eq + 1));
        }
        try (FileReader reader = new FileReader(args[0])) {
            report(parse(reader), overrides, System.out);
        }
    }

    /** For tests: replay a log held in a string. */
    static String reportToString(String logText, Map<String, String> overrides)
            throws IOException {
        java.io.ByteArrayOutputStream bytes = new java.io.ByteArrayOutputStream();
        report(parse(new StringReader(logText)), overrides, new PrintStream(bytes, true));
        return bytes.toString();
    }
}
