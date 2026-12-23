package pt.pfdm.hub.shell;

/**
 * Fix lost tracking: vr_tracking_enabled 0, then 1 (the Manager's repair), each time waiting for the mode the headset really
 * runs in, as the Manager does (tracking.py ensure_6dof): after 0, up to 5 readings 2 s apart for 3DoF (not seeing it does
 * not stop the repair, as in the Manager); after 1, up to 15 for 6DoF (it never says
 * "done" without looking). Whatever stops it half way (an error, an interrupted wait, the helper stopped), 1 is written
 * back, and the answer comes from reading it again. Refused when
 * tracking was 0 to begin with (rotation only on purpose). Pure Java: a test runs it with a
 * pretend headset.
 */
final class TrackingFix {
    interface Settings { String get() throws Exception; void put(String value) throws Exception; }
    interface Pause { void sleep(long ms) throws InterruptedException; }
    /** The headset runtime's own report (dumpsys vrruntimeservice_native -d): it holds "TrackingMode: 3dof" or "6dof". */
    interface Runtime { String report() throws Exception; }

    static final long STEP_MS = 2000;
    static final int OFF_READS = 5, ON_READS = 15;
    /** True from the moment this helper wrote 0 until 1 is written back: the shutdown hook reads it. */
    private static volatile boolean leftOff;

    private TrackingFix() { }

    static String run(Settings headset, Pause pause, Runtime runtime) throws Exception {
        Integer current = Ops.settingValue(headset.get());
        if (current == null) return Ops.err("unread", "Could not read tracking.");
        if (current == 0) return Ops.err("three_dof", "Tracking is set to rotation only on purpose.");
        synchronized (TrackingFix.class) {
            try {
                leftOff = true;
                headset.put("0");
                waitFor("3dof", OFF_READS, pause, runtime);   // not seeing 3DoF does not stop the repair: 1 goes back all the same
            } finally {
                putBack(headset);
            }
            Integer after = Ops.settingValue(headset.get());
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

    /** Writes 1 if this helper left tracking at 0 (two tries); also run by the helper's shutdown hook. */
    static void putBack(Settings headset) {
        if (!leftOff) return;
        for (int attempt = 0; attempt < 2 && leftOff; attempt++) {
            try {
                headset.put("1");
                leftOff = false;
            } catch (Throwable ignored) { }
        }
    }
}
