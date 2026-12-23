package pt.pfdm.hub.shell;

import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * The Steam Link rules of the Manager's guard (HeadsetLauncher/StandaloneControl/steamlink_guard.py), in Java for the
 * helper in the headset. Pure Java: a test checks it against the Python guard, case by case.
 *
 * Steam Link asks for location and notifications every time it starts until someone answers; the headset cannot
 * show that request in VR, and in about one opening in seven it puts Steam Link's VR part on the wrong display, where
 * it never reaches SteamVR. Answering beforehand and putting the task back on display 0 fixes both (README, Steam Link).
 */
public final class SteamLinkRules {
    public static final String PACKAGE = "com.valvesoftware.steamlinkvr";
    public static final String VRLINK = PACKAGE + "/com.valvesoftware.steamlink.VRLink";
    public static final String PERMISSION = "GrantPermissionsActivity";
    public static final String PERMISSION_PACKAGE = "com.android.permissioncontroller";
    public static final String[] PERMISSIONS = {"android.permission.ACCESS_FINE_LOCATION",
            "android.permission.ACCESS_COARSE_LOCATION", "android.permission.POST_NOTIFICATIONS"};
    public static final int STARTING_SECONDS = 180, BLOCKED_SECONDS = 3, SETTLED_SECONDS = 10;

    private static final Pattern DISPLAY = Pattern.compile("(?m)^Display #(\\d+) \\(activities from top to bottom\\):");
    private static final Pattern TASK_SPLIT = Pattern.compile("(?m)(?=^  \\* Task\\{)");
    private static final Pattern TOP_VRLINK = Pattern.compile("topResumedActivity=ActivityRecord\\{[^\\n}]+ u0 "
            + Pattern.quote(VRLINK) + " t\\d+");
    private static final Pattern TASK_ON_ZERO = Pattern.compile("  \\* Task\\{[^\\n]*? #(\\d+) type=standard A=\\d+:"
            + Pattern.quote(PACKAGE) + " U=0 ");
    private static final Pattern TASK_ELSEWHERE = Pattern.compile("  \\* Task\\{[^\\n]*? #(\\d+) type=standard A=\\d+:"
            + Pattern.quote(PACKAGE) + " U=0 [^\\n]*?sz=([12])\\}");
    private static final Pattern HIST = Pattern.compile("(?m)^\\s+\\* Hist\\s+#\\d+: ActivityRecord\\{([^}]+)\\}");
    private static final Pattern VRLINK_RECORD = Pattern.compile("\\bu0 " + Pattern.quote(VRLINK) + " t");

    private SteamLinkRules() { }

    /**
     * The Manager closes a Steam Link whose stream stopped after showing an image, before it
     * comes back to it and restarts the headset, with a small watch that runs inside the headset for as long as that
     * Steam Link runs (steamlink_guard.keeper_script). The helper runs the very same script, owned by "hub": the PC
     * leaves it in the headset written for the process id KEEPER_SENTINEL, and keeperScript puts the real process id in
     * its place. Each keeper's command line carries its mark, pfdm-steamlink-keeper-<owner>-<pid>
     * (steamlink_guard.keeper_mark): the Manager's are "guard" (its watch) and "pcvr" (PC VR Direct). One keeper per
     * Steam Link: the Manager's wins, the helper's runs only while none of the Manager's does (keeperStep).
     */
    public static final String KEEPER_SENTINEL = "999999999";
    public static final String KEEPER_MARK = "pfdm-steamlink-keeper-";
    public static final String KEEPER_OWNER = "hub";
    public static final String[] OTHER_KEEPERS = {"guard", "pcvr"};

    /** The keeper script for one Steam Link process, or null when the template is not the PC's or pid is not a pid. */
    public static String keeperScript(String template, String pid) {
        if (template == null || pid == null || !pid.matches("[1-9][0-9]{0,8}") || pid.equals(KEEPER_SENTINEL)) return null;
        String script = template.trim();
        if (!script.startsWith("p=" + KEEPER_SENTINEL + "; t=" + KEEPER_MARK + KEEPER_OWNER + "-" + KEEPER_SENTINEL + ";")) return null;
        return script.replace(KEEPER_SENTINEL, pid);
    }

    /**
     * The process ids of one owner's keeper for one Steam Link process, from "<pid> <command line>" lines (the command
     * line's NULs as spaces; SteamLinkGuard.processes reads them from /proc). A keeper is its shells, which carry
     * "t=<mark>;", and its logcat, whose command line ENDS with the mark (a
     * pattern that wanted a character after the pid never saw a keeper's logcat). The mark must be followed by a
     * non-digit or the end of the line: never a longer pid. Lines of pgrep, pkill and kill are not keepers.
     */
    public static java.util.List<String> keeperProcesses(String listing, String owner, String pid) {
        java.util.List<String> found = new java.util.ArrayList<>();
        String mark = KEEPER_MARK + owner + "-" + pid;
        for (String line : listing.split("\n")) {
            int space = line.indexOf(' ');
            if (space <= 0 || !line.substring(0, space).matches("[0-9]+")) continue;
            String command = line.substring(space + 1);
            String program = command.split(" ", 2)[0];
            program = program.substring(program.lastIndexOf('/') + 1);
            if (program.equals("pgrep") || program.equals("pkill") || program.equals("kill")) continue;
            for (int at = command.indexOf(mark); at >= 0; at = command.indexOf(mark, at + 1)) {
                int end = at + mark.length();
                if (end == command.length() || !Character.isDigit(command.charAt(end))) { found.add(line.substring(0, space)); break; }
            }
        }
        return found;
    }

    /**
     * What the helper does with its keeper: "start", "keep", "none" (the Manager's watches), "stop" (the helper's began
     * before the Manager's) or "wait": for the first seconds of a Steam Link the helper leaves the Manager time to start
     * its own (on the headset the helper's started 1.2 s before the Manager's).
     */
    public static String keeperStep(boolean managersAlive, boolean oursAlive, boolean managerGrace) {
        if (managersAlive) return oursAlive ? "stop" : "none";
        if (oursAlive) return "keep";
        return managerGrace ? "wait" : "start";
    }

    /**
     * Presence hold (steamlink_presence_hold): true when another PFDM process already holds or owns the presence sensor
     * (the Manager's guard hold, a session or PC VR Direct keep-awake lease, or a frequency lease).
     * Lines of pgrep, pkill and kill are ignored.
     */
    public static boolean presenceHoldOthersActive(String listing) {
        if (listing == null || listing.isEmpty()) return false;
        for (String line : listing.split("\n")) {
            int space = line.indexOf(' ');
            if (space <= 0 || !line.substring(0, space).matches("[0-9]+")) continue;
            String command = line.substring(space + 1);
            String program = command.split(" ", 2)[0];
            program = program.substring(program.lastIndexOf('/') + 1);
            if (program.equals("pgrep") || program.equals("pkill") || program.equals("kill")) continue;
            if (command.contains("pfdm-presence-hold-") || command.contains("pfdm-awake-lease")
                    || command.contains("pfdm-frequency-awake")) return true;
        }
        return false;
    }

    /**
     * What the helper does with its presence hold for a running Steam Link:
     * "off" (switch off, nothing running), "stop" (switch went off or Manager/session took over),
     * "none" (Manager guard or session/PC VR Direct lease already owns sensor), "keep" (feed KEEPALIVE),
     * "wait" (first MANAGER_GRACE_MS so the Manager starts its own first), or "start" (Manager closed).
     */
    public static String presenceStep(boolean switchOn, boolean othersActive, boolean oursAlive, boolean managerGrace) {
        if (!switchOn) return oursAlive ? "stop" : "off";
        if (othersActive) return oursAlive ? "stop" : "none";
        if (oursAlive) return "keep";
        return managerGrace ? "wait" : "start";
    }

    /**
     * Whether the helper may open Steam Link: null, or "keeper_absent" when the person's keeper switch is on but the Manager's
     * script for it is not in the headset. The guarded way never opens Steam Link without the watch that closes it before a
     * stalled stream can restart the headset.
     */
    public static String keeperGate(boolean keeperSwitchOn, boolean scriptThere) {
        return keeperSwitchOn && !scriptThere ? "keeper_absent" : null;
    }

    /**
     * What the app is told about Steam Link's questions, from what SteamLinkGuard.answer() returned: "absent", "switched_off"
     * (the person's switch for the fix is off), "failed" (a grant did not stay) or "ready" ("ready" does not mean
     * only that Steam Link is installed).
     */
    public static String stateOf(String answer) {
        if (answer.equals("absent")) return "absent";
        if (answer.contains("switched_off")) return "switched_off";
        if (answer.contains("failed=")) return "failed";
        return "ready";
    }

    /** The launcher component of Steam Link in "cmd package query-activities --brief ... LAUNCHER", or null. */
    public static String launcher(String listing) {
        for (String line : listing.split("\n")) {
            String t = line.trim();
            if (t.startsWith(PACKAGE + "/") && t.length() > PACKAGE.length() + 1) return t;
        }
        return null;
    }

    /** The PERMISSIONS Steam Link would ask for: not granted, and not refused for good or fixed by the system. */
    public static List<String> unanswered(String dump) {
        List<String> found = new ArrayList<>();
        for (String name : PERMISSIONS) {
            Matcher state = Pattern.compile("(?m)^\\s+" + Pattern.quote(name) + ": granted=(true|false), flags=\\[([^\\]]*)\\]").matcher(dump);
            if (state.find() && state.group(1).equals("false") && !Pattern.compile("\\b(USER|POLICY|SYSTEM)_FIXED\\b").matcher(state.group(2)).find()) {
                found.add(name);
            }
        }
        return found;
    }

    /**
     * What the activity list says about Steam Link's VR task: "settled" (running on display 0), "blocked:T" (on
     * display 0 but its task T still holds the permission request), "move:T:D" (task T on display D) or "wait".
     */
    public static String look(String dump) {
        int cut = dump.indexOf("\nActivityTaskSupervisor state:");
        String head = cut >= 0 ? dump.substring(0, cut) : dump;
        List<String[]> found = new ArrayList<>();
        Matcher display = DISPLAY.matcher(head);
        List<int[]> spans = new ArrayList<>();
        List<Integer> screens = new ArrayList<>();
        while (display.find()) {
            spans.add(new int[]{display.start(), display.end()});
            screens.add(Integer.parseInt(display.group(1)));
        }
        for (int i = 0; i < spans.size(); i++) {
            String tree = head.substring(spans.get(i)[1], i + 1 < spans.size() ? spans.get(i + 1)[0] : head.length());
            int screen = screens.get(i);
            if (screen == 0) {
                if (TOP_VRLINK.matcher(tree).find()) {
                    for (String task : TASK_SPLIT.split(tree)) {
                        Matcher header = TASK_ON_ZERO.matcher(task);
                        if (header.lookingAt() && task.contains(VRLINK) && task.contains(PERMISSION)) return "blocked:" + header.group(1);
                    }
                    return "settled";
                }
                continue;
            }
            for (String task : TASK_SPLIT.split(tree)) {
                Matcher header = TASK_ELSEWHERE.matcher(task);
                if (!header.lookingAt()) continue;
                String id = header.group(1);
                int size = Integer.parseInt(header.group(2));
                List<String> activities = new ArrayList<>();
                Matcher hist = HIST.matcher(task);
                while (hist.find()) activities.add(hist.group(1));
                if (activities.size() != size) continue;
                boolean own = true;
                Pattern inTask = Pattern.compile(" t" + id + "\\b");
                for (String a : activities) if (!inTask.matcher(a).find()) own = false;
                if (!own) continue;
                if (!VRLINK_RECORD.matcher(activities.get(activities.size() - 1)).find()) continue;
                if (activities.size() == 2 && !activities.get(0).contains(PERMISSION)) continue;
                found.add(new String[]{id, String.valueOf(screen)});
            }
        }
        return found.size() == 1 ? "move:" + found.get(0)[0] + ":" + found.get(0)[1] : "wait";
    }
}
