package pt.pfdm.standaloneinput;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.util.Log;

/** Starts the watch after a restart of the headset or an update of this app, when the Manager has it switched on. */
public final class WifiReturnReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context context, Intent intent) {
        String action = intent == null ? null : intent.getAction();
        if (!Intent.ACTION_BOOT_COMPLETED.equals(action) && !Intent.ACTION_MY_PACKAGE_REPLACED.equals(action)) {
            return;
        }
        if (!WifiReturnService.allowed(context)) {
            return;
        }
        try {
            context.startForegroundService(new Intent(context, WifiReturnService.class));
        } catch (RuntimeException error) {
            Log.e(WifiReturnService.TAG, "The Wi-Fi watch did not start", error);
        }
    }
}
