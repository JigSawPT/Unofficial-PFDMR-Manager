package pt.pfdm.hub;

/**
 * Talks to the shell-user helper the PC starts (HubShell), over TCP on 127.0.0.1: the SELinux policy refuses the app the helper's
 * abstract socket (seen on the headset), so the app no longer tries it, and a request is never sent twice.
 * One short connection per request; blocking, so call it from a background thread. Each connection starts with the
 * handshake (Handshake): the helper proves the secret the PC left for both first, then the app; the secret never
 * travels. The PC leaves it in this app through SecretProvider (only the shell user and the system may write it)
 * and gives the helper its own copy.
 */
final class ShellClient {
    private final android.content.Context context;

    ShellClient(android.content.Context context) {
        this.context = context.getApplicationContext();
    }

    private String secret() {
        return SecretProvider.secret(context);
    }

    static final int TCP_PORT = 17181;
    private static final java.security.SecureRandom RANDOM = new java.security.SecureRandom();

    /** "ok …" / "err code message" from the helper, or null when it is not running. */
    String request(String line) { return request(line, 15000); }

    /** As request, for an operation that waits for the headset (Fix tracking waits for the tracking mode: up to about 40 s). */
    String request(String line, int answerWithinMs) {
        // A component name from another app may hold a line break: it must never become a second request.
        if (!Handshake.plain(line)) return "err bad_char Only plain ASCII is accepted.";
        return overLoopback(line, answerWithinMs);
    }

    /** The helper's door for the app: TCP on 127.0.0.1. */
    private String overLoopback(String line, int answerWithinMs) {
        try (java.net.Socket socket = new java.net.Socket()) {
            socket.connect(new java.net.InetSocketAddress("127.0.0.1", TCP_PORT), 3000);
            socket.setSoTimeout(answerWithinMs);
            return Handshake.request(socket.getInputStream(), socket.getOutputStream(), secret(), line, RANDOM);
        } catch (Exception notRunning) {
            return null;
        }
    }

    static boolean ok(String reply) { return reply != null && (reply.equals("ok") || reply.startsWith("ok ")); }

    static String detail(String reply) {
        if (reply == null) return "";
        int first = reply.indexOf(' ');
        if (reply.startsWith("err ")) {
            int second = reply.indexOf(' ', first + 1);
            return second < 0 ? "" : reply.substring(second + 1);
        }
        return first < 0 ? "" : reply.substring(first + 1);
    }
}
