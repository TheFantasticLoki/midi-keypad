package gay.nihil.lena.midikeypad;

/**
 * Tells index/ring taps from middle-finger taps by the touch itself, not by where it
 * landed horizontally. Recorded sessions showed middle-finger touches land higher on the
 * screen (the finger is longer), press more lightly and have a smaller contact area.
 *
 * <p>It keeps two running profiles of (vertical position, pressure, contact size): one
 * learned from taps the position rules accepted, one from taps they dropped in the
 * deadzone. Position decides which profile a tap teaches, so the filter never learns
 * from its own overrides. Each profile adapts as the grip shifts during play.
 *
 * <p>All values are screen-relative: y and contact size are divided by the view height.
 */
final class TouchShapeFilter {
    static final int OFF = 0;
    /** Send deadzone taps that clearly look like an index/ring touch. */
    static final int RESCUE = 1;
    /** Also drop taps outside the deadzone that clearly look like a middle-finger touch. */
    static final int RESCUE_AND_BLOCK = 2;

    /** Weight of each new sample in a profile once it has warmed up. */
    private static final double ALPHA = 0.05;
    /** Samples each profile needs before the filter acts. */
    static final int WARMUP_SAMPLES = 15;
    // Smallest standard deviations used, so a very consistent run can't make the
    // filter over-confident. Same units as the features.
    private static final double[] FLOOR = {0.015, 0.06, 0.011};

    /**
     * A touch whose summed squared z-score exceeds this for both profiles resembles
     * neither (about the 99.9th percentile for three features). Recorded examples: merged
     * two-finger contacts and flat presses 3x the usual size, some held as sliders. The
     * filter leaves those to the position rules instead of guessing.
     */
    private static final double OUTLIER_LIMIT = 16;

    private final Profile finger = new Profile();
    private final Profile middle = new Profile();
    private final double threshold;

    /**
     * @param threshold how much more likely (in log-likelihood units) one profile must be
     *                  before the filter overrides the position decision; higher is
     *                  more cautious
     */
    TouchShapeFilter(double threshold) {
        this.threshold = threshold;
    }

    boolean isReady() {
        return finger.count >= WARMUP_SAMPLES && middle.count >= WARMUP_SAMPLES;
    }

    /** Log-likelihood ratio: positive means the touch looks like an index/ring tap. */
    double fingerScore(double y, double pressure, double size) {
        return finger.logLikelihood(y, pressure, size) - middle.logLikelihood(y, pressure, size);
    }

    boolean looksLikeFinger(double y, double pressure, double size) {
        return isReady() && resemblesEither(y, pressure, size)
                && fingerScore(y, pressure, size) > threshold;
    }

    boolean looksLikeMiddle(double y, double pressure, double size) {
        return isReady() && resemblesEither(y, pressure, size)
                && fingerScore(y, pressure, size) < -threshold;
    }

    /** False for unusual touches that fit neither profile; see OUTLIER_LIMIT. */
    boolean resemblesEither(double y, double pressure, double size) {
        return finger.squaredDistance(y, pressure, size) <= OUTLIER_LIMIT
                || middle.squaredDistance(y, pressure, size) <= OUTLIER_LIMIT;
    }

    /** Teach the profile chosen by the position rules: accepted or dropped in the deadzone. */
    void learn(boolean positionAccepted, double y, double pressure, double size) {
        (positionAccepted ? finger : middle).add(y, pressure, size);
    }

    /** One-line state for diagnostics. */
    String describe() {
        return "finger" + finger + " middle" + middle;
    }

    private static final class Profile {
        int count;
        final double[] mean = new double[3];
        final double[] variance = new double[3];

        void add(double y, double pressure, double size) {
            count++;
            double weight = Math.max(ALPHA, 1.0 / count);
            add(0, y, weight);
            add(1, pressure, weight);
            add(2, size, weight);
        }

        private void add(int i, double value, double weight) {
            if (count == 1) {
                mean[i] = value;
                variance[i] = 0;
                return;
            }
            double delta = value - mean[i];
            mean[i] += weight * delta;
            variance[i] = (1 - weight) * (variance[i] + weight * delta * delta);
        }

        double squaredDistance(double y, double pressure, double size) {
            return z2(0, y) + z2(1, pressure) + z2(2, size);
        }

        private double z2(int i, double value) {
            double d = value - mean[i];
            return d * d / Math.max(variance[i], FLOOR[i] * FLOOR[i]);
        }

        double logLikelihood(double y, double pressure, double size) {
            return term(0, y) + term(1, pressure) + term(2, size);
        }

        private double term(int i, double value) {
            double v = Math.max(variance[i], FLOOR[i] * FLOOR[i]);
            double d = value - mean[i];
            return -d * d / (2 * v) - 0.5 * Math.log(v);
        }

        @Override
        public String toString() {
            return String.format(java.util.Locale.US, "(n=%d y=%.3f p=%.2f s=%.3f)",
                    count, mean[0], mean[1], mean[2]);
        }
    }
}
