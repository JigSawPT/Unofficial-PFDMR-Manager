import android.content.Context;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.os.Looper;
import org.json.JSONArray;
import org.json.JSONObject;

/** Read launch intents and labels through Android's PackageManager, as shell. */
public final class AppInventory {
    public static void main(String[] args) throws Exception {
        Looper.prepareMainLooper();
        Class<?> thread = Class.forName("android.app.ActivityThread");
        Object instance = thread.getMethod("systemMain").invoke(null);
        Context context = (Context)thread.getMethod("getSystemContext").invoke(instance);
        PackageManager pm = context.getPackageManager();
        JSONArray apps = new JSONArray();
        for (ApplicationInfo info : pm.getInstalledApplications(0)) {
            Intent intent = pm.getLaunchIntentForPackage(info.packageName);
            if (intent == null) intent = pm.getLeanbackLaunchIntentForPackage(info.packageName);
            if (intent == null || intent.getComponent() == null) continue;
            JSONObject app = new JSONObject();
            app.put("package", info.packageName);
            app.put("component", intent.getComponent().flattenToString());
            app.put("label", pm.getApplicationLabel(info).toString());
            app.put("debuggable", (info.flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0);
            apps.put(app);
        }
        System.out.println("PFDM_APPS1:" + apps.toString());
        System.exit(0);
    }
}
