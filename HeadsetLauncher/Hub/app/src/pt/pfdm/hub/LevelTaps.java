package pt.pfdm.hub;

/**
 * What the next tap on the level starts from. The headset answers a moment after each tap, so while an answer is missing the next
 * tap starts from what was already asked: two quick taps on + 0.5° are one degree, not half. All on the screen's thread.
 */
final class LevelTaps {
    private String mode = "off", degrees = "0.0", askedMode = "off", askedDegrees = "0.0";
    private int waiting;

    /** What the headset says it has. */
    void read(String mode, String degrees) {
        this.mode = mode;
        this.degrees = degrees;
    }

    String mode() { return waiting > 0 ? askedMode : mode; }

    String degrees() { return waiting > 0 ? askedDegrees : degrees; }

    void ask(String mode, String degrees) {
        askedMode = mode;
        askedDegrees = degrees;
        waiting++;
    }

    /** The answer to the oldest tap without one. The last one that went through is what the headset has now. */
    void answered(boolean kept) {
        waiting--;
        if (kept && waiting == 0) read(askedMode, askedDegrees);
    }
}
