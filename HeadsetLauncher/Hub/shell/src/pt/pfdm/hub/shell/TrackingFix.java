package pt.pfdm.hub.shell;

/**
 * Fix lost tracking: vr_tracking_enabled 0, then 1 (the Manager's repair), each time waiting for the mode the headset really
 * runs in, as the Manager does (tracking.py ensure_6dof): after 0, up to 5 readings 2 s apart for 3DoF (not seeing it does
 * not stop the repair, as in the Manager); after 1, up to 15 for 6DoF (it never says
 * "done" without looking). Whatever stops it half way (an error, an interrupted wait, the helper stopped), 1 is written
 * back, and the answer comes from reading it again. Refused when
 * tracking was 0 to begin with (rotation only on purpose) unless an earlier repair was cut short and left it so (Mark); a setting never written counts as on. Pure Java: a test runs
 * it with a pretend headset.
 */
final class TrackingFix {
    interface Settings { String get() throws Exception; void put(String value) throws Exception; }
    /** A file that is there only while this repair has tracking off, so that a headset that lost power half way is not taken for one
     *  whose person chose rotation only. */
    interface Mark { boolean there(); void set() throws Exception; void clear(); }
    interface Pause { void sleep(long ms) throws InterruptedException; }
    /** The headset runtime's own report (dumpsys vrruntimeservice_native -d): it holds "TrackingMode: 3dof" or "6dof". */
    interface Runtime { String report() throws Exception; }

    static final long STEP_MS = 2000;
    static final int OFF_READS = 5, ON_READS = 15;
    /** What the headset uses while vr_tracking_enabled was never written, as the Manager takes it (setting_defaults.py). */
    static final int NEVER_WRITTEN = 1;
    /** True from the moment this helper wrote 0 until 1 is written back: the shutdown hook reads it. */
    private static volatile boolean leftOff;

    private TrackingFix() { }

    static String run(Settings headset, Pause pause, Runtime runtime, Mark mark) throws Exception {
        Integer current = Ops.settingValue(headset.get(), NEVER_WRITTEN);
        if (current == null) return Ops.err("unread", "Could not read tracking.");
        if (current == 0 && !mark.there()) return Ops.err("three_dof", "Tracking is set to rotation only on purpose.");
        synchronized (TrackingFix.class) {
            try {
                try { mark.set(); } catch (Exception noMark) { }     // the repair does not depend on it
                leftOff = true;
                headset.put("0");
                waitFor("3dof", OFF_READS, pause, runtime);   // not seeing 3DoF does not stop the repair: 1 goes back all the same
            } finally {
                if (putBack(headset)) mark.clear();     // 1 is written: a 0 seen after this is the person's own choice
            }
            Integer after = Ops.settingValue(headset.get());   // 1 was written, so "never written" here means it was not kept
            if (after == null || after != 1) return Ops.err("unconfirmed", "Tracking did not come back on.");
            if (!waitFor("6dof", ON_READS, pause, runtime))
                return Ops.err("not_6dof", "Tracking is on again, but the headset has not gone back to 6DoF yet. Wait a moment and try again.");
        }
        return Ops.ok("1");
    }

    /** True once the runtime reports this mode; reads up to `reads` times, 2 s apart. A report that cannot be read counts as not seen. */
    static boolean waitFor(String wanted, int reads, Pause pause, Runtime runtime) throws InterruptedException {
        for (int attempt = 0; attempt < reads; attempt++) {
            String mode = null;
            try { mode = Ops.trackingMode(runtime.report()); } catch (InterruptedException stop) { throw stop; } catch (Exception unread) { }
            if (wanted.equals(mode)) return true;
            if (attempt + 1 < reads) pause.sleep(STEP_MS);
        }
        return false;
    }

    /** Writes 1 if this helper left tracking at 0 (two tries); also run by the helper's shutdown hook. True when it did. */
    static boolean putBack(Settings headset) {
        if (!leftOff) return false;
        for (int attempt = 0; attempt < 2 && leftOff; attempt++) {
            try {
                headset.put("1");
                leftOff = false;
            } catch (Throwable ignored) { }
        }
        return !leftOff;
    }
}
