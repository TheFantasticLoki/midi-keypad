package gay.nihil.lena.midikeypad;

import android.annotation.TargetApi;
import android.content.Context;
import android.os.Build;
import android.os.PerformanceHintManager;
import android.os.Process;

/**
 * Experimental: tells Android's performance-hint system (ADPF) that the main thread does
 * short, latency-critical work on each touch. The system may then keep that thread on a
 * faster core or at a higher clock, so a tap after an idle gap is handled sooner.
 */
@TargetApi(Build.VERSION_CODES.S)
final class TouchPerformanceHint {
    /**
     * Budget for handling one touch event. It is deliberately close to the measured work
     * (~0.3 ms typical): work far under budget tells the system it can lower clocks.
     */
    private static final long TARGET_NANOS = 500_000L;

    private final PerformanceHintManager.Session session;

    private TouchPerformanceHint(PerformanceHintManager.Session session) {
        this.session = session;
    }

    /** Returns null if the device doesn't support performance hints. */
    static TouchPerformanceHint create(Context context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) {
            return null;
        }
        PerformanceHintManager manager = context.getSystemService(PerformanceHintManager.class);
        if (manager == null || manager.getPreferredUpdateRateNanos() < 0) {
            return null;
        }
        PerformanceHintManager.Session session =
                manager.createHintSession(new int[]{Process.myTid()}, TARGET_NANOS);
        return session == null ? null : new TouchPerformanceHint(session);
    }

    void reportWork(long nanos) {
        session.reportActualWorkDuration(Math.max(1, nanos));
    }

    void close() {
        session.close();
    }
}
