package pt.pfdm.hub;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;

/**
 * The app's side of the helper's handshake (pt.pfdm.hub.shell.Ops): the helper proves first that it knows the secret
 * the PC left for both; only then does the app prove it too, and send its request. The secret never travels, so an
 * app that took the helper's port before it gets neither the secret nor the request.
 * Pure Java: a test runs it against the helper's checks and a squatter.
 */
public final class Handshake {
    private Handshake() { }

    /**
     * True for a request that is one line of plain ASCII (1 to 300 characters, nothing below a space, no DEL): the only
     * kind the helper accepts (Ops.parse). A line break inside would be a second request.
     */
    public static boolean plain(String request) {
        if (request == null || request.isEmpty() || request.length() > 300) return false;
        for (int i = 0; i < request.length(); i++) {
            char c = request.charAt(i);
            if (c < 0x20 || c > 0x7e) return false;
        }
        return true;
    }

    /** The helper's one-line reply to request, or null when the other side did not prove the secret (or no secret). */
    public static String request(InputStream input, OutputStream out, String secret, String request, SecureRandom random)
            throws java.io.IOException {
        if (!plain(request)) throw new IllegalArgumentException("A request is one line of plain ASCII.");
        if (secret == null || secret.length() < 32) return null;
        BufferedReader in = new BufferedReader(new InputStreamReader(input, StandardCharsets.US_ASCII));
        byte[] b = new byte[16];
        random.nextBytes(b);
        String nonce = hex(b);
        out.write(("hi " + nonce + "\n").getBytes(StandardCharsets.US_ASCII));
        out.flush();
        String proof = in.readLine();
        if (proof == null || !proof.matches("proof [0-9a-f]{64} [0-9a-f]{32}")) return null;
        byte[] given = proof.substring(6, 70).getBytes(StandardCharsets.US_ASCII);
        byte[] wanted = hmac(secret, "helper " + nonce).getBytes(StandardCharsets.US_ASCII);
        if (!MessageDigest.isEqual(given, wanted)) return null;
        String helperNonce = proof.substring(71);
        out.write(("auth " + hmac(secret, "app " + helperNonce) + "\n" + request + "\n").getBytes(StandardCharsets.US_ASCII));
        out.flush();
        try {
            return in.readLine();
        } catch (java.net.SocketTimeoutException late) {
            // The helper proved it was there and we sent the request. It can still be
            // restoring tracking, so do not advise starting it again from the PC.
            if ("fix_tracking".equals(request)) return "err tracking_pending";
            throw late;
        }
    }

    static String hmac(String secret, String text) {
        try {
            javax.crypto.Mac mac = javax.crypto.Mac.getInstance("HmacSHA256");
            mac.init(new javax.crypto.spec.SecretKeySpec(secret.getBytes(StandardCharsets.US_ASCII), "HmacSHA256"));
            return hex(mac.doFinal(text.getBytes(StandardCharsets.US_ASCII)));
        } catch (java.security.GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
    }

    static String hex(byte[] bytes) {
        StringBuilder s = new StringBuilder();
        for (byte x : bytes) s.append(String.format(java.util.Locale.ROOT, "%02x", x & 0xff));
        return s.toString();
    }
}
