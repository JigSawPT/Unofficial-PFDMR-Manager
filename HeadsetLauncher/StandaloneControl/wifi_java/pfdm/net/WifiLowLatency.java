package pfdm.net;

import android.os.Binder;
import android.os.IBinder;
import java.lang.reflect.Method;

/**
 * Holds one Wi-Fi low-latency lock while a control session is open, so the headset's Wi-Fi does not sleep
 * between packets. Measured: ping to the headset was 60 ms (median) and 265 ms (90th
 * percentile) without the lock and 3 ms and 6 ms with it.
 *
 * Runs as the shell user through app_process. The lock belongs to this process: it is released when the
 * process ends for any reason. The process ends when its standard input closes (the PC side went away) or
 * after the given number of seconds, whichever comes first. Nothing is written to settings.
 */
public final class WifiLowLatency {
    private static final int WIFI_MODE_FULL_LOW_LATENCY = 4;

    public static void main(String[] args) throws Exception {
        final long seconds = Long.parseLong(args[0]);
        IBinder binder = (IBinder) Class.forName("android.os.ServiceManager").getMethod("getService", String.class).invoke(null, "wifi");
        final Object wifi = Class.forName("android.net.wifi.IWifiManager$Stub").getMethod("asInterface", IBinder.class).invoke(null, binder);
        final Binder token = new Binder();
        Method acquire = wifi.getClass().getMethod("acquireWifiLock", IBinder.class, int.class, String.class, Class.forName("android.os.WorkSource"));
        Object held;
        try { held = acquire.invoke(wifi, token, WIFI_MODE_FULL_LOW_LATENCY, "pfdm-control", null); }
        catch (Exception error) { System.out.println("PFDM_WIFI REFUSED " + (error.getCause() == null ? error : error.getCause())); return; }
        System.out.println("PFDM_WIFI ACQUIRED " + held);
        System.out.flush();
        Thread lease = new Thread(new Runnable() {
            public void run() {
                try { Thread.sleep(seconds * 1000); } catch (InterruptedException ignored) { }
                System.exit(0);
            }
        });
        lease.setDaemon(true);
        lease.start();
        while (System.in.read() >= 0) { }
        try { System.out.println("PFDM_WIFI RELEASED " + wifi.getClass().getMethod("releaseWifiLock", IBinder.class).invoke(wifi, token)); }
        catch (Exception ignored) { }
    }
}
