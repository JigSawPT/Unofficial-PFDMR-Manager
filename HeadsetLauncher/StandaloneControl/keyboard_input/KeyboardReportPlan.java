import java.io.IOException;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.function.BooleanSupplier;

/** Android key events to USB keyboard reports; no device or input side effects. */
public final class KeyboardReportPlan {
    private KeyboardReportPlan() { }

    private static int usage(int code) {
        if (code >= 29 && code <= 54) return 4 + code - 29;
        if (code == 7) return 0x27;
        if (code >= 8 && code <= 16) return 0x1e + code - 8;
        switch (code) {
            case 62: return 0x2c;
            case 69: return 0x2d;
            case 70: return 0x2e;
            case 71: return 0x2f;
            case 72: return 0x30;
            case 73: return 0x31;
            case 74: return 0x33;
            case 75: return 0x34;
            case 68: return 0x35;
            case 55: return 0x36;
            case 56: return 0x37;
            case 76: return 0x38;
            case 59: return 0xe1;
            case 60: return 0xe5;
            case 57: return 0xe2;
            case 58: return 0xe6;
            default: throw new IllegalArgumentException("Unsupported generated key");
        }
    }

    public static List<byte[]> build(int[] codes, int[] actions) {
        if (codes.length != actions.length) throw new IllegalArgumentException("Invalid events");
        List<byte[]> result = new ArrayList<>();
        LinkedHashSet<Integer> pressed = new LinkedHashSet<>();
        int modifiers = 0;
        for (int index = 0; index < codes.length; index++) {
            int code = usage(codes[index]);
            if (actions[index] != 0 && actions[index] != 1) {
                throw new IllegalArgumentException("Unsupported generated action");
            }
            boolean down = actions[index] == 0;
            if (code >= 0xe0) {
                if (down) modifiers |= 1 << (code - 0xe0);
                else modifiers &= ~(1 << (code - 0xe0));
            } else if (down) pressed.add(code);
            else pressed.remove(code);
            if (pressed.size() > 6) throw new IllegalArgumentException("Unsupported chord");
            byte[] report = new byte[8];
            report[0] = (byte) modifiers;
            int slot = 2;
            for (int key : pressed) report[slot++] = (byte) key;
            result.add(report);
        }
        if (modifiers != 0 || !pressed.isEmpty()) {
            throw new IllegalArgumentException("Unbalanced generated events");
        }
        return result;
    }

    public interface Sink {
        void write(byte[] report) throws IOException;
    }

    /** Cancellation is checked between reports; every attempted batch releases keys. */
    public static boolean emit(List<byte[]> reports, Sink sink, BooleanSupplier cancelled,
                               int delayMilliseconds) throws IOException, InterruptedException {
        try {
            for (byte[] report : reports) {
                if (cancelled.getAsBoolean()) return false;
                sink.write(report);
                if (delayMilliseconds > 0) Thread.sleep(delayMilliseconds);
            }
            return true;
        } finally {
            sink.write(new byte[8]);
        }
    }
}
