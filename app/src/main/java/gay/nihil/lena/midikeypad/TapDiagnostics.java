package gay.nihil.lena.midikeypad;

import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.os.Build;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.SystemClock;
import android.util.Log;
import android.view.MotionEvent;
import android.view.View;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileWriter;
import java.io.IOException;
import java.lang.reflect.Method;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Opt-in measurement of the tap → MIDI path. It records timings, rejection reasons
 * and a per-event CSV log, and draws a small readout plus rejected-tap markers.
 *
 * It only observes: it doesn't change which taps send notes or the order of work
 * in the touch listener. File writing happens on a background thread.
 */
final class TapDiagnostics {
    private static final String TAG = "TapDiagnostics";
    private static final int WINDOW = 200;
    private static final int MAX_MARKERS = 16;
    private static final long MARKER_LIFETIME_MS = 700;

    /** From the kernel input timestamp to the touch listener running. */
    final RollingStats inputDelay = new RollingStats(WINDOW);
    /** Listener entry → handler decision. */
    final RollingStats handle = new RollingStats(WINDOW);
    /** Duration of the performHapticFeedback call (not the motor's response time). */
    final RollingStats haptic = new RollingStats(WINDOW);
    /** Duration of MidiInputPort.send. */
    final RollingStats send = new RollingStats(WINDOW);
    /** Listener entry → note-on handed to MIDI (DOWN events that sent). */
    final RollingStats toMidi = new RollingStats(WINDOW);
    /** Kernel input timestamp → note-on handed to MIDI. */
    final RollingStats eventToMidi = new RollingStats(WINDOW);
    /** Interval between touch samples while a finger moves. */
    final RollingStats touchInterval = new RollingStats(WINDOW);

    private int presses;
    private int accepted;
    private int suppressed;
    private int rescued;
    private final Map<String, Integer> rejections = new LinkedHashMap<>();

    private final float[] markerX = new float[MAX_MARKERS];
    private final long[] markerTime = new long[MAX_MARKERS];
    private int nextMarker;

    private final Paint textPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint panelPaint = new Paint();
    private final Paint markerPaint = new Paint(Paint.ANTI_ALIAS_FLAG);

    private long lastMoveSampleNs = -1;
    private long seq;

    private final HandlerThread writerThread;
    private final Handler writer;
    private BufferedWriter out;
    private final File file;

    TapDiagnostics(File directory, String header) {
        textPaint.setColor(Color.WHITE);
        textPaint.setTypeface(android.graphics.Typeface.MONOSPACE);
        panelPaint.setColor(0xB0000000);
        markerPaint.setStyle(Paint.Style.FILL);

        writerThread = new HandlerThread("tap-log");
        writerThread.start();
        writer = new Handler(writerThread.getLooper());

        String name = String.format(Locale.US, "taps-%1$tY%1$tm%1$td-%1$tH%1$tM%1$tS.csv",
                System.currentTimeMillis());
        file = directory == null ? null : new File(directory, name);
        writer.post(() -> {
            if (file == null) {
                return;
            }
            try {
                //noinspection ResultOfMethodCallIgnored
                file.getParentFile().mkdirs();
                out = new BufferedWriter(new FileWriter(file));
                out.write(header);
                out.write("seq,action,pointerId,eventTimeNs,x,y,viewW,viewH,touchMajor,touchMinor,"
                        + "pressure,size,orientation,pointerCount,note,reason,midiSent,"
                        + "inputDelayUs,handleUs,hapticUs,sendUs,toMidiUs,state\n");
            } catch (IOException e) {
                Log.e(TAG, "Could not open tap log " + file, e);
                out = null;
            }
        });
    }

    File getFile() {
        return file;
    }

    // MotionEvent's nanosecond timestamps exist from API 34, but the app compiles against
    // SDK 33, so they are looked up once by reflection. Without them, times are whole ms.
    private static final Method EVENT_TIME_NANOS = findMethod("getEventTimeNanos");
    private static final Method HISTORICAL_EVENT_TIME_NANOS =
            findMethod("getHistoricalEventTimeNanos", int.class);

    private static Method findMethod(String name, Class<?>... parameters) {
        if (Build.VERSION.SDK_INT < 34) {
            return null;
        }
        try {
            return MotionEvent.class.getMethod(name, parameters);
        } catch (NoSuchMethodException e) {
            return null;
        }
    }

    static boolean hasNanosecondTimestamps() {
        return EVENT_TIME_NANOS != null;
    }

    static long eventTimeNanos(MotionEvent event) {
        if (EVENT_TIME_NANOS != null) {
            try {
                return (long) EVENT_TIME_NANOS.invoke(event);
            } catch (ReflectiveOperationException ignored) {
                // Fall through to millisecond resolution.
            }
        }
        return event.getEventTime() * 1_000_000L;
    }

    private static long historicalEventTimeNanos(MotionEvent event, int pos) {
        if (HISTORICAL_EVENT_TIME_NANOS != null) {
            try {
                return (long) HISTORICAL_EVENT_TIME_NANOS.invoke(event, pos);
            } catch (ReflectiveOperationException ignored) {
                // Fall through to millisecond resolution.
            }
        }
        return event.getHistoricalEventTime(pos) * 1_000_000L;
    }

    /** Call for every event before it is handled; samples touch report intervals from moves. */
    void onAnyEvent(MotionEvent event) {
        int action = event.getActionMasked();
        if (action != MotionEvent.ACTION_MOVE) {
            if (action == MotionEvent.ACTION_DOWN || action == MotionEvent.ACTION_UP
                    || action == MotionEvent.ACTION_CANCEL) {
                lastMoveSampleNs = -1;
            }
            return;
        }
        int history = event.getHistorySize();
        for (int h = 0; h <= history; h++) {
            long sampleNs;
            if (h < history) {
                sampleNs = historicalEventTimeNanos(event, h);
            } else {
                sampleNs = eventTimeNanos(event);
            }
            if (lastMoveSampleNs > 0 && sampleNs > lastMoveSampleNs) {
                touchInterval.add((sampleNs - lastMoveSampleNs) / 1000);
            }
            lastMoveSampleNs = sampleNs;
        }
    }

    /**
     * Record one DOWN/UP/CANCEL. Any timestamp that did not happen is 0.
     *
     * @param note MIDI note decided for a press, or -1 if dropped / not a press
     */
    void record(MotionEvent event, long entryNs, long handledNs,
                long hapticStartNs, long hapticEndNs, long sendStartNs, long sendEndNs,
                int note, String reason, boolean midiSent, String state) {
        int action = event.getActionMasked();
        int index = event.getActionIndex();
        long eventNs = eventTimeNanos(event);
        boolean press = action == MotionEvent.ACTION_DOWN
                || action == MotionEvent.ACTION_POINTER_DOWN;

        long inputUs = (entryNs - eventNs) / 1000;
        long handleUs = (handledNs - entryNs) / 1000;
        long hapticUs = hapticStartNs > 0 ? (hapticEndNs - hapticStartNs) / 1000 : -1;
        long sendUs = sendStartNs > 0 ? (sendEndNs - sendStartNs) / 1000 : -1;
        long toMidiUs = sendEndNs > 0 ? (sendEndNs - entryNs) / 1000 : -1;

        if (press) {
            presses++;
            inputDelay.add(inputUs);
            handle.add(handleUs);
            if (hapticUs >= 0) {
                haptic.add(hapticUs);
            }
            if (note >= 0) {
                accepted++;
                if ("rescued".equals(reason)) {
                    rescued++;
                }
                if (midiSent) {
                    send.add(sendUs);
                    toMidi.add(toMidiUs);
                    eventToMidi.add((sendEndNs - eventNs) / 1000);
                } else {
                    suppressed++;
                }
            } else {
                String key = reason == null ? "rejected" : reason;
                Integer previous = rejections.get(key);
                rejections.put(key, previous == null ? 1 : previous + 1);
                markerX[nextMarker] = event.getX(index);
                markerTime[nextMarker] = SystemClock.uptimeMillis();
                nextMarker = (nextMarker + 1) % MAX_MARKERS;
            }
        }

        if (file == null) {
            return;
        }
        final String line = String.format(Locale.US,
                "%d,%s,%d,%d,%.1f,%.1f,%d,%d,%.2f,%.2f,%.4f,%.4f,%.3f,%d,%d,%s,%b,%d,%d,%d,%d,%d,%s\n",
                seq++, MotionEvent.actionToString(action), event.getPointerId(index), eventNs,
                event.getX(index), event.getY(index), viewWidth, viewHeight,
                event.getTouchMajor(index), event.getTouchMinor(index),
                event.getPressure(index), event.getSize(index), event.getOrientation(index),
                event.getPointerCount(), note, reason == null ? "" : reason, midiSent,
                inputUs, handleUs, hapticUs, sendUs, toMidiUs, state);
        writeLine(line);
    }

    private int viewWidth;
    private int viewHeight;

    /** Size of the touch surface, written into every row so taps can be replayed as ratios. */
    void setViewSize(int width, int height) {
        viewWidth = width;
        viewHeight = height;
    }

    private void writeLine(String line) {
        writer.post(() -> {
            if (out == null) {
                return;
            }
            try {
                out.write(line);
            } catch (IOException e) {
                Log.e(TAG, "Tap log write failed", e);
            }
        });
    }

    void comment(String text) {
        writer.post(() -> {
            if (out == null) {
                return;
            }
            try {
                out.write("# " + text + "\n");
            } catch (IOException e) {
                Log.e(TAG, "Tap log write failed", e);
            }
        });
    }

    void flush() {
        final String summary = summaryLine();
        writer.post(() -> {
            if (out == null) {
                return;
            }
            try {
                out.write("# summary " + summary + "\n");
                out.flush();
            } catch (IOException e) {
                Log.e(TAG, "Tap log flush failed", e);
            }
        });
    }

    void close() {
        flush();
        writer.post(() -> {
            if (out != null) {
                try {
                    out.close();
                } catch (IOException e) {
                    Log.e(TAG, "Tap log close failed", e);
                }
                out = null;
            }
        });
        writerThread.quitSafely();
    }

    String summaryLine() {
        return String.format(Locale.US,
                "presses=%d accepted=%d rescued=%d suppressed=%d rejected=%s "
                        + "inputDelayUs(p50/p95)=%d/%d handleUs=%d/%d hapticUs=%d/%d "
                        + "sendUs=%d/%d toMidiUs=%d/%d eventToMidiUs=%d/%d touchIntervalUs=%d/%d",
                presses, accepted, rescued, suppressed, rejections,
                inputDelay.percentile(50), inputDelay.percentile(95),
                handle.percentile(50), handle.percentile(95),
                haptic.percentile(50), haptic.percentile(95),
                send.percentile(50), send.percentile(95),
                toMidi.percentile(50), toMidi.percentile(95),
                eventToMidi.percentile(50), eventToMidi.percentile(95),
                touchInterval.percentile(50), touchInterval.percentile(95));
    }

    private static final long READOUT_REFRESH_MS = 250;
    private long nextReadoutRefreshMs;

    /**
     * Redraws the readout at most four times a second, after a short delay, so the
     * diagnostics don't add a redraw to every tap.
     */
    void requestReadoutRefresh(View view) {
        long now = SystemClock.uptimeMillis();
        if (now >= nextReadoutRefreshMs) {
            nextReadoutRefreshMs = now + READOUT_REFRESH_MS;
            view.postInvalidateDelayed(READOUT_REFRESH_MS);
        }
    }

    /** Schedules the redraws that fade a rejected-tap marker out. */
    void scheduleMarkerFade(View view) {
        view.postInvalidateDelayed(MARKER_LIFETIME_MS / 2);
        view.postInvalidateDelayed(MARKER_LIFETIME_MS + 20);
    }

    void draw(Canvas canvas, int width, int height, float density) {
        long now = SystemClock.uptimeMillis();
        float markerHalf = 6f * density;
        for (int i = 0; i < MAX_MARKERS; i++) {
            long age = now - markerTime[i];
            if (markerTime[i] == 0 || age > MARKER_LIFETIME_MS) {
                continue;
            }
            int alpha = (int) (200 * (1f - age / (float) MARKER_LIFETIME_MS));
            markerPaint.setColor(Color.argb(alpha, 255, 40, 40));
            canvas.drawRect(markerX[i] - markerHalf, 0, markerX[i] + markerHalf, height,
                    markerPaint);
        }

        String[] lines = readoutLines();
        float textSize = 11f * density;
        textPaint.setTextSize(textSize);
        float lineHeight = textSize * 1.25f;
        float maxWidth = 0;
        for (String line : lines) {
            maxWidth = Math.max(maxWidth, textPaint.measureText(line));
        }
        float left = 8f * density;
        float top = 8f * density;
        canvas.drawRect(left - 4f * density, top - 2f * density,
                left + maxWidth + 4f * density, top + lineHeight * lines.length + 4f * density,
                panelPaint);
        for (int i = 0; i < lines.length; i++) {
            canvas.drawText(lines[i], left, top + lineHeight * (i + 0.85f), textPaint);
        }
    }

    private String[] readoutLines() {
        int rejected = presses - accepted;
        long interval = touchInterval.percentile(50);
        return new String[]{
                "DIAGNOSTICS  ms p50 / p95 (last " + WINDOW + ")",
                "kernel->app  " + ms(inputDelay),
                "app->MIDI    " + ms(toMidi) + "  (send " + ms(send) + ")",
                "kernel->MIDI " + ms(eventToMidi),
                "haptic call  " + ms(haptic),
                "touch rate   " + (interval > 0
                        ? String.format(Locale.US, "%.0f Hz (slide a finger)", 1e6 / interval)
                        : "slide a finger to measure"),
                String.format(Locale.US, "presses %d  sent %d  dup %d  dropped %d (%.1f%%)",
                        presses, accepted - suppressed, suppressed, rejected,
                        presses == 0 ? 0f : 100f * rejected / presses),
                (rescued > 0 ? "rescued by touch shape " + rescued + "  " : "")
                        + (rejections.isEmpty() ? "" : "dropped by " + rejections),
        };
    }

    private static String ms(RollingStats stats) {
        if (stats.count() == 0) {
            return "  -  /  -  ";
        }
        return String.format(Locale.US, "%5.2f / %5.2f",
                stats.percentile(50) / 1000.0, stats.percentile(95) / 1000.0);
    }
}
