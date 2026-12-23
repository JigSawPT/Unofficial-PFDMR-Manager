package pt.pfdm.hub.shell;

/**
 * Files the Manager's sessions leave in /data/local/tmp when a restart or a crash keeps them from deleting their own
 * (pfdm-presence-<token>-<pid>, pfdm-view-<token>-<pid>): the helper deletes them at its start when no process of that name runs
 * and they are older than an hour. Never the helper's own view copies (pfdm-view-hub-N, swept
 * by LevelKeeper), nor the test file of the presence keeper (pfdm-presence-simulate-wear), nor anything else.
 */
public final class Leftovers {
    public static final long MIN_AGE_MS = 3600000L;

    private Leftovers() { }

    /** psArgs: the output of `ps -A -o ARGS`, where a running program shows with its folder or without. */
    public static boolean stale(String name, long ageMs, String psArgs) {
        if (ageMs < MIN_AGE_MS) return false;
        if (!name.matches("pfdm-(presence|view)-[A-Za-z0-9_-]*-[0-9]+") || name.startsWith("pfdm-view-hub-")) return false;
        for (String line : psArgs.split("\n")) {
            String first = line.trim().split(" ")[0];
            if (first.substring(first.lastIndexOf('/') + 1).equals(name)) return false;
        }
        return true;
    }
}
