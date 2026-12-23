package pt.pfdm.standaloneinput;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.provider.Settings;
import android.util.Log;

import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;

/**
 * Turns Android's wireless debugging back on when the headset comes back to a Wi-Fi network where the Manager already
 * reached it. Android turns it off every time the Wi-Fi drops and every time the headset restarts, and the PC then
 * finds nothing to connect to.
 *
 * It writes one setting, adb_wifi_enabled, from 0 to 1, once for each connection to a known network, 3 seconds after it
 * appears. Android still decides: on a network that was not marked "Always allow on this network" the headset asks. No
 * wakelock, alarm, polling, network request or retry, and nothing is written on any other network.
 */
public final class WifiReturnService extends Service {
    static final String TAG = "PFDMWifiReturn";
    private static final String CHANNEL = "wifi_return";
    private static final String ADB_WIFI = "adb_wifi_enabled";
    private static final long DELAY_MS = 3000L;
    /** Read by WifiReturnProvider: the service is watching the Wi-Fi in this process. */
    static volatile boolean watching;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Map<Network, Runnable> pending = new HashMap<Network, Runnable>();
    private final Set<Network> live = new HashSet<Network>();
    private ConnectivityManager connectivity;
    private SharedPreferences store;
    private String boot;
    private boolean registered;

    private final ConnectivityManager.NetworkCallback callback = new ConnectivityManager.NetworkCallback() {
        @Override public void onAvailable(final Network network) {
            if (!live.add(network)) {
                return;
            }
            Runnable task = new Runnable() {
                @Override public void run() {
                    pending.remove(network);
                    if (live.contains(network)) {
                        turnOn(network);
                    }
                }
            };
            pending.put(network, task);
            handler.postDelayed(task, DELAY_MS);
        }

        @Override public void onLost(Network network) {
            live.remove(network);
            Runnable task = pending.remove(network);
            if (task != null) {
                handler.removeCallbacks(task);
            }
        }
    };

    private void turnOn(Network network) {
        NetworkCapabilities capabilities = connectivity.getNetworkCapabilities(network);
        if (capabilities == null || !capabilities.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) {
            return;
        }
        String name = KnownNetworks.describe(connectivity.getLinkProperties(network));
        if (!KnownNetworks.read(store).contains(name)) {
            Log.i(TAG, "The Manager has not been used on this Wi-Fi; nothing written");
            return;
        }
        // Once for each connection: wireless debugging switched off by hand stays off until the Wi-Fi comes back. The
        // marker is saved before the write, so a restart of this service does not repeat it.
        String key = boot + ":" + network.getNetworkHandle();
        if (key.equals(store.getString("handled", ""))) {
            return;
        }
        if (!store.edit().putString("handled", key).commit()) {
            Log.e(TAG, "The marker of this connection could not be saved; nothing written");
            return;
        }
        try {
            int before = Settings.Global.getInt(getContentResolver(), ADB_WIFI, 0);
            boolean written = before == 0 && Settings.Global.putInt(getContentResolver(), ADB_WIFI, 1);
            Log.i(TAG, "Known Wi-Fi is back; adb_wifi_enabled=" + before + (written ? "->1" : ", left as it is"));
        } catch (RuntimeException error) {
            Log.e(TAG, "Wireless debugging could not be turned on; not tried again on this connection", error);
        }
    }

    static boolean allowed(android.content.Context context) {
        return context.checkSelfPermission(Manifest.permission.WRITE_SECURE_SETTINGS) == PackageManager.PERMISSION_GRANTED;
    }

    @Override public void onCreate() {
        super.onCreate();
        NotificationManager notifications = getSystemService(NotificationManager.class);
        NotificationChannel channel = new NotificationChannel(CHANNEL, "Connection to the PC", NotificationManager.IMPORTANCE_LOW);
        channel.setSound(null, null);
        channel.enableVibration(false);
        channel.setShowBadge(false);
        notifications.createNotificationChannel(channel);
        // Android ends the app when a foreground service does not show its notification first, whatever comes next.
        startForeground(1, new Notification.Builder(this, CHANNEL)
                .setSmallIcon(getApplicationInfo().icon)
                .setContentTitle("PFDM Manager helper")
                .setContentText("Turns wireless debugging back on when your Wi-Fi comes back.")
                .setCategory(Notification.CATEGORY_SERVICE)
                .setOngoing(true).setOnlyAlertOnce(true).setShowWhen(false)
                .setVisibility(Notification.VISIBILITY_PRIVATE).build(), ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE);
        if (!allowed(this)) {
            Log.i(TAG, "Switched off in the Manager; stopping");
            stopSelf();
            return;
        }
        connectivity = getSystemService(ConnectivityManager.class);
        store = KnownNetworks.store(this);
        boot = Integer.toString(Settings.Global.getInt(getContentResolver(), "boot_count", -1));
        try {
            connectivity.registerNetworkCallback(new NetworkRequest.Builder()
                    .addTransportType(NetworkCapabilities.TRANSPORT_WIFI).build(), callback, handler);
            registered = true;
            watching = true;
            Log.i(TAG, "Watching the Wi-Fi; boot=" + boot);
        } catch (RuntimeException error) {
            Log.e(TAG, "The Wi-Fi could not be watched", error);
            stopSelf();
        }
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        return registered ? START_STICKY : START_NOT_STICKY;
    }

    @Override public void onDestroy() {
        watching = false;
        if (registered) {
            connectivity.unregisterNetworkCallback(callback);
        }
        for (Runnable task : pending.values()) {
            handler.removeCallbacks(task);
        }
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) {
        return null;
    }
}
