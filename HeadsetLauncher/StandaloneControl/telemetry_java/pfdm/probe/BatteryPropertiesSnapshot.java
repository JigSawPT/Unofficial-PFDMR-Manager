package pfdm.probe;

import android.content.Context;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Looper;
import android.os.Process;
import android.os.SystemClock;
import java.lang.reflect.InvocationTargetException;
import org.json.JSONArray;
import org.json.JSONObject;

/** Private read-only probe. Context bootstrap is hidden API; battery reads are public. */
public final class BatteryPropertiesSnapshot {
    private static final int DEADLINE_MS = 30000;
    private static final String PREFIX = "PFDM_BATTERY_PROPERTIES1:";

    private static JSONObject property(BatteryManager battery, String name, int id, String unit) throws Exception {
        JSONObject row = new JSONObject();
        row.put("name", name); row.put("id", id); row.put("unit", unit);
        row.put("api", "BatteryManager.getLongProperty");
        row.put("started_elapsed_realtime_ns", Long.toString(SystemClock.elapsedRealtimeNanos()));
        try {
            long value = battery.getLongProperty(id);
            // String preserves all 64 bits through JSON readers; never coerce the sentinel to zero.
            row.put("raw_decimal", Long.toString(value));
            row.put("unsupported_or_unavailable_sentinel", value == Long.MIN_VALUE);
        } catch (RuntimeException error) {
            row.put("error_class", error.getClass().getName());
            row.put("error", String.valueOf(error.getMessage()));
        }
        row.put("finished_elapsed_realtime_ns", Long.toString(SystemClock.elapsedRealtimeNanos()));
        return row;
    }

    public static void main(String[] args) {
        Thread deadline = new Thread(new Runnable() {
            @Override public void run() {
                try { Thread.sleep(DEADLINE_MS); } catch (InterruptedException stop) { return; }
                System.err.println("PFDM_BATTERY_PROPERTIES_DEADLINE_MS=" + DEADLINE_MS);
                // Includes a blocked framework/bootstrap call; no other process or service is stopped.
                Runtime.getRuntime().halt(124);
            }
        }, "pfdm-battery-probe-deadline");
        deadline.setDaemon(true); deadline.start();
        int exit = 0;
        try {
            int count = args.length > 0 ? Integer.parseInt(args[0]) : 1;
            int interval = args.length > 1 ? Integer.parseInt(args[1]) : 1000;
            if (args.length > 2 || count < 1 || count > 10 || interval < 100 || interval > 2000)
                throw new IllegalArgumentException("Usage: BatteryPropertiesSnapshot [samples 1..10] [interval_ms 100..2000]");
            // Identical bootstrap to the existing AppInventory shell client.
            // These two Android framework methods are hidden SDK APIs; no private fields are inspected.
            Looper.prepareMainLooper();
            Class<?> thread = Class.forName("android.app.ActivityThread");
            Object instance = thread.getMethod("systemMain").invoke(null);
            Context context = (Context) thread.getMethod("getSystemContext").invoke(instance);
            BatteryManager battery = context.getSystemService(BatteryManager.class);
            if (battery == null) throw new IllegalStateException("BatteryManager service is unavailable.");
            for (int sample = 0; sample < count; sample++) {
                JSONObject row = new JSONObject();
                row.put("schema", 1); row.put("sample", sample + 1); row.put("samples_requested", count);
                row.put("pid", Process.myPid()); row.put("uid", Process.myUid());
                row.put("sdk_int", Build.VERSION.SDK_INT); row.put("deadline_ms", DEADLINE_MS);
                row.put("context_bootstrap", "hidden ActivityThread.systemMain/getSystemContext; no private fields");
                row.put("battery_access", "public read-only BatteryManager.getLongProperty");
                row.put("unsupported_long_sentinel_decimal", Long.toString(Long.MIN_VALUE));
                row.put("elapsed_realtime_ns", Long.toString(SystemClock.elapsedRealtimeNanos()));
                JSONArray values = new JSONArray();
                values.put(property(battery, "charge_counter", BatteryManager.BATTERY_PROPERTY_CHARGE_COUNTER, "microampere-hours"));
                values.put(property(battery, "current_now", BatteryManager.BATTERY_PROPERTY_CURRENT_NOW, "microamperes"));
                values.put(property(battery, "current_average", BatteryManager.BATTERY_PROPERTY_CURRENT_AVERAGE, "microamperes"));
                row.put("properties", values);
                row.put("interpretation", "Current is net battery current, not total headset or wall power; average window is hardware-dependent.");
                System.out.println(PREFIX + row.toString()); System.out.flush();
                if (sample + 1 < count) Thread.sleep(interval);
            }
        } catch (Throwable error) {
            Throwable cause = error instanceof InvocationTargetException && error.getCause() != null ? error.getCause() : error;
            System.err.println("PFDM_BATTERY_PROPERTIES_ERROR " + cause.getClass().getName() + ": " + String.valueOf(cause.getMessage()));
            exit = 2;
        } finally {
            deadline.interrupt();
            System.exit(exit);
        }
    }
}
