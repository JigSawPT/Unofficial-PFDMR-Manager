package pt.pfdm.hub.shell;

/**
 * The switches for the Manager's fixes of other products' faults (workarounds.py in the Manager's
 * StandaloneControl folder). The helper does four of them for Steam Link; the PC writes the person's choice
 * for each in FILE ("name=on" / "name=off", one per line) at every start. No file, no line or anything else: on, as
 * the helper has always done. Pure Java, tested on the PC.
 */
public final class FixSwitches {
    public static final String FILE = "/data/local/tmp/pfdm-hub-fixes.conf";
    public static final String ANSWER_PERMISSIONS = "steamlink_answer_permissions";
    public static final String MOVE_TASK = "steamlink_move_task";
    public static final String CLOSE_PERMISSION_REQUEST = "steamlink_close_permission_request";
    public static final String KEEPER = "steamlink_keeper";
    public static final String PRESENCE_HOLD = "steamlink_presence_hold";

    private FixSwitches() { }

    public static boolean on(String fileText, String name) {
        return on(fileText, name, true);
    }

    public static boolean on(String fileText, String name, boolean defaultOn) {
        if (fileText == null || name == null || name.isEmpty()) return defaultOn;
        boolean result = defaultOn;
        for (String line : fileText.split("\n")) {
            String trimmed = line.trim();
            if (trimmed.equals(name + "=on")) result = true;
            else if (trimmed.equals(name + "=off")) result = false;
        }
        return result;
    }
}
