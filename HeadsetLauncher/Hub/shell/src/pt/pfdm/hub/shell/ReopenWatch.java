package pt.pfdm.hub.shell;

import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;

/**
 * Opens the app again when the person leaves a VR game that closed it (ReopenRules). It looks every two
 * seconds whether the app's process is there; only for a short while after the app has gone does it read which app is in
 * front (the window may close a moment before the game reaches display 0; ReopenRules.lookMs says for how long: a window
 * the person closed by hand is not looked at for long, so no game started a few seconds later reopens it), and only while a game that closed it is in
 * front does it keep reading. Two reads in a row with the Home in front, and the
 * choice on, open the app by the Home's door. While the game stays in front the dump is read at growing intervals, or at once
 * when the game's own process is gone (ReopenRules.readDue). The choice lives in the headset, shared with the Manager on the PC.
 */
final class ReopenWatch implements Runnable {
    static final String FILE = "/data/local/tmp/pfdm-hub-reopen.conf";
    static long PAUSE_MS = 2000, GAME_PAUSE_MS = 3000;      // a test shortens them
    static final long JUST_ASKED_MS = 10000;
    /** When this app last asked the helper to open something (milliseconds of the helper's own clock), or 0 when it never did. */
    private static volatile long appOpenedAt;

    /** The app asked the helper to open an app or Steam Link just now: a window that closes next was closed by that. */
    static void appOpened() { appOpenedAt = System.nanoTime() / 1000000L; }

    String describe() { return "reopen=" + (ReopenRules.on(HubShell.read(FILE)) ? "on" : "off"); }

    /** Saves the choice (the Manager on the PC writes the same file). */
    static String set(boolean on) throws Exception {
        try (FileOutputStream out = new FileOutputStream(new File(FILE))) {
            out.write((on ? "on\n" : "off\n").getBytes(StandardCharsets.US_ASCII));
        }
        return on ? "on" : "off";
    }

    public void run() {
        boolean wasOpen = false, seenOpen = false;     // open in two looks running; open in the last one
        String game = null;
        int homeReads = 0;
        long lookUntil = 0, gameSince = 0, lastRead = 0;
        while (true) {
            long pause = PAUSE_MS;
            try {
                String pids = HubShell.run("pidof", HubShell.APP).trim();
                String first = pids.split(" ")[0];
                boolean open = ReopenRules.windowOpen(pids, first.matches("[0-9]+") ? HubShell.read("/proc/" + first + "/oom_score_adj") : "");
                if (open) {
                    game = null;
                    homeReads = 0;
                    lookUntil = 0;
                } else {
                    // One look alone is not the person's window: another app's touch can lift this process for a moment, and the app then
                    // opened by itself after a game. A window that was open just long enough to start a game from it counts.
                    long at = System.nanoTime() / 1000000L;
                    if (wasOpen || (seenOpen && appOpenedAt != 0 && at - appOpenedAt < JUST_ASKED_MS)) {
                        long now = at;
                        lookUntil = now + ReopenRules.lookMs(appOpenedAt == 0 ? -1 : now - appOpenedAt);
                    }
                    if (game == null && System.nanoTime() / 1000000L < lookUntil) {
                        String front = ReopenRules.frontApp(HubShell.run("dumpsys", "activity", "activities"));
                        if (ReopenRules.game(front)) { game = front; gameSince = lastRead = System.nanoTime() / 1000000L; }
                    } else if (game != null) {
                        pause = GAME_PAUSE_MS;
                        long now = System.nanoTime() / 1000000L;
                        // The activity dump is heavy and a game lasts hours: look at the game's
                        // own process every few seconds (cheap) and read the dump when that process is gone, to confirm the
                        // Home after a first sight of it, or at growing intervals.
                        boolean gone = HubShell.run("pidof", game).trim().isEmpty();
                        if (gone || homeReads > 0 || ReopenRules.readDue(now - gameSince, now - lastRead)) {
                            lastRead = now;
                            String front = ReopenRules.frontApp(HubShell.run("dumpsys", "activity", "activities"));
                            if (ReopenRules.home(front)) {
                                if (++homeReads >= 2) {
                                    if (ReopenRules.on(HubShell.read(FILE))) HubShell.open2d(ReopenRules.APP_COMPONENT);
                                    game = null;
                                    homeReads = 0;
                                }
                            } else {
                                homeReads = 0;
                                if (ReopenRules.game(front)) game = front;
                            }
                        }
                    }
                }
                wasOpen = open && seenOpen;
                seenOpen = open;
            } catch (Throwable error) {
                homeReads = 0;
            }
            try { Thread.sleep(pause); } catch (InterruptedException stop) { return; }
        }
    }
}
