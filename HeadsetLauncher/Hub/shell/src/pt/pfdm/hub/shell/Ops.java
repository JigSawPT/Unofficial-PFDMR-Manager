package pt.pfdm.hub.shell;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The closed list of operations the shell process accepts, and the validation of every parameter.
 *
 * Pure Java (no Android classes), so it is tested on the PC. One request is one line of plain text:
 *   ping
 *   get <key>
 *   set <key> <integer>
 *   fix_tracking
 *   wifi_fast on|off
 *   open_app <package>/<full.Activity>
 *   level off | level fixed <degrees> | level follow_head <degrees>     (-2.0 .. 2.0 in 0.5 steps)
 *   steamlink_ready
 *   reopen on|off       (open the app again after a VR game)
 *   open_steamlink      (Steam Link by the Manager's guarded way: permissions answered, keeper watching)
 * Anything else, any extra word, any key outside KEYS and any value outside the key's list or range is refused
 * before it reaches Android. No request can carry a command line: values are integers or a checked component.
 */
public final class Ops {
    public static final String VERSION = "3";
    public static final int MAX_LINE = 300;

    /** A system setting the app may change: its allowed values (a list) or an inclusive range. */
    public static final class Key {
        public final String name;
        public final List<Integer> values;
        public final int min, max;
        Key(String name, List<Integer> values, int min, int max) { this.name = name; this.values = values; this.min = min; this.max = max; }
        public boolean accepts(int value) { return values != null ? values.contains(value) : value >= min && value <= max; }
    }

    public static final Map<String, Key> KEYS;
    static {
        Map<String, Key> keys = new LinkedHashMap<>();
        // Charge limit in percent (the Manager's Headset settings allow 50..100).
        keys.put("yvr_battery_plugin_limit", new Key("yvr_battery_plugin_limit", null, 50, 100));
        KEYS = Collections.unmodifiableMap(keys);
    }

    public static final class Request {
        public final String op;
        public final String key;
        public final int value;
        public final boolean on;
        public final String component;
        /** For level: "off", "fixed" or "follow_head", and the degrees as one-decimal text ("-1.5"). */
        public String mode, degrees;
        Request(String op, String key, int value, boolean on, String component) {
            this.op = op; this.key = key; this.value = value; this.on = on; this.component = component;
        }
    }

    public static final class Refused extends Exception {
        public final String code;
        Refused(String code, String message) { super(message); this.code = code; }
    }

    private Ops() { }

    public static Request parse(String line) throws Refused {
        if (line == null) throw new Refused("empty", "No request.");
        if (line.length() > MAX_LINE) throw new Refused("too_long", "Request too long.");
        for (int i = 0; i < line.length(); i++) {
            char c = line.charAt(i);
            if (c < 0x20 || c > 0x7e) throw new Refused("bad_char", "Only plain ASCII is accepted.");
        }
        String[] w = line.split(" ", -1);
        for (String part : w) if (part.isEmpty()) throw new Refused("bad_spacing", "Words are separated by one space.");
        switch (w[0]) {
            case "ping":
            case "fix_tracking":
            case "steamlink_ready":
            case "open_steamlink":
                if (w.length != 1) throw new Refused("arguments", w[0] + " takes no arguments.");
                return new Request(w[0], null, 0, false, null);
            case "get": {
                if (w.length != 2) throw new Refused("arguments", "get takes one key.");
                return new Request("get", key(w[1]).name, 0, false, null);
            }
            case "set": {
                if (w.length != 3) throw new Refused("arguments", "set takes a key and a value.");
                Key key = key(w[1]);
                int value = integer(w[2]);
                if (!key.accepts(value)) throw new Refused("value", "Value not allowed for " + key.name + ".");
                return new Request("set", key.name, value, false, null);
            }
            case "wifi_fast":
            case "reopen": {
                if (w.length != 2 || !(w[1].equals("on") || w[1].equals("off"))) throw new Refused("arguments", w[0] + " takes on or off.");
                return new Request(w[0], null, 0, w[1].equals("on"), null);
            }
            case "open_app": {
                if (w.length != 2) throw new Refused("arguments", "open_app takes one component.");
                String target = component(w[1]);
                // Steam Link only by open_steamlink: permissions answered and its keeper watching first.
                // Literal here: Ops stays free of the other classes.
                if (target.startsWith("com.valvesoftware.steamlinkvr/")) throw new Refused("steamlink", "Steam Link opens with open_steamlink.");
                return new Request("open_app", null, 0, false, target);
            }
            case "level": {
                Request r = new Request("level", null, 0, false, null);
                if (w.length == 2 && w[1].equals("off")) { r.mode = "off"; r.degrees = "0.0"; return r; }
                if (w.length != 3 || !(w[1].equals("fixed") || w[1].equals("follow_head"))) {
                    throw new Refused("arguments", "level takes off, or fixed / follow_head and degrees.");
                }
                r.mode = w[1];
                r.degrees = degrees(w[2]);
                return r;
            }
            default:
                throw new Refused("unknown", "Unknown operation.");
        }
    }

    /**
     * The choice a level file holds ("off 0.0", "fixed 1.5", "follow_head -2.0"), or null when it holds none (missing, empty, anything
     * else). The file is the one choice for the app in the headset and for the Manager on the PC: the Manager writes it
     * too, and the helper reads it again when it changes. Pure Java, tested on the PC.
     */
    public static Request levelFromFile(String text) {
        if (text == null) return null;
        String line = text.trim();
        if (line.isEmpty() || line.indexOf('\n') >= 0) return null;
        try {
            return parse(line.equals("off") || line.startsWith("off ") ? "level off" : "level " + line);
        } catch (Refused notAChoice) {
            return null;
        }
    }

    /** Whether the helper already has this choice (the degrees do not matter while it is off). */
    public static boolean sameLevel(String mode, String degrees, Request wanted) {
        return wanted != null && wanted.mode.equals(mode) && (mode.equals("off") || wanted.degrees.equals(degrees));
    }

    /** Level headset view degrees: -2.0 .. 2.0 in 0.5 steps, as the Manager's control (session_options.snap_level_degrees). */
    public static String degrees(String text) throws Refused {
        if (!text.matches("-?[0-2](\\.[05])?")) throw new Refused("value", "Degrees go from -2 to 2 in half steps.");
        double value = Double.parseDouble(text);
        if (Math.abs(value) > 2.0) throw new Refused("value", "Degrees go from -2 to 2 in half steps.");
        if (value == 0.0) value = 0.0;
        return String.format(java.util.Locale.ROOT, "%.1f", value);
    }

    /** The view-keeper's roll code for a level mode (HeadsetLauncher/Mouse/owner.py ROLL_MODE_CODES). */
    /** One change of Level headset view for a view-keeper that runs (view_keeper.cpp reads it while it runs; the
     *  Manager's sessions send the same through CONFIG). */
    public static String rollLine(String mode, String degrees) {
        return "ROLL mode=" + rollCode(mode) + " deg=" + degrees + "\n";
    }

    public static String rollCode(String mode) {
        return mode.equals("fixed") ? "1" : mode.equals("follow_head") ? "2" : "0";
    }

    static Key key(String name) throws Refused {
        Key key = KEYS.get(name);
        if (key == null) throw new Refused("key", "This setting cannot be changed here.");
        return key;
    }

    static int integer(String text) throws Refused {
        if (!text.matches("-?[0-9]{1,6}")) throw new Refused("value", "Not a whole number.");
        return Integer.parseInt(text);
    }

    /** package/full.Class: Java identifiers joined by dots; the class is a full name (the 2D service does not expand ".X"). */
    public static String component(String text) throws Refused {
        String ident = "[A-Za-z_][A-Za-z0-9_]*";
        String pkg = ident + "(\\." + ident + ")+";
        String cls = ident + "(\\." + ident + ")+(\\$" + ident + ")*";
        if (!text.matches(pkg + "/" + cls)) throw new Refused("component", "Not a full app component.");
        return text;
    }

    /** The integer a "settings get" printed, or null for null / anything else. */
    public static Integer settingValue(String printed) {
        if (printed == null) return null;
        String text = printed.trim();
        return text.matches("-?[0-9]{1,6}") ? Integer.valueOf(text) : null;
    }

    /** As settingValue, for a setting whose default in the headset is known: "null" (never written) is that default. */
    public static Integer settingValue(String printed, int headsetDefault) {
        return printed != null && printed.trim().equals("null") ? Integer.valueOf(headsetDefault) : settingValue(printed);
    }

    /** The last "TrackingMode: <word>" line of the runtime's report (lower case as the headset prints it), or null. */
    public static String trackingMode(String report) {
        if (report == null) return null;
        java.util.regex.Matcher found = java.util.regex.Pattern.compile("(?m)^\\s*TrackingMode: (\\w+)").matcher(report);
        String mode = null;
        while (found.find()) mode = found.group(1);
        return mode;
    }

    /** The UID of a package from "cmd package list packages -U <package>" output, or -1. */
    public static int uidOf(String listing, String packageName) {
        for (String line : listing.split("\n")) {
            String t = line.trim();
            String prefix = "package:" + packageName + " uid:";
            if (t.startsWith(prefix)) {
                String rest = t.substring(prefix.length()).split("[ ,]")[0];
                if (rest.matches("[0-9]{1,9}")) return Integer.parseInt(rest);
            }
        }
        return -1;
    }

    /**
     * True when "ps -A -o ARGS" lists a view-keeper other than ours (ownName, or null). On the headset ps shows the
     * program name without its folder (e.g. "pfdm-view-<session>-<pid> 0 SERIAL 1 1 0.0").
     */
    public static boolean otherViewKeeper(String psArgs, String ownName) {
        for (String line : psArgs.split("\n")) {
            String first = line.trim().split(" ")[0];
            String name = first.substring(first.lastIndexOf('/') + 1);
            if (name.startsWith("pfdm-view-") && !name.equals(ownName)) return true;
        }
        return false;
    }

    /**
     * How long LevelKeeper waits before it starts the view-keeper again after this many failed starts in a row: 4 s, doubling,
     * up to 5 minutes (the view-keeper ends at once while the tracking ring is not up).
     */
    public static long retryDelayMs(int failures) {
        if (failures <= 0) return 0;
        return Math.min(300000L, 2000L << Math.min(failures, 20));
    }

    /** Loopback port of the app's transport (SELinux refuses the app the local socket). Below 32768, the start of Linux's ephemeral range. */
    public static final int TCP_PORT = 17181;

    /**
     * The UID that owns the loopback connection from clientPort to serverPort, read from /proc/net/tcp or tcp6
     * (columns: sl local_address rem_address st ... uid ...); -1 when no such line. Addresses are hex "IP:PORT".
     */
    public static int uidOfConnection(String procNetTcp, int clientPort, int serverPort) {
        for (String line : procNetTcp.split("\n")) {
            String[] f = line.trim().split("\\s+");
            if (f.length < 8 || !f[1].contains(":") || !f[2].contains(":")) continue;
            try {
                int local = Integer.parseInt(f[1].substring(f[1].lastIndexOf(':') + 1), 16);
                int remote = Integer.parseInt(f[2].substring(f[2].lastIndexOf(':') + 1), 16);
                if (f[3].equals("01") && local == clientPort && remote == serverPort && loopback(f[1]) && loopback(f[2])) return Integer.parseInt(f[7]);
            } catch (NumberFormatException ignored) { }
        }
        return -1;
    }

    static boolean loopback(String hexAddress) {
        String ip = hexAddress.substring(0, hexAddress.lastIndexOf(':')).toUpperCase();
        return ip.equals("0100007F") || ip.equals("0000000000000000FFFF00000100007F") || ip.equals("00000000000000000000000001000000");
    }

    /** Where the PC leaves the helper its copy of the secret (shell user only, mode 600). */
    public static final String TOKEN_FILE = "/data/local/tmp/pfdm-hub-token";

    /*
     * Each side proves it knows the secret the PC left for both, and the secret itself never travels (another app may hold 127.0.0.1:17181
     * before the helper, and must get neither the secret nor a request).
     * After the UID check:
     *   app    -> "hi <nonceA>"                                  (32 hex digits)
     *   helper -> "proof <HMAC(secret, "helper " + nonceA)> <nonceH>"
     *   app    -> "auth <HMAC(secret, "app " + nonceH)>"         only if the proof is right; then the requests.
     * HMAC-SHA256 in hex; compared in constant time. The app's side is pt.pfdm.hub.Handshake.
     */

    /** 16 random bytes in hex. */
    public static String nonce(java.security.SecureRandom random) {
        byte[] b = new byte[16];
        random.nextBytes(b);
        return hex(b);
    }

    public static String hmac(String secret, String text) {
        try {
            javax.crypto.Mac mac = javax.crypto.Mac.getInstance("HmacSHA256");
            mac.init(new javax.crypto.spec.SecretKeySpec(secret.getBytes(java.nio.charset.StandardCharsets.US_ASCII), "HmacSHA256"));
            return hex(mac.doFinal(text.getBytes(java.nio.charset.StandardCharsets.US_ASCII)));
        } catch (java.security.GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
    }

    static String hex(byte[] bytes) {
        StringBuilder s = new StringBuilder();
        for (byte b : bytes) s.append(String.format(java.util.Locale.ROOT, "%02x", b & 0xff));
        return s.toString();
    }

    /** The helper's answer to the app's first line, or null (close without a word) when it is not "hi <nonce>". */
    public static String proof(String firstLine, String secret, String helperNonce) {
        if (firstLine == null || secret == null || secret.length() < 32 || !firstLine.matches("hi [0-9a-f]{32}")) return null;
        return "proof " + hmac(secret, "helper " + firstLine.substring(3)) + " " + helperNonce;
    }

    /** True when the app's second line proves the secret for this connection's helper nonce. */
    public static boolean authorised(String authLine, String secret, String helperNonce) {
        if (authLine == null || secret == null || secret.length() < 32 || !authLine.startsWith("auth ")) return false;
        byte[] given = authLine.substring(5).getBytes(java.nio.charset.StandardCharsets.US_ASCII);
        byte[] wanted = hmac(secret, "app " + helperNonce).getBytes(java.nio.charset.StandardCharsets.US_ASCII);
        return java.security.MessageDigest.isEqual(given, wanted);
    }

    /**
     * Where the helper leaves the fingerprint of the secret it holds in memory ("check=" and the first 16 hex digits of its
     * SHA-256, not the secret): the Manager compares it with the token file and the app, so a helper that holds another secret
     * than the file (a second start overwrote it) is started again.
     */
    public static final String READY_FILE = "/data/local/tmp/pfdm-hub-ready";

    public static String check(String secret) {
        try {
            return hex(java.security.MessageDigest.getInstance("SHA-256").digest(secret.getBytes(java.nio.charset.StandardCharsets.US_ASCII))).substring(0, 16);
        } catch (java.security.GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
    }

    /** The secret in the PC's file: 32 to 128 hex digits, or null. */
    public static String secret(String fileText) {
        String value = fileText == null ? "" : fileText.trim();
        return value.matches("[0-9a-f]{32,128}") ? value : null;
    }

    /** True when "cmd package query-activities --brief ... LAUNCHER" listed this component (expanding Android's
     *  shorthand "pkg/.Sub" to "pkg/pkg.Sub", as --brief prints whenever the activity class is inside its package). */
    public static boolean listedLauncher(String listing, String component) {
        for (String line : listing.split("\n")) {
            String trimmed = line.trim();
            if (trimmed.equals(component)) return true;
            int slash = trimmed.indexOf("/.");
            if (slash > 0) {
                String pkg = trimmed.substring(0, slash);
                if ((pkg + "/" + pkg + trimmed.substring(slash + 1)).equals(component)) return true;
            }
        }
        return false;
    }

    /** Saved choice for "Keep Wi-Fi awake": absent or anything other than "on" stays off (no change for users who never turned it on). */
    public static final String WIFI_FILE = "/data/local/tmp/pfdm-hub-wifi.conf";

    public static boolean wifiWanted(String fileText) {
        return fileText != null && fileText.trim().equals("on");
    }

    public static boolean readWifiChoice(java.nio.file.Path path) {
        try {
            return wifiWanted(new String(java.nio.file.Files.readAllBytes(path), java.nio.charset.StandardCharsets.US_ASCII));
        } catch (Throwable absentOrUnreadable) {
            return false;
        }
    }

    public static void writeWifiChoice(java.nio.file.Path path, boolean on) throws java.io.IOException {
        java.nio.file.Path tmp = path.resolveSibling(path.getFileName().toString() + ".tmp");
        java.nio.file.Files.write(tmp, (on ? "on\n" : "off\n").getBytes(java.nio.charset.StandardCharsets.US_ASCII));
        try {
            java.nio.file.Files.move(tmp, path, java.nio.file.StandardCopyOption.REPLACE_EXISTING,
                    java.nio.file.StandardCopyOption.ATOMIC_MOVE);
        } catch (java.nio.file.AtomicMoveNotSupportedException fallback) {
            java.nio.file.Files.move(tmp, path, java.nio.file.StandardCopyOption.REPLACE_EXISTING);
        }
    }

    public static String ok(String detail) { return detail == null || detail.isEmpty() ? "ok" : "ok " + detail; }

    public static String err(String code, String message) { return "err " + code + " " + (message == null ? "" : message).replace('\r', ' ').replace('\n', ' '); }
}
