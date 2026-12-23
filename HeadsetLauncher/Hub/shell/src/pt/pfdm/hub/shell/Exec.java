package pt.pfdm.hub.shell;

import java.io.BufferedReader;
import java.io.Closeable;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.TimeUnit;

/**
 * Runs one fixed program with fixed arguments (no shell, so nothing in a value can become a command) and gives its output,
 * standard error included. It never waits for ever: a program that has not ended after the time limit is killed and reported
 * with an IOException (otherwise one stuck `dumpsys` would hold every request of the helper).
 */
public final class Exec {
    public static final long DEFAULT_TIMEOUT_MS = 20000;
    static final int MAX_OUTPUT_CHARS = 4 * 1024 * 1024;

    private Exec() { }

    public static String run(long timeoutMs, String... command) throws Exception {
        Process process = new ProcessBuilder(command).redirectErrorStream(true).start();
        final StringBuilder text = new StringBuilder();
        final BufferedReader reader = new BufferedReader(new InputStreamReader(process.getInputStream(), StandardCharsets.UTF_8));
        Thread collector = new Thread(new Runnable() {
            public void run() {
                try {
                    String line;
                    while ((line = reader.readLine()) != null) {
                        synchronized (text) {
                            if (text.length() < MAX_OUTPUT_CHARS) {
                                int room = MAX_OUTPUT_CHARS - text.length();
                                if (line.length() + 1 <= room) text.append(line).append('\n');
                                else text.append(line, 0, room);
                            }
                        }
                    }
                } catch (Throwable ended) { }
            }
        });
        collector.setDaemon(true);
        collector.start();
        try {
            if (!process.waitFor(timeoutMs, TimeUnit.MILLISECONDS)) {
                process.destroyForcibly();
                process.waitFor(2, TimeUnit.SECONDS);
                throw new IOException("Did not end within " + timeoutMs + " ms: " + command[0]);
            }
            collector.join(2000);
            synchronized (text) { return text.toString(); }
        } finally {
            closeQuietly(process.getOutputStream());
            closeQuietly(reader);
            closeQuietly(process.getInputStream());
            closeQuietly(process.getErrorStream());
            try { collector.join(500); } catch (InterruptedException ignored) { }
        }
    }

    private static void closeQuietly(Closeable c) {
        if (c != null) try { c.close(); } catch (Throwable ignored) { }
    }
}
