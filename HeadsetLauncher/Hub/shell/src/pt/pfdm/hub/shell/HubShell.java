package pt.pfdm.hub.shell;

import android.content.ComponentName;
import android.content.Intent;
import android.net.Credentials;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Binder;
import android.os.IBinder;
import java.io.Closeable;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;

/**
 * The shell-user helper of the PFDM Manager app in the headset (pt.pfdm.hub).
 *
 * Started by the PC:  app_process -cp /data/local/tmp/pfdm-hub-shell.jar / pt.pfdm.hub.shell.HubShell
 * It runs as the shell user until the headset restarts or `stop` arrives from the PC side (`kill`).
 *
 * The app talks to it over a local socket in the abstract namespace. Every connection is checked with the
 * kernel's peer credentials: only the UID of pt.pfdm.hub is answered; any other app is disconnected without a
 * reply. Then each side proves the secret the PC left for both, which never travels (Ops.proof, Ops.authorised). Only the operations in
 * Ops are accepted, each validated there before anything reaches Android.
 */
public final class HubShell {
    public static final String SOCKET = "pfdm.hub.v1";
    public static final String APP = "pt.pfdm.hub";
    private static final int WIFI_MODE_FULL_LOW_LATENCY = 4;
    private static final int CLIENT_TIMEOUT_MS = 5000;
    private static final java.util.concurrent.ExecutorService WORKERS = java.util.concurrent.Executors.newFixedThreadPool(8, r -> {
        Thread t = new Thread(r);
        t.setDaemon(true);
        return t;
    });

    private static Object wifi;
    private static volatile Binder wifiToken;   // read by ping without waiting for another operation
    private static Binder autoToken;
    private static final Object AUTO = new Object();
    static LevelKeeper level;
    static SteamLinkGuard guard;
    static ReopenWatch reopen;
    static String secret;
    /** vr_tracking_enabled, for Fix tracking (fixed key, fixed values: TrackingFix only writes 0 and 1). */
    static final TrackingFix.Settings SETTINGS = new TrackingFix.Settings() {
        public String get() throws Exception { return run("settings", "get", "system", "vr_tracking_enabled"); }
        public void put(String value) throws Exception { run("settings", "put", "system", "vr_tracking_enabled", value); }
    };
    static final TrackingFix.Mark TRACKING_MARK = new TrackingFix.Mark() {
        private final java.io.File file = new java.io.File("/data/local/tmp/pfdm-hub-tracking.mark");
        public boolean there() { return file.exists(); }
        public void set() throws Exception { try (java.io.FileOutputStream out = new java.io.FileOutputStream(file)) { out.write('0'); out.getFD().sync(); } }
        public void clear() { file.delete(); }
    };
    /** The runtime's own report of the tracking mode, which Fix tracking waits for (fixed command, no argument from a request). */
    static final TrackingFix.Runtime RUNTIME = () -> homeReady() ? run("dumpsys", "vrruntimeservice_native", "-d") : "";

    // Same cold-start interval as simulated_session. A restart can also happen between
    // mode readings. Skip that sample without delaying restoration of the tracking setting.
    private static boolean homeReady() throws Exception {
        String processes = run("ps", "-A", "-o", "NAME,ETIME");
        for (String line : processes.split("\n")) {
            String[] fields = line.trim().split("\\s+");
            if (fields.length != 2 || !fields[0].equals("com.yvr.spatialhome")) continue;
            String age = fields[1];  // Android ps: [[days-]hh:]mm:ss
            return age.matches("(?:[0-9]+-)?(?:[0-9]+:)?[0-5][0-9]:[0-5][0-9]")
                    && !age.matches("(?:0+-)?(?:0+:)?00:0[0-7]");
        }
        return false;
    }
    private static final java.security.SecureRandom RANDOM = new java.security.SecureRandom();

    public static void main(String[] args) throws Exception {
        int appUid = Ops.uidOf(run("cmd", "package", "list", "packages", "-U", APP), APP);
        if (appUid < 10000) {
            System.out.println("PFDM_HUB error app_not_installed");
            System.exit(2);
        }
        secret = Ops.secret(read(Ops.TOKEN_FILE));
        if (secret == null) {
            System.out.println("PFDM_HUB error no_secret");
            System.exit(4);
        }
        // The door the app uses is TCP on 127.0.0.1: the SELinux policy refuses it the abstract socket.
        // Without that door the helper is no use, so it ends here and says why; so does a second helper.
        // The abstract door is a spare.
        if (!startLoopback(appUid)) {
            System.out.println("PFDM_HUB error port_in_use 127.0.0.1:" + Ops.TCP_PORT + " (another helper or another app)");
            System.exit(3);
            return;
        }
        LocalServerSocket server = null;
        try {
            server = new LocalServerSocket(SOCKET);
        } catch (java.io.IOException taken) {
            System.out.println("PFDM_HUB abstract_unavailable " + taken);
        }
        sweepLeftovers();
        restoreWifi();
        level = new LevelKeeper();
        guard = new SteamLinkGuard();
        reopen = new ReopenWatch();
        // `hub stop` sends SIGTERM: the view-keeper gets its STOP (the view goes back), its copy is deleted, and any presence hold is released.
        Runtime.getRuntime().addShutdownHook(new Thread(new Runnable() {
            public void run() { if (TrackingFix.putBack(SETTINGS)) TRACKING_MARK.clear(); level.shutdown(); guard.shutdown(); }
        }));
        for (Runnable job : new Runnable[]{level, guard, reopen}) {
            Thread t = new Thread(job);
            t.setDaemon(true);
            t.start();
        }
        try {
            Files.write(Paths.get(Ops.READY_FILE), ("check=" + Ops.check(secret) + "\n").getBytes(StandardCharsets.US_ASCII));
        } catch (Throwable unwritten) {
            System.out.println("PFDM_HUB ready_file_unwritten " + unwritten);
        }
        System.out.println("PFDM_HUB ready version=" + Ops.VERSION + " app_uid=" + appUid);
        System.out.flush();
        if (server == null) {
            while (true) Thread.sleep(3600000L);   // the TCP door has its own thread
        }
        while (true) {
            final LocalSocket client = server.accept();
            final int uid = appUid;
            WORKERS.execute(new Runnable() {
                public void run() { serve(client, uid); }
            });
        }
    }

    static void serve(LocalSocket client, int appUid) {
        try {
            client.setSoTimeout(CLIENT_TIMEOUT_MS);
            Credentials peer = client.getPeerCredentials();
            if (peer == null || peer.getUid() != appUid) { client.close(); return; }
            answer(client.getInputStream(), client.getOutputStream(), client);
        } catch (Throwable ignored) {
            try { client.close(); } catch (Throwable alsoIgnored) { }
        }
    }

    /**
     * The app's transport, as SELinux does not let an app connect to a socket made by the shell user: TCP on
     * 127.0.0.1 only. The kernel's connection table says which UID opened each connection; only the app's is answered.
     */
    static boolean startLoopback(final int appUid) {
        final ServerSocket server;
        try {
            server = new ServerSocket(Ops.TCP_PORT, 8, InetAddress.getByName("127.0.0.1"));
        } catch (Throwable unavailable) {
            System.out.println("PFDM_HUB loopback_unavailable " + unavailable);
            return false;
        }
        Thread acceptor = new Thread(new Runnable() {
            public void run() {
                while (true) {
                    try {
                        final Socket client = server.accept();
                        WORKERS.execute(new Runnable() {
                            public void run() {
                                try {
                                    client.setSoTimeout(CLIENT_TIMEOUT_MS);
                                    String table = read("/proc/net/tcp") + read("/proc/net/tcp6");
                                    if (Ops.uidOfConnection(table, client.getPort(), Ops.TCP_PORT) != appUid) { client.close(); return; }
                                    answer(client.getInputStream(), client.getOutputStream(), client);
                                } catch (Throwable ignored) {
                                    try { client.close(); } catch (Throwable alsoIgnored) { }
                                }
                            }
                        });
                    } catch (Throwable ignored) { }
                }
            }
        });
        acceptor.setDaemon(true);
        acceptor.start();
        return true;
    }

    /** Session files left by a restart or a crash (Leftovers): nothing runs under their name and they are old. */
    static void sweepLeftovers() {
        try {
            String running = run("ps", "-A", "-o", "ARGS");
            java.io.File[] all = new java.io.File("/data/local/tmp").listFiles();
            if (all == null) return;
            long now = System.currentTimeMillis();
            for (java.io.File file : all) {
                long modified = file.lastModified();
                if (modified > 0 && Leftovers.stale(file.getName(), now - modified, running)) file.delete();
            }
        } catch (Throwable ignored) { }
    }

    static String read(String path) {
        try { return new String(Files.readAllBytes(Paths.get(path)), StandardCharsets.US_ASCII); } catch (Throwable e) { return ""; }
    }

    static void answer(InputStream input, OutputStream out, Closeable client) {
        try {
            // The handshake and ONE request per connection live in Connection (testable on the PC).
            Connection.serve(input, out, secret, RANDOM, request -> execute(request));
        } catch (Throwable ignored) {
        } finally {
            try { client.close(); } catch (Throwable ignored) { }
        }
    }

    static String execute(Ops.Request r) throws Exception {
        // ping never waits for another operation (Fix tracking, a level change...): the app would take a busy helper for a
        // missing one.
        if (r.op.equals("ping")) {
            return Ops.ok("version=" + Ops.VERSION + " wifi_fast=" + (wifiToken != null ? "on" : "off")
                    + " level=" + level.describe() + " " + guard.describe() + " " + reopen.describe());
        }
        return executeLocked(r);
    }

    static synchronized String executeLocked(Ops.Request r) throws Exception {
        switch (r.op) {
            case "level":
                return Ops.ok("level=" + level.set(r.mode, r.degrees));
            case "steamlink_ready": {
                String result = SteamLinkGuard.answer();
                guard.answered(result);
                return Ops.ok(result);
            }
            case "open_steamlink": {
                // The Manager's guarded way, never a shortcut of the app's own: permissions answered first, the guard
                // told to look at once so the keeper watches Steam Link before its first image.
                String answered = SteamLinkGuard.answer();
                guard.answered(answered);
                if (answered.equals("absent")) return Ops.err("absent", "Steam Link is not installed.");
                String gate = SteamLinkRules.keeperGate(SteamLinkGuard.fix(FixSwitches.KEEPER), new java.io.File(SteamLinkGuard.KEEPER_FILE).isFile());
                if (gate != null) return Ops.err(gate, "Steam Link's watch is not in the headset; it was not opened.");
                String component = SteamLinkRules.launcher(run("cmd", "package", "query-activities", "--brief", "-a",
                        "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER"));
                if (component == null) return Ops.err("not_launcher", "Steam Link is not in the app list.");
                guard.expect();
                open2d(Ops.component(component));
                ReopenWatch.appOpened();
                return Ops.ok(guard.describe());
            }
            case "get": {
                Integer value = Ops.settingValue(run("settings", "get", "system", r.key));
                return value == null ? Ops.err("unread", "Could not read the setting.") : Ops.ok(String.valueOf(value));
            }
            case "set": {
                run("settings", "put", "system", r.key, String.valueOf(r.value));
                Integer value = Ops.settingValue(run("settings", "get", "system", r.key));
                if (value == null || value != r.value) return Ops.err("unconfirmed", "The headset did not keep the new value.");
                return Ops.ok(String.valueOf(value));
            }
            case "fix_tracking":
                if (!homeReady()) return Ops.err("home_not_ready", "Wait for Home to finish starting and try again.");
                return TrackingFix.run(SETTINGS, ms -> Thread.sleep(ms), RUNTIME, TRACKING_MARK);
            case "reopen":
                return Ops.ok("reopen=" + ReopenWatch.set(r.on));
            case "wifi_fast":
                return r.on ? wifiOn() : wifiOff();
            case "open_app": {
                String listing = run("cmd", "package", "query-activities", "--brief", "-a", "android.intent.action.MAIN",
                        "-c", "android.intent.category.LAUNCHER");
                if (!Ops.listedLauncher(listing, r.component)) return Ops.err("not_launcher", "That app is not in the app list.");
                open2d(r.component);
                ReopenWatch.appOpened();     // a window that closes next was closed by this (the reopen watch looks longer for the game)
                return Ops.ok(r.component);
            }
            default:
                return Ops.err("unknown", "Unknown operation.");
        }
    }

    /** Restores the person's "Keep Wi-Fi awake" choice after a headset restart, only when they turned it on. */
    static void restoreWifi() {
        if (!Ops.readWifiChoice(Paths.get(Ops.WIFI_FILE))) return;
        try {
            Binder token = acquireLowLatency("pfdm-hub");
            if (token != null) wifiToken = token;
            else System.out.println("PFDM_HUB wifi_restore_refused");
        } catch (Throwable failed) {
            System.out.println("PFDM_HUB wifi_restore_failed " + failed);
        }
    }

    static String wifiOn() throws Exception {
        if (wifiToken == null) {
            Binder token = acquireLowLatency("pfdm-hub");
            if (token == null) return Ops.err("refused", "The headset did not keep Wi-Fi fast.");
            wifiToken = token;
        }
        Ops.writeWifiChoice(Paths.get(Ops.WIFI_FILE), true);
        return Ops.ok("on");
    }

    static Binder acquireLowLatency(String tag) throws Exception {
        if (wifi == null) {
            IBinder binder = (IBinder) Class.forName("android.os.ServiceManager").getMethod("getService", String.class).invoke(null, "wifi");
            wifi = Class.forName("android.net.wifi.IWifiManager$Stub").getMethod("asInterface", IBinder.class).invoke(null, binder);
        }
        Binder token = new Binder();
        Method acquire = wifi.getClass().getMethod("acquireWifiLock", IBinder.class, int.class, String.class, Class.forName("android.os.WorkSource"));
        return Boolean.TRUE.equals(acquire.invoke(wifi, token, WIFI_MODE_FULL_LOW_LATENCY, tag, null)) ? token : null;
    }

    /** Fast Wi-Fi while Steam Link runs: its own lock, separate from the person's Fast Wi-Fi switch. */
    static void autoWifi(boolean on) throws Exception {
        synchronized (AUTO) {   // its own lock: the Steam Link guard never waits for a request
            if (on && autoToken == null) autoToken = acquireLowLatency("pfdm-hub-steamlink");
            if (!on && autoToken != null) {
                wifi.getClass().getMethod("releaseWifiLock", IBinder.class).invoke(wifi, autoToken);
                autoToken = null;
            }
        }
    }

    static String wifiOff() throws Exception {
        if (wifiToken != null) {
            wifi.getClass().getMethod("releaseWifiLock", IBinder.class).invoke(wifi, wifiToken);
            wifiToken = null;
        }
        Ops.writeWifiChoice(Paths.get(Ops.WIFI_FILE), false);
        return Ops.ok("off");
    }

    /** The Home's own door for 2D apps (as HeadsetLauncher/StandaloneControl/native/Open2D.java). */
    static void open2d(String component) throws Exception {
        String[] parts = component.split("/", 2);
        Class<?> util = Class.forName("android.os.YvrCommonUtil");
        Object instance = null;
        for (Method m : util.getDeclaredMethods()) {
            if (m.getName().equals("getInstance") && m.getParameterCount() == 0) { m.setAccessible(true); instance = m.invoke(null); }
        }
        if (instance == null) { Constructor<?> c = util.getDeclaredConstructor(); c.setAccessible(true); instance = c.newInstance(); }
        String home = (String) util.getField("DISPLAY_CLIENT_HOME").get(null);
        Intent intent = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
                .setComponent(new ComponentName(parts[0], parts[1])).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        util.getMethod("startActivityWithClient", Intent.class, String.class).invoke(instance, intent, home);
    }

    /** Runs one fixed program with fixed arguments (no shell, so nothing in a value can become a command), for 20 s at most. */
    static String run(String... command) throws Exception {
        return Exec.run(Exec.DEFAULT_TIMEOUT_MS, command);
    }
}
