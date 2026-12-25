package gay.nihil.lena.midikeypad;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

import java.util.Collections;
import java.util.Locale;
import java.util.Random;

public class DiagnosticsTest {
    @Test
    public void rollingStatsReportsNearestRankPercentiles() {
        RollingStats stats = new RollingStats(100);
        assertEquals(-1, stats.percentile(50));
        for (int i = 1; i <= 100; i++) {
            stats.add(i);
        }
        assertEquals(50, stats.percentile(50));
        assertEquals(95, stats.percentile(95));
        assertEquals(100, stats.percentile(100));
    }

    @Test
    public void rollingStatsKeepsOnlyTheNewestWindow() {
        RollingStats stats = new RollingStats(4);
        for (int i = 1; i <= 10; i++) {
            stats.add(i * 10);
        }
        assertEquals(4, stats.count());
        assertEquals(10, stats.total());
        assertEquals(70, stats.percentile(0));
        assertEquals(100, stats.percentile(100));
    }

    @Test
    public void mappingReportsWhyTapsAreDropped() {
        MultiKeyMapping mapping = new MultiKeyMapping(new int[]{60, 61}, 8, 12, 8,
                MultiKeyMapping.STATIC_LANES, false, 40);
        assertEquals(Integer.valueOf(60), mapping.noteForTap(100, 1000));
        assertEquals(null, mapping.getLastRejectReason());
        assertEquals(null, mapping.noteForTap(500, 1000));
        assertEquals("deadzone", mapping.getLastRejectReason());
    }

    /** A log written in the phone's format must replay to the same decisions. */
    @Test
    public void replayReproducesRecordedDecisions() throws Exception {
        int width = 2400;
        MultiKeyMapping phone = new MultiKeyMapping(new int[]{60, 61}, 8, 12, 8,
                MultiKeyMapping.ADAPTIVE_LANES, true, 40);
        StringBuilder log = new StringBuilder()
                .append("# midi-keypad tap log v1\n")
                .append("# device=Test Phone sdk=37\n")
                .append("# mode=0\n# customKeyCount=2\n# customDeadzonePercent=8\n")
                .append("# historySize=12\n# maxShiftPercent=8\n# customLayout=1\n")
                .append("# screenContextEnabled=true\n# targetWidthPercent=40\n")
                .append("# customNotes=60 61\n")
                .append("seq,action,pointerId,eventTimeNs,x,y,viewW,viewH,touchMajor,"
                        + "touchMinor,pressure,size,orientation,pointerCount,note,reason,"
                        + "midiSent,inputDelayUs,handleUs,hapticUs,sendUs,toMidiUs,state\n");
        Random random = new Random(7);
        int dropped = 0;
        long t = 1_000_000_000L;
        for (int i = 0; i < 400; i++) {
            boolean left = (i & 1) == 0;
            float x = (float) ((left ? 0.32 : 0.68) + random.nextGaussian() * 0.06) * width;
            x = Math.max(0, Math.min(width - 1, x));
            Integer note = phone.noteForTap(x, width, t / 1_000_000L);
            if (note == null) {
                dropped++;
            }
            String reason = note == null ? phone.getLastRejectReason() : "";
            log.append(String.format(Locale.US,
                    "%d,ACTION_DOWN,0,%d,%.1f,500.0,%d,1080,40.00,30.00,0.5000,0.1000,0.000,1,"
                            + "%d,%s,%b,1500,40,300,%d,%d,%s\n",
                    2 * i, t, x, width, note == null ? -1 : note, reason, note != null,
                    note == null ? -1 : 80, note == null ? -1 : 420, phone.describeState()));
            log.append(String.format(Locale.US,
                    "%d,ACTION_UP,0,%d,%.1f,500.0,%d,1080,40.00,30.00,0.5000,0.1000,0.000,1,"
                            + "-1,,false,1500,20,-1,-1,-1,\n",
                    2 * i + 1, t + 60_000_000L, x, width));
            t += 150_000_000L;
        }

        String report = TapLogReplay.reportToString(log.toString(), Collections.emptyMap());

        assertTrue(report, report.contains("agreement with phone: 400/400 presses (100.0%)"));
        assertTrue("simulation should include some drops", dropped > 0);
        assertTrue(report, report.contains("dropped " + dropped + " "));
    }
}
