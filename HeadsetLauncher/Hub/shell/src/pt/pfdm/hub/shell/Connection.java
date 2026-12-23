package pt.pfdm.hub.shell;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;

/**
 * One connection of the helper, taken out of HubShell so the PC can test it (no Android classes): the handshake of
 * Ops (the helper proves the secret first, then the app), then exactly ONE request and its reply. The app opens a
 * new connection for every request (ShellClient), so anything after the first request line is never read, let alone
 * executed: a component name with a line break in it cannot add requests.
 */
public final class Connection {
    /** What the helper does with a request that Ops.parse accepted; HubShell.execute. */
    public interface Handler {
        String handle(Ops.Request request) throws Exception;
    }

    private Connection() { }

    public static void serve(InputStream input, OutputStream out, String secret, SecureRandom random, Handler handler) throws IOException {
        BufferedReader in = new BufferedReader(new InputStreamReader(input, StandardCharsets.US_ASCII));
        String nonce = Ops.nonce(random);
        String proof = Ops.proof(in.readLine(), secret, nonce);
        if (proof == null) return;
        write(out, proof);
        if (!Ops.authorised(in.readLine(), secret, nonce)) {
            write(out, Ops.err("auth", "Not the PFDM Manager app."));
            return;
        }
        String reply;
        try {
            reply = handler.handle(Ops.parse(in.readLine()));
        } catch (Ops.Refused refused) {
            reply = Ops.err(refused.code, refused.getMessage());
        } catch (Throwable error) {
            reply = Ops.err("failed", String.valueOf(error));
        }
        write(out, reply);
    }

    private static void write(OutputStream out, String line) throws IOException {
        out.write((line + "\n").getBytes(StandardCharsets.US_ASCII));
        out.flush();
    }
}
