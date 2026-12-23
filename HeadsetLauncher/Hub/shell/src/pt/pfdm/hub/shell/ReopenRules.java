package pt.pfdm.hub.shell;

import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Opening a VR game closes every 2D window, this app's included; with the
 * option on (the default), the helper opens the app again when the person leaves the game. Pure Java, tested on the PC
 * against the Manager's own reading of the front app (steamlink.front_app).
 */
public final class ReopenRules {
    public static final String APP_COMPONENT = "pt.pfdm.hub/pt.pfdm.hub.HubActivity";
    /** The Home's own packages (headset_care.HOME_PACKAGES). */
    public static final String[] HOME = {"com.yvr.spatialhome", "com.yvr.main", "com.yvr.homeview"};

    private static final Pattern DISPLAY_ZERO = Pattern.compile(
            "(?ms)^Display #0 \\(activities[^\\n]*\\n(.*?)(?=^Display #|^ActivityTaskSupervisor state:|\\z)");
    private static final Pattern TOP = Pattern.compile("topResumedActivity=ActivityRecord\\{\\S+ u0 ([\\w.]+)/");

    private ReopenRules() { }

    /** The package Android reports as top resumed on the headset's own display (0), or null (steamlink.front_app). */
    public static String frontApp(String activities) {
        if (activities == null) return null;
        Matcher block = DISPLAY_ZERO.matcher(activities);
        if (!block.find()) return null;
        Matcher top = TOP.matcher(block.group(1));
        return top.find() ? top.group(1) : null;
    }

    public static boolean home(String pkg) {
        for (String h : HOME) if (h.equals(pkg)) return true;
        return false;
    }

    /** A VR game in front: something on display 0 that is neither the Home nor this app. */
    public static boolean game(String pkg) {
        return pkg != null && !home(pkg) && !APP_COMPONENT.startsWith(pkg + "/");
    }

    /**
     * Whether the (heavy) `dumpsys activity activities` is read now, with a VR game in front: every 3 s for the first 30 s
     * after the game opened (the person may leave it at once), every 10 s up to 5 minutes, every 20 s after that (a game
     * lasts hours). The helper reads it at once, whatever the time, when the game's process is gone.
     */
    public static boolean readDue(long msSinceGameOpened, long msSinceLastRead) {
        long every = msSinceGameOpened < 30000 ? 2500 : msSinceGameOpened < 300000 ? 10000 : 20000;
        return msSinceLastRead >= every;
    }

    /**
     * Whether the app has a window: `pidof` lists it AND the process is not a cached one. A process left alive with no window
     * (the window closed by another way, or started by the Manager's minute round) is no window: on screen the app is at 0-200 in
     * /proc/<pid>/oom_score_adj, cached at 700 and over. Unreadable or odd: as before, `pidof` alone.
     */
    public static boolean windowOpen(String pidofOutput, String oomScoreAdj) {
        String pids = pidofOutput == null ? "" : pidofOutput.trim();
        if (!pids.matches("[0-9]+( [0-9]+)*")) return false;
        if (oomScoreAdj == null) return true;
        try {
            return Integer.parseInt(oomScoreAdj.trim()) < 500;
        } catch (NumberFormatException unreadable) {
            return true;
        }
    }

    /** The app asked the helper to open something this recently: a window that closes now was closed by what it opened. */
    public static final long APP_LAUNCH_MS = 30000;
    /** How long the helper looks for the game after the window closed: after the app itself opened something, as long as before; otherwise only the short moment in which the system closes the window and the game takes the display. */
    public static final long LOOK_AFTER_APP_MS = 12000, LOOK_OTHERWISE_MS = 4000;

    /**
     * How long, after this app's window has closed, the helper looks for a game in front. It used to look for 12 s
     * whatever closed the window, so an app the person closed by hand could be opened again after a game they started
     * within those 12 s. Now 12 s only when this app had asked the helper to open something in the last 30 s; otherwise 4 s,
     * which still covers the system closing the window as a game starts from the Home, and not a person who closes the window
     * and then goes to find a game. `msSinceAppOpenedSomething` is negative (or huge) when it never did.
     */
    public static long lookMs(long msSinceAppOpenedSomething) {
        return msSinceAppOpenedSomething >= 0 && msSinceAppOpenedSomething < APP_LAUNCH_MS ? LOOK_AFTER_APP_MS : LOOK_OTHERWISE_MS;
    }

    /** The saved choice: only the word "off" turns it off; a missing or unreadable file keeps the default (on). */
    public static boolean on(String fileText) {
        return fileText == null || !fileText.trim().equals("off");
    }
}
