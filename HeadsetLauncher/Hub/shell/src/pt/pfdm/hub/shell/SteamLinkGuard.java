package pt.pfdm.hub.shell;

import java.io.File;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * The Manager's Steam Link guard (steamlink_guard.py watch), run inside the headset by the helper, so it also works
 * with the PC off. While Steam Link is not running: answer its permission request beforehand, once per run of this
 * helper. While a Steam Link is starting: put its VR task on display 0 if the headset put it elsewhere (once), and
 * close a permission request left over it on display 0 after three seconds (once). While any Steam Link runs: make
 * sure the Manager's keeper watches it (SteamLinkRules.keeperScript), the Manager's own or one started here,
 * so a Steam Link whose stream stopped after an image is closed before it can restart the headset. Also keeps Wi-Fi
 * fast while Steam Link runs (README: "It also keeps the headset's Wi-Fi awake during the session"), and lets it go
 * when it ends.
 */
final class SteamLinkGuard implements Runnable {
    /** Written by the PC (hub_control.py) from steamlink_guard.keeper_script; absent with a Manager that has none. */
    static final String KEEPER_FILE = "/data/local/tmp/pfdm-hub-steamlink-keeper.sh";
    static final String KEEPER_LOG = "/data/local/tmp/pfdm-hub-steamlink-keeper.log";
    /** Written by the PC (hub_control.py) from presence_hold.SCRIPT; absent with an older Manager. */
    static final String PRESENCE_HOLD_FILE = "/data/local/tmp/pfdm-hub-presence-hold.sh";
    static final long PRESENCE_RETRY_MS = 30000;
    /** After the app opens Steam Link, look for it this often, for this long (the keeper must be there before an image). */
    static final long EXPECT_MS = 15000, EXPECT_PAUSE_MS = 250;

    private volatile String steamLink = "unknown";
    private volatile String keeper = "absent";
    private volatile String presenceHold = "off";
    private volatile String wifi = "off";
    private volatile long expectUntil;
    private Process ownKeeper;
    private String ownKeeperPid;
    private Process ownPresenceHold;
    private OutputStream ownPresenceInput;
    private String ownPresencePid;
    private long presenceRetryAt;

    SteamLinkGuard() {
        trimLog();
    }

    /** The keepers append to this log: it starts again when it passes 64 KB, at the helper's start and before each keeper. */
    static void trimLog() {
        File log = new File(KEEPER_LOG);
        if (log.length() > 65536) log.delete();
    }

    String describe() { return "steamlink=" + steamLink + " guard=on keeper=" + keeper + " presence=" + presenceHold + " wifi=" + wifi; }

    /**
     * Fast Wi-Fi follows Steam Link. A failure here (the reflection to the Wi-Fi service) must not stop the rest of the guard's
     * turn: moving the task and closing the permission request do not depend on it.
     */
    private void wifi(boolean on) {
        try {
            HubShell.autoWifi(on);
            wifi = on ? "on" : "off";
        } catch (Throwable failed) {
            wifi = "failed";
        }
    }

    /** While Steam Link is missing or its answers are switched off, how often to look again. Not more: each look costs a package dump. */
    static long askAgainMs = 60000;

    /** The app asked for the answers by hand: what that came to is what the app shows next (SteamLinkRules.stateOf). */
    void answered(String result) { steamLink = SteamLinkRules.stateOf(result); }

    /** The app just asked to open Steam Link: look for it at once, so its keeper starts before the first image. */
    void expect() { expectUntil = now() + EXPECT_MS; }

    /** The person's switch for one of these fixes (FixSwitches; on unless the PC wrote it off). */
    static boolean fix(String name) { return FixSwitches.on(HubShell.read(FixSwitches.FILE), name); }
    static boolean fix(String name, boolean defaultOn) { return FixSwitches.on(HubShell.read(FixSwitches.FILE), name, defaultOn); }

    /** Grant what Steam Link would ask for. "absent" when it is not installed, else how many were granted. */
    static String answer() throws Exception {
        String dump = HubShell.run("dumpsys", "package", SteamLinkRules.PACKAGE);
        if (!dump.contains("Package [" + SteamLinkRules.PACKAGE + "]")) return "absent";
        if (!fix(FixSwitches.ANSWER_PERMISSIONS)) return "granted=0 switched_off";
        List<String> missing = SteamLinkRules.unanswered(dump);
        for (String name : missing) HubShell.run("pm", "grant", SteamLinkRules.PACKAGE, name);
        if (missing.isEmpty()) return "granted=0";
        // pm grant's own answer is not read: the package says what is still unanswered.
        int left = SteamLinkRules.unanswered(HubShell.run("dumpsys", "package", SteamLinkRules.PACKAGE)).size();
        return "granted=" + (missing.size() - left) + (left > 0 ? " failed=" + left : "");
    }

    /**
     * How long, from the moment the helper first sees a Steam Link, it leaves the Manager to start its own keeper before
     * starting the helper's. The Manager's watch looks every 3 s and starts its keeper at once; the first picture comes
     * later (the PC chooser, then SteamVR). The keeper script also looks back in Steam Link's log for a picture already
     * shown, so a keeper started a few seconds late still knows it.
     */
    static final long MANAGER_GRACE_MS = 6000;
    private String seenPid;
    private long seenAt;

    /** "<pid> <command line>" for every process this (shell) user can see, the NULs of each command line as spaces. */
    static String processes() {
        StringBuilder out = new StringBuilder();
        File[] all = new File("/proc").listFiles();
        if (all == null) return "";
        for (File f : all) {
            String name = f.getName();
            if (!name.matches("[0-9]+")) continue;
            try {
                byte[] raw = Files.readAllBytes(new File(f, "cmdline").toPath());
                if (raw.length == 0) continue;
                String line = new String(raw, StandardCharsets.UTF_8).replace('\0', ' ').replace('\n', ' ').trim();
                out.append(name).append(' ').append(line).append('\n');
            } catch (Throwable gone) { }
        }
        return out.toString();
    }

    /**
     * One keeper for this Steam Link process, the Manager's first (SteamLinkRules.keeperStep): the helper waits
     * MANAGER_GRACE_MS for the Manager's (its watch, "guard", or PC VR Direct's, "pcvr"), starts its own ("hub") only
     * when none appeared, and ends every process of its own (shells and logcat) when one of the Manager's is there.
     * "on" when one runs, "waiting", "absent" when the PC left no keeper script, "failed", or "off" (switched off).
     */
    synchronized String keep(String pid) {
        if (!fix(FixSwitches.KEEPER)) return "off";
        try {
            if (!pid.equals(seenPid)) { seenPid = pid; seenAt = now(); }
            String listing = processes();
            boolean managers = false;
            for (String owner : SteamLinkRules.OTHER_KEEPERS) {
                if (!SteamLinkRules.keeperProcesses(listing, owner, pid).isEmpty()) { managers = true; break; }
            }
            java.util.List<String> ours = SteamLinkRules.keeperProcesses(listing, SteamLinkRules.KEEPER_OWNER, pid);
            boolean oursAlive = !ours.isEmpty() || (ownKeeper != null && pid.equals(ownKeeperPid) && ownKeeper.isAlive());
            switch (SteamLinkRules.keeperStep(managers, oursAlive, now() - seenAt < MANAGER_GRACE_MS)) {
                case "stop":
                    if (ownKeeper != null) {
                        ownKeeper.destroy();
                        try { ownKeeper.waitFor(1, java.util.concurrent.TimeUnit.SECONDS); } catch (InterruptedException ignored) { }
                        if (ownKeeper.isAlive()) {
                            ownKeeper.destroyForcibly();
                            try { ownKeeper.waitFor(1, java.util.concurrent.TimeUnit.SECONDS); } catch (InterruptedException ignored) { }
                        }
                        try { ownKeeper.getOutputStream().close(); } catch (Throwable ignored) { }
                        try { ownKeeper.getInputStream().close(); } catch (Throwable ignored) { }
                        try { ownKeeper.getErrorStream().close(); } catch (Throwable ignored) { }
                    }
                    ownKeeper = null;
                    if (!ours.isEmpty()) {
                        java.util.List<String> kill = new java.util.ArrayList<>();
                        kill.add("kill");
                        kill.addAll(ours);
                        HubShell.run(kill.toArray(new String[0]));
                    }
                    return "on";
                case "none":
                case "keep":
                    return "on";
                case "wait":
                    return "waiting";
                default:
                    break;
            }
            File file = new File(KEEPER_FILE);
            if (!file.isFile()) return "absent";
            String script = SteamLinkRules.keeperScript(new String(Files.readAllBytes(file.toPath()), StandardCharsets.US_ASCII), pid);
            if (script == null) return "absent";
            trimLog();
            // The script ends by itself when its Steam Link ends; it outlives this helper on purpose (`hub stop`
            // during a Steam Link session must not leave that session unprotected).
            ownKeeper = new ProcessBuilder("sh", "-c", script).redirectErrorStream(true)
                    .redirectOutput(ProcessBuilder.Redirect.appendTo(new File(KEEPER_LOG))).start();
            ownKeeperPid = pid;
            return "on";
        } catch (Throwable error) {
            return "failed";
        }
    }

    /** Release our presence hold cleanly so the script's EXIT trap restores the presence sensor. */
    synchronized void stopPresenceHold() {
        Process proc = ownPresenceHold;
        OutputStream input = ownPresenceInput;
        ownPresenceHold = null;
        ownPresenceInput = null;
        ownPresencePid = null;
        if (input != null) {
            try { input.write("RELEASE\n".getBytes(StandardCharsets.US_ASCII)); input.flush(); } catch (Throwable ignored) { }
            try { input.close(); } catch (Throwable ignored) { }
        }
        if (proc != null) {
            try { proc.waitFor(5, java.util.concurrent.TimeUnit.SECONDS); } catch (InterruptedException ignored) { }
            if (proc.isAlive()) {
                proc.destroy();
                try { proc.waitFor(2, java.util.concurrent.TimeUnit.SECONDS); } catch (InterruptedException ignored) { }
            }
            try { proc.getInputStream().close(); } catch (Throwable ignored) { }
            try { proc.getErrorStream().close(); } catch (Throwable ignored) { }
        }
    }

    /** Called from HubShell's shutdown hook (`hub stop` / SIGTERM): release any active presence hold at once. */
    synchronized void shutdown() {
        stopPresenceHold();
        presenceHold = "off";
    }

    /**
     * Presence hold (steamlink_presence_hold) with the Manager closed: holds the presence sensor off via PRESENCE_HOLD_FILE
     * while Steam Link runs, feeding KEEPALIVE every loop turn (<= 3 s). Fail-closed when the switch is absent or off,
     * never competes with the Manager's guard hold or a session/PC VR Direct keep-awake lease, and restores on RELEASE,
     * Steam Link exit, or helper death (pipe EOF / 20 s keepalive timeout).
     */
    synchronized String holdPresence(String pid) {
        if (ownPresenceHold != null && (!pid.equals(ownPresencePid) || !ownPresenceHold.isAlive())) {
            boolean diedForSamePid = pid.equals(ownPresencePid) && !ownPresenceHold.isAlive();
            stopPresenceHold();
            if (diedForSamePid) presenceRetryAt = now() + PRESENCE_RETRY_MS;
        }
        boolean on = fix(FixSwitches.PRESENCE_HOLD, false);
        try {
            if (!pid.equals(seenPid)) { seenPid = pid; seenAt = now(); }
            boolean others = on && SteamLinkRules.presenceHoldOthersActive(processes());
            boolean oursAlive = ownPresenceHold != null && pid.equals(ownPresencePid) && ownPresenceHold.isAlive();
            switch (SteamLinkRules.presenceStep(on, others, oursAlive, now() - seenAt < MANAGER_GRACE_MS)) {
                case "off":
                    return "off";
                case "stop":
                    stopPresenceHold();
                    return on ? "other" : "off";
                case "none":
                    return "other";
                case "keep":
                    try {
                        ownPresenceInput.write("KEEPALIVE\n".getBytes(StandardCharsets.US_ASCII));
                        ownPresenceInput.flush();
                        return "on";
                    } catch (Throwable broken) {
                        stopPresenceHold();
                        presenceRetryAt = now() + PRESENCE_RETRY_MS;
                        return "failed";
                    }
                case "wait":
                    return "waiting";
                default:
                    break;
            }
            if (now() < presenceRetryAt) return "waiting";
            File file = new File(PRESENCE_HOLD_FILE);
            if (!file.isFile()) return "absent";
            Process proc = new ProcessBuilder("sh", PRESENCE_HOLD_FILE, pid).redirectErrorStream(true).start();
            ownPresenceHold = proc;
            ownPresenceInput = proc.getOutputStream();
            ownPresencePid = pid;
            final InputStream out = proc.getInputStream();
            Thread drain = new Thread(new Runnable() {
                public void run() {
                    byte[] buf = new byte[256];
                    try { while (out.read(buf) >= 0) { } } catch (Throwable ignored) { }
                    finally { try { out.close(); } catch (Throwable ignored) { } }
                }
            });
            drain.setDaemon(true);
            drain.start();
            return "on";
        } catch (Throwable error) {
            stopPresenceHold();
            presenceRetryAt = now() + PRESENCE_RETRY_MS;
            return "failed";
        }
    }

    public void run() {
        String process = null;
        long since = 0, good = -1, blocked = -1;
        boolean settled = false;
        long askedAt = 0;       // 0: not asked yet
        Set<String> moved = new HashSet<>(), closed = new HashSet<>();
        while (true) {
            long pause = 3000;
            try {
                // During restart pidof can report both processes. Keep watching the first one.
                String pid = HubShell.run("pidof", SteamLinkRules.PACKAGE).trim().split("\\s+", 2)[0];
                if (!pid.matches("[0-9]+")) {
                    process = null;
                    stopPresenceHold();
                    presenceRetryAt = 0;
                    presenceHold = fix(FixSwitches.PRESENCE_HOLD, false)
                            ? (new File(PRESENCE_HOLD_FILE).isFile() ? "ready" : "absent") : "off";
                    wifi(false);
                    keeper = new File(KEEPER_FILE).isFile() ? "ready" : "absent";
                    // Not there, or switched off: it can be installed, or switched on, at any moment.
                    boolean again = (steamLink.equals("absent") || steamLink.equals("switched_off")) && now() - askedAt >= askAgainMs;
                    if (askedAt == 0 || again) {
                        askedAt = Math.max(1, now());
                        steamLink = SteamLinkRules.stateOf(answer());
                    }
                    if (now() < expectUntil) pause = EXPECT_PAUSE_MS;
                } else {
                    expectUntil = 0;
                    keeper = keep(pid);
                    presenceHold = holdPresence(pid);
                    wifi(true);
                    if (!pid.equals(process)) {
                        process = pid; since = now(); settled = false; moved.clear(); good = -1; blocked = -1; closed.clear();
                    }
                    if (!settled) {
                        pause = now() - since < SteamLinkRules.STARTING_SECONDS * 1000L ? 1000 : 10000;
                        String verdict = SteamLinkRules.look(HubShell.run("dumpsys", "activity", "activities"));
                        if (verdict.equals("settled")) {
                            if (good < 0) good = now();
                            settled = now() - good >= SteamLinkRules.SETTLED_SECONDS * 1000L;
                        } else {
                            good = -1;
                        }
                        if (verdict.startsWith("blocked:")) {
                            if (blocked < 0) blocked = now();
                            String task = verdict.substring(8);
                            if (now() - blocked >= SteamLinkRules.BLOCKED_SECONDS * 1000L && fix(FixSwitches.CLOSE_PERMISSION_REQUEST) && closed.add(task)) {
                                HubShell.run("am", "force-stop", SteamLinkRules.PERMISSION_PACKAGE);
                            }
                        } else {
                            blocked = -1;
                        }
                        if (verdict.startsWith("move:")) {
                            String[] parts = verdict.split(":");
                            if (fix(FixSwitches.MOVE_TASK) && moved.add(parts[1])) HubShell.run("am", "display", "move-stack", parts[1], "0");
                        }
                    }
                }
            } catch (Throwable error) {
                askedAt = 0;
            }
            if (ownPresenceHold != null && pause > 3000) pause = 3000;
            try { Thread.sleep(pause); } catch (InterruptedException stop) { stopPresenceHold(); return; }
        }
    }

    private static long now() { return System.nanoTime() / 1000000L; }
}
