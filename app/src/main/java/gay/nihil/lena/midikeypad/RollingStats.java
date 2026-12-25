package gay.nihil.lena.midikeypad;

import java.util.Arrays;

/**
 * Fixed-size window of recent samples (in microseconds) with percentile queries.
 * Adding a sample does not allocate; percentile queries reuse one scratch array.
 */
final class RollingStats {
    private final long[] samples;
    private final long[] scratch;
    private int next;
    private int count;
    private long total;

    RollingStats(int capacity) {
        samples = new long[capacity];
        scratch = new long[capacity];
    }

    void add(long value) {
        samples[next] = value;
        next = (next + 1) % samples.length;
        if (count < samples.length) {
            count++;
        }
        total++;
    }

    int count() {
        return count;
    }

    /** Samples ever added, including ones that have left the window. */
    long total() {
        return total;
    }

    /** Nearest-rank percentile of the current window, or -1 if empty. */
    long percentile(double p) {
        if (count == 0) {
            return -1;
        }
        System.arraycopy(samples, 0, scratch, 0, count);
        Arrays.sort(scratch, 0, count);
        int rank = (int) Math.ceil(p / 100.0 * count) - 1;
        return scratch[Math.max(0, Math.min(count - 1, rank))];
    }

    void clear() {
        next = 0;
        count = 0;
        total = 0;
    }
}
