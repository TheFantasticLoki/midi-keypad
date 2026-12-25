package gay.nihil.lena.midikeypad;

import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

import java.util.Collections;
import java.util.Locale;
import java.util.Random;

/**
 * The replay harness must make exactly the phone's decisions when nothing changed. These
 * logs go through the same path as the phone (noteForTouch, with the touch-shape filter),
 * using values already rounded the way the log writes them.
 */
public class TapLogReplayTest {
    private static final int WIDTH = 2000, HEIGHT = 960;

    private static final class Simulated {
        String log;
        int rescued, blocked, dropped;
    }

    private static float round(double value, double scale) {
        return Math.round(value * scale) / (float) scale;
    }

    /** A session like the recorded ones: ring/index taps on the keys, middle taps in between. */
    private static Simulated simulate(int filterMode, long seed) {
        MultiKeyMapping phone = new MultiKeyMapping(new int[]{60, 61}, 10, 6, 45,
                MultiKeyMapping.ADAPTIVE_LANES, true, 7);
        phone.setTouchFilter(filterMode, 4);
        StringBuilder log = new StringBuilder()
                .append("# midi-keypad tap log v1\n# device=Test Phone sdk=37\n# mode=0\n")
                .append("# customKeyCount=2\n# customDeadzonePercent=10\n# historySize=6\n")
                .append("# maxShiftPercent=45\n# customLayout=1\n# screenContextEnabled=true\n")
                .append("# targetWidthPercent=7\n# touchFilterMode=").append(filterMode)
                .append("\n# touchFilterThreshold=4\n# customNotes=60 61\n")
                .append("seq,action,pointerId,eventTimeNs,x,y,viewW,viewH,touchMajor,"
                        + "touchMinor,pressure,size,orientation,pointerCount,note,reason,"
                        + "midiSent,inputDelayUs,handleUs,hapticUs,sendUs,toMidiUs,state\n");
        Random random = new Random(seed);
        long t = 1_000_000_000L;
        int seq = 0;
        Simulated result = new Simulated();
        for (int i = 0; i < 600; i++) {
            boolean middle = random.nextDouble() < 0.3;
            boolean left = (i & 1) == 0;
            double xf = middle ? 0.5 + random.nextGaussian() * 0.05
                    : (left ? 0.3 : 0.7) + random.nextGaussian() * 0.08;
            float x = round(Math.max(0, Math.min(WIDTH - 1, xf * WIDTH)), 10);
            float y = round((middle ? 0.43 : 0.57) * HEIGHT + random.nextGaussian() * 30, 10);
            float pressure = round(Math.max(0.05, Math.min(1,
                    (middle ? 0.35 : 0.72) + random.nextGaussian() * 0.1)), 10000);
            float major = round((middle ? 0.10 : 0.15) * HEIGHT + random.nextGaussian() * 12, 100);
            Integer note = phone.noteForTouch(x, y, WIDTH, HEIGHT, pressure, major, t / 1_000_000L);
            String reason = phone.getLastRejectReason();
            if ("rescued".equals(reason)) {
                result.rescued++;
            } else if ("touch_shape".equals(reason)) {
                result.blocked++;
            }
            if (note == null) {
                result.dropped++;
            }
            log.append(String.format(Locale.US,
                    "%d,ACTION_DOWN,0,%d,%.1f,%.1f,%d,%d,%.2f,%.2f,%.4f,0.0600,0.000,1,"
                            + "%d,%s,%b,5000,40,300,%d,%d,%s\n",
                    seq++, t, x, y, WIDTH, HEIGHT, major, major * 0.8f, pressure,
                    note == null ? -1 : note, reason == null ? "" : reason, note != null,
                    note == null ? -1 : 80, note == null ? -1 : 420, phone.describeState()));
            log.append(String.format(Locale.US,
                    "%d,ACTION_UP,0,%d,%.1f,%.1f,%d,%d,%.2f,%.2f,%.4f,0.0600,0.000,1,"
                            + "-1,,false,3000,20,-1,-1,-1,\n",
                    seq++, t + 60_000_000L, x, y, WIDTH, HEIGHT, major, major * 0.8f, pressure));
            t += (40 + random.nextInt(160)) * 1_000_000L;
        }
        result.log = log.toString();
        return result;
    }

    @Test
    public void replayMatchesThePhoneWithTheTouchFilterOn() throws Exception {
        Simulated session = simulate(TouchShapeFilter.RESCUE_AND_BLOCK, 11);
        assertTrue("the session should exercise rescues", session.rescued > 0);
        assertTrue("the session should exercise blocks", session.blocked > 0);
        String report = TapLogReplay.reportToString(session.log, Collections.emptyMap());
        assertTrue(report, report.contains("agreement with phone: 600/600 presses (100.0%)"));
        assertFalse(report, report.contains("suspect"));
    }

    @Test
    public void replayMatchesThePhoneWithRescueOnly() throws Exception {
        Simulated session = simulate(TouchShapeFilter.RESCUE, 12);
        assertTrue(session.rescued > 0);
        String report = TapLogReplay.reportToString(session.log, Collections.emptyMap());
        assertTrue(report, report.contains("agreement with phone: 600/600 presses (100.0%)"));
    }

    @Test
    public void overridingTheFilterChangesDecisionsWithoutTheSuspectWarning() throws Exception {
        Simulated session = simulate(TouchShapeFilter.RESCUE_AND_BLOCK, 13);
        String report = TapLogReplay.reportToString(session.log,
                Collections.singletonMap("touchFilterMode", "0"));
        assertTrue(report, report.contains("overrides {touchFilterMode=0}"));
        assertFalse("turning the filter off must change some decisions",
                report.contains("agreement with phone: 600/600"));
        assertFalse("overrides are expected to differ", report.contains("suspect"));
    }

    @Test
    public void corruptedDecisionIsFlagged() throws Exception {
        Simulated session = simulate(TouchShapeFilter.OFF, 14);
        // Flip one recorded note: the replay must notice it no longer matches.
        String log = session.log.replaceFirst(",ACTION_DOWN,0,(\\d+),([^,]*),([^,]*),2000,960,"
                + "([^,]*),([^,]*),([^,]*),0.0600,0.000,1,60,",
                ",ACTION_DOWN,0,$1,$2,$3,2000,960,$4,$5,$6,0.0600,0.000,1,61,");
        assertFalse(log.equals(session.log));
        String report = TapLogReplay.reportToString(log, Collections.emptyMap());
        assertTrue(report, report.contains("agreement with phone: 599/600"));
        assertTrue(report, report.contains("suspect"));
    }

    @Test
    public void legacyModesAreReportedNotReplayed() throws Exception {
        String log = simulate(TouchShapeFilter.OFF, 15).log.replace("# mode=0\n", "# mode=1\n");
        String report = TapLogReplay.reportToString(log, Collections.emptyMap());
        assertTrue(report, report.contains("is a legacy mode"));
        assertFalse(report, report.contains("agreement with phone"));
    }
}
