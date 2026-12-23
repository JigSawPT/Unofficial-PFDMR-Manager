import android.content.ComponentName;
import android.content.Intent;
import java.lang.reflect.Constructor;
import java.lang.reflect.Method;

/**
 * Open a 2D app the way the headset's Home opens it.
 *
 * `am start` of a 2D app goes through the YVR starter hook, which calls the headset's 2D service while it holds the
 * window-manager lock; the 2D service then needs the activity-manager lock, and a cold-starting app holds that lock
 * while it waits for the first one (Dream Box: Android blocked for 69 s and restarted inside). The
 * same request made from this process, with no lock held, opened the Dream Box 3 times in 3 and VLC 2 in 2.
 *
 * app_process / Open2D <package>/<full.activity.Class>
 * The class must be the full name: the 2D service does not expand ".Activity", and an unknown activity crashes it
 * (seen on the headset: the Home then lost its 2D windows until it restarted). The caller resolves it first.
 */
public class Open2D {
    public static void main(String[] args) {
        try {
            String[] parts = args[0].split("/", 2);
            if (parts.length != 2 || parts[1].startsWith(".") || parts[1].isEmpty()) throw new IllegalArgumentException("full component required");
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
            System.out.println("OPEN2D sent " + args[0]);
        } catch (Throwable error) {
            System.out.println("OPEN2D error " + error);
            System.exit(1);
        }
    }
}
