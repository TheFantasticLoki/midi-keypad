package gay.nihil.lena.midikeypad;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

import java.util.Random;

public class TouchShapeFilterTest {
    // Typical values from recorded sessions (y and size as fractions of view height).
    private static final double FINGER_Y = 0.57, FINGER_P = 0.72, FINGER_S = 0.15;
    private static final double MIDDLE_Y = 0.43, MIDDLE_P = 0.35, MIDDLE_S = 0.10;

    private static void train(TouchShapeFilter filter, int each, Random random) {
        for (int i = 0; i < each; i++) {
            filter.learn(true, FINGER_Y + random.nextGaussian() * 0.04,
                    FINGER_P + random.nextGaussian() * 0.15, FINGER_S + random.nextGaussian() * 0.02);
            filter.learn(false, MIDDLE_Y + random.nextGaussian() * 0.04,
                    MIDDLE_P + random.nextGaussian() * 0.1, MIDDLE_S + random.nextGaussian() * 0.02);
        }
    }

    @Test
    public void doesNothingUntilBothProfilesWarmUp() {
        TouchShapeFilter filter = new TouchShapeFilter(4);
        train(filter, TouchShapeFilter.WARMUP_SAMPLES - 1, new Random(1));
        assertFalse(filter.isReady());
        assertFalse(filter.looksLikeFinger(FINGER_Y, FINGER_P, FINGER_S));
        assertFalse(filter.looksLikeMiddle(MIDDLE_Y, MIDDLE_P, MIDDLE_S));
    }

    @Test
    public void separatesFingerAndMiddleTouches() {
        TouchShapeFilter filter = new TouchShapeFilter(4);
        train(filter, 60, new Random(2));
        assertTrue(filter.isReady());
        assertTrue(filter.looksLikeFinger(FINGER_Y, FINGER_P, FINGER_S));
        assertTrue(filter.looksLikeMiddle(MIDDLE_Y, MIDDLE_P, MIDDLE_S));
        // Halfway between the two profiles is ambiguous: no override either way.
        double y = (FINGER_Y + MIDDLE_Y) / 2, p = (FINGER_P + MIDDLE_P) / 2,
                s = (FINGER_S + MIDDLE_S) / 2;
        assertFalse(filter.looksLikeFinger(y, p, s) && filter.looksLikeMiddle(y, p, s));
    }

    @Test
    public void leavesTouchesThatFitNeitherProfileAlone() {
        TouchShapeFilter filter = new TouchShapeFilter(4);
        train(filter, 60, new Random(5));
        // A merged two-finger contact: full pressure, three times the usual size.
        assertFalse(filter.resemblesEither(0.52, 1.0, 0.45));
        assertFalse(filter.looksLikeMiddle(0.52, 1.0, 0.45));
        assertFalse(filter.looksLikeFinger(0.52, 1.0, 0.45));
    }

    /** With the filter off, noteForTouch must make exactly noteForTap's decisions. */
    @Test
    public void filterOffMatchesPositionOnlyDecisions() {
        MultiKeyMapping withTouch = new MultiKeyMapping(new int[]{60, 61}, 8, 12, 8,
                MultiKeyMapping.ADAPTIVE_LANES, true, 40);
        MultiKeyMapping positionOnly = new MultiKeyMapping(new int[]{60, 61}, 8, 12, 8,
                MultiKeyMapping.ADAPTIVE_LANES, true, 40);
        Random random = new Random(3);
        for (int i = 0; i < 500; i++) {
            float x = (float) (random.nextDouble() * 1000);
            assertEquals(positionOnly.noteForTap(x, 1000, i),
                    withTouch.noteForTouch(x, (float) (random.nextDouble() * 500), 1000, 500,
                            (float) random.nextDouble(), (float) (random.nextDouble() * 100), i));
        }
    }

    @Test
    public void rescuesFingerShapedDeadzoneTapsAndBlocksMiddleShapedOnes() {
        int width = 1000, height = 500;
        MultiKeyMapping mapping = new MultiKeyMapping(new int[]{60, 61}, 10, 12, 8,
                MultiKeyMapping.STATIC_LANES, false, 40);
        mapping.setTouchFilter(TouchShapeFilter.RESCUE_AND_BLOCK, 4);
        Random random = new Random(4);
        // Warm up: finger-shaped taps on the keys, middle-shaped taps in the center gap.
        for (int i = 0; i < 40; i++) {
            float y = (float) (FINGER_Y + random.nextGaussian() * 0.03) * height;
            float p = (float) (FINGER_P + random.nextGaussian() * 0.1);
            float s = (float) (FINGER_S + random.nextGaussian() * 0.015) * height;
            mapping.noteForTouch((i & 1) == 0 ? 250 : 750, y, width, height, p, s, i);
            float my = (float) (MIDDLE_Y + random.nextGaussian() * 0.03) * height;
            float mp = (float) (MIDDLE_P + random.nextGaussian() * 0.08);
            float ms = (float) (MIDDLE_S + random.nextGaussian() * 0.015) * height;
            assertNull(mapping.noteForTouch(500, my, width, height, mp, ms, i));
        }

        // A finger-shaped tap just inside the deadzone, left of center: rescued to key 1.
        assertEquals(Integer.valueOf(60), mapping.noteForTouch(480,
                (float) FINGER_Y * height, width, height, (float) FINGER_P,
                (float) FINGER_S * height, 100));
        assertEquals("rescued", mapping.getLastRejectReason());

        // A middle-shaped tap on the right key: blocked.
        assertNull(mapping.noteForTouch(700, (float) MIDDLE_Y * height, width, height,
                (float) MIDDLE_P, (float) MIDDLE_S * height, 101));
        assertEquals("touch_shape", mapping.getLastRejectReason());

        // A finger-shaped tap on the right key: sent as usual.
        assertEquals(Integer.valueOf(61), mapping.noteForTouch(700,
                (float) FINGER_Y * height, width, height, (float) FINGER_P,
                (float) FINGER_S * height, 102));
        assertNull(mapping.getLastRejectReason());
    }
}
