import java.io.IOException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;

/** Executable offline checks against the USB keyboard report contract. */
public final class KeyboardReportPlanTest {
    static int checks;
    static void equal(byte[] actual, int... expected) {
        checks++;
        byte[] bytes = new byte[expected.length];
        for (int index = 0; index < bytes.length; index++) bytes[index] = (byte) expected[index];
        if (!Arrays.equals(actual, bytes)) throw new AssertionError(Arrays.toString(actual));
    }
    static void reject(int[] codes, int[] actions) {
        checks++;
        try { KeyboardReportPlan.build(codes, actions); }
        catch (IllegalArgumentException expected) { return; }
        throw new AssertionError("Invalid complete plan was accepted");
    }
    public static void main(String[] ignored) throws Exception {
        // Left Alt + E is the measured composed-accent path. Every edge keeps
        // the modifier until its release and ends with a neutral report.
        List<byte[]> accent = KeyboardReportPlan.build(
            new int[]{57, 33, 33, 57}, new int[]{0, 0, 1, 1});
        equal(accent.get(0), 4, 0, 0, 0, 0, 0, 0, 0);
        equal(accent.get(1), 4, 0, 8, 0, 0, 0, 0, 0);
        equal(accent.get(2), 4, 0, 0, 0, 0, 0, 0, 0);
        equal(accent.get(3), 0, 0, 0, 0, 0, 0, 0, 0);
        List<byte[]> capital = KeyboardReportPlan.build(
            new int[]{59, 44, 44, 59}, new int[]{0, 0, 1, 1});
        equal(capital.get(1), 2, 0, 19, 0, 0, 0, 0, 0);
        List<byte[]> space = KeyboardReportPlan.build(new int[]{62, 62}, new int[]{0, 1});
        equal(space.get(0), 0, 0, 44, 0, 0, 0, 0, 0);
        reject(new int[]{29, 29, 66, 66}, new int[]{0, 1, 0, 1}); // No Enter, even after valid text.
        reject(new int[]{29}, new int[]{0});
        reject(new int[]{57, 33, 33}, new int[]{0, 0, 1});
        reject(new int[]{29}, new int[]{2});
        reject(new int[]{29}, new int[]{});

        List<byte[]> written = new ArrayList<>();
        AtomicBoolean cancelled = new AtomicBoolean(false);
        boolean completed = KeyboardReportPlan.emit(accent, report -> {
            written.add(report.clone());
            cancelled.set(true); // Model EOF while the first modifier is down.
        }, cancelled::get, 0);
        checks++;
        if (completed || written.size() != 2) throw new AssertionError("Cancellation wrote more keys");
        equal(written.get(0), 4, 0, 0, 0, 0, 0, 0, 0);
        equal(written.get(1), 0, 0, 0, 0, 0, 0, 0, 0);

        written.clear();
        try {
            KeyboardReportPlan.emit(capital, report -> {
                written.add(report.clone());
                if (written.size() == 1) throw new IOException("Injected write failure");
            }, () -> false, 0);
            throw new AssertionError("Transport failure was hidden");
        } catch (IOException expected) {
            checks++;
            if (written.size() != 2) throw new AssertionError("No final release attempt");
            equal(written.get(1), 0, 0, 0, 0, 0, 0, 0, 0);
        }
        written.clear();
        completed = KeyboardReportPlan.emit(space, report -> written.add(report.clone()), () -> false, 0);
        checks++;
        if (!completed || written.size() != 3) throw new AssertionError("Normal batch was truncated");
        equal(written.get(2), 0, 0, 0, 0, 0, 0, 0, 0);
        System.out.println("KEYBOARD_REPORT_PLAN_OK checks=" + checks);
    }
}
