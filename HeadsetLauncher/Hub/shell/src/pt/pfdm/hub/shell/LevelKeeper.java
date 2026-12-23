package pt.pfdm.hub.shell;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.concurrent.TimeUnit;

/**
 * Level headset view inside the headset: keeps the Manager's own view-keeper running with the chosen roll
 * (HeadsetLauncher/StandaloneControl/native/view_keeper.cpp, the same program the Manager's sessions start).
 *
 * The view-keeper deletes its own file when it ends, so each start runs a fresh copy of the master copy the PC
 * installed. It is fed a keep-alive line every two seconds and stops with STOP, putting the view back.
 * A Manager session starts its own view-keeper: while another one runs, this one stays stopped (two would write
 * the same pose), and starts again when the other has gone. The choice is kept in a file and survives a restart
 * of this helper; the headset's own restart clears the view anyway.
 *
 * One choice for the app here and the Manager on the PC: the file is the choice. The app writes it through
 * this class; the Manager writes it when the person changes the level on the PC, and this class reads it again every two
 * seconds, so the last change, made in either place, is the one in force.
 */
final class LevelKeeper implements Runnable {
    static final String MASTER = "/data/local/tmp/pfdm-hub-view-keeper";
    static final String CONF = "/data/local/tmp/pfdm-hub-level.conf";
    private static final String COPY_PREFIX = "/data/local/tmp/pfdm-view-hub-";

    // volatile: ping (describe) must not wait for a change in progress, which can take seconds
    private volatile String mode = "off", degrees = "0.0";
    private Process process;
    private OutputStream input;
    private String copy;
    private volatile String state = "stopped";
    private int starts, failures;
    private long retryAt;

    LevelKeeper() {
        // A copy left by a headset restart never deleted itself: none of ours runs yet, so remove them.
        try (java.nio.file.DirectoryStream<java.nio.file.Path> left =
                     Files.newDirectoryStream(Paths.get("/data/local/tmp"), "pfdm-view-hub-*")) {
            for (java.nio.file.Path path : left) Files.deleteIfExists(path);
        } catch (Throwable ignored) { }
        Ops.Request saved = savedChoice();
        if (saved != null) {
            mode = saved.mode;
            degrees = saved.degrees;
        }
    }

    /** The choice in the file, or null when there is none (or it is not one). */
    private static Ops.Request savedChoice() {
        try {
            return Ops.levelFromFile(new String(Files.readAllBytes(Paths.get(CONF)), StandardCharsets.US_ASCII));
        } catch (Throwable none) {
            return null;
        }
    }

    /** The Manager wrote the file since this helper last looked: that choice, made later than this one, is now the one in force. */
    private void adoptFile() throws Exception {
        Ops.Request saved = savedChoice();
        if (saved == null || Ops.sameLevel(mode, degrees, saved)) return;
        mode = saved.mode;
        degrees = saved.degrees;
        failures = 0;
        retryAt = 0;
        change();
    }

    String describe() { return mode + ":" + degrees + " level_state=" + state; }

    /** When the helper is stopped (the PC's kill): put the view back and delete the running copy. */
    synchronized void shutdown() { stop(); }

    synchronized String set(String newMode, String newDegrees) throws Exception {
        mode = newMode;
        degrees = newDegrees;
        failures = 0;
        retryAt = 0;
        Files.write(Paths.get(CONF), (mode + " " + degrees + "\n").getBytes(StandardCharsets.US_ASCII));
        change();
        return describe();
    }

    /** A new choice: off puts the view back; with a view-keeper running the new angle goes to it as one ROLL line, so the view
     *  moves straight to it. Otherwise each change gave a short move the other way first, because STOP put the
     *  view back and a new copy levelled it again. Without a live view-keeper (or if writing to it fails) a copy starts. */
    private void change() throws Exception {
        if (mode.equals("off")) { stop(); return; }
        if (process != null && process.isAlive() && input != null) {
            try {
                input.write(Ops.rollLine(mode, degrees).getBytes(StandardCharsets.US_ASCII));
                input.flush();
                return;
            } catch (Throwable broken) { /* a broken pipe: start a fresh copy below */ }
        }
        stop();
        start();
    }

    /** Every two seconds: keep-alive, and step aside while another view-keeper (a Manager session) runs. */
    public void run() {
        while (true) {
            try {
                Thread.sleep(2000);
                synchronized (this) {
                    adoptFile();
                    if (mode.equals("off")) continue;
                    boolean other = otherViewKeeper();
                    if (other && process != null) { stop(); state = "paused"; }
                    else if (!other && (process == null || !process.isAlive())) {
                        long now = System.nanoTime() / 1000000L;
                        if (now >= retryAt) {
                            start();
                            // "unavailable" is a start that failed: wait longer each time (4 s, 8 s ... 5 min) instead of every 2 s.
                            failures = state.equals("unavailable") ? failures + 1 : 0;
                            retryAt = now + Ops.retryDelayMs(failures);
                        }
                    }
                    else if (process != null) { input.write('\n'); input.flush(); }
                }
            } catch (Throwable ignored) { }
        }
    }

    private boolean otherViewKeeper() throws Exception {
        String own = copy == null ? null : copy.substring(copy.lastIndexOf('/') + 1);
        return Ops.otherViewKeeper(HubShell.run("ps", "-A", "-o", "ARGS"), own);
    }

    private void start() throws Exception {
        if (!Files.exists(Paths.get(MASTER))) { state = "unavailable"; return; }
        if (otherViewKeeper()) { state = "paused"; return; }
        copy = COPY_PREFIX + (++starts);
        HubShell.run("cp", MASTER, copy);
        HubShell.run("chmod", "755", copy);
        String serial = HubShell.run("getprop", "ro.serialno").trim();
        // max seconds 0 (until STOP), this headset's serial, no drift correction (that is for a headset resting), roll.
        process = new ProcessBuilder(copy, "0", serial, "0", Ops.rollCode(mode), degrees).redirectErrorStream(true).start();
        input = process.getOutputStream();
        final BufferedReader out = new BufferedReader(new InputStreamReader(process.getInputStream(), StandardCharsets.US_ASCII));
        final String[] first = {null};
        Thread reader = new Thread(new Runnable() {
            public void run() {
                try {
                    String line;
                    while ((line = out.readLine()) != null) {
                        if (first[0] == null && (line.startsWith("VIEW_READY") || line.startsWith("VIEW_UNAVAILABLE"))) {
                            synchronized (first) { first[0] = line; first.notifyAll(); }
                        }
                    }
                } catch (Throwable ignored) { }
                synchronized (first) { if (first[0] == null) first[0] = "ENDED"; first.notifyAll(); }
            }
        });
        reader.setDaemon(true);
        reader.start();
        synchronized (first) { if (first[0] == null) first.wait(5000); }
        state = first[0] != null && first[0].startsWith("VIEW_READY") ? "running" : "unavailable";
        if (!state.equals("running")) { stop(); state = "unavailable"; }
    }

    private void stop() {
        if (process == null) { state = "stopped"; return; }
        try { input.write("STOP\n".getBytes(StandardCharsets.US_ASCII)); input.flush(); } catch (Throwable ignored) { }
        try { if (!process.waitFor(5, TimeUnit.SECONDS)) process.destroyForcibly(); } catch (Throwable ignored) { }
        try { HubShell.run("rm", "-f", copy); } catch (Throwable ignored) { }
        process = null;
        input = null;
        state = "stopped";
    }
}
