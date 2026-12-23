package pt.pfdm.standaloneinput;

import android.app.Activity;
import android.content.ComponentName;
import android.content.Intent;
import android.os.Bundle;
import android.provider.Settings;

/**
 * The helper's only icon: it opens the headset's Wireless debugging page, which gives the
 * 6-digit code for Pair by code in the Manager. No USB cable is needed. It reads and changes nothing: it only asks
 * Android's own Settings to show a page, then closes.
 */
public final class DeveloperOptionsActivity extends Activity {
    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        // With Developer options still hidden their pages cannot open; About is where the headset shows them.
        boolean shown = Settings.Global.getInt(getContentResolver(), Settings.Global.DEVELOPMENT_SETTINGS_ENABLED, 0) == 1;
        Intent[] pages = shown
                ? new Intent[] { wirelessDebugging(), page(Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS),
                                 page(Settings.ACTION_DEVICE_INFO_SETTINGS), page(Settings.ACTION_SETTINGS) }
                : new Intent[] { page(Settings.ACTION_DEVICE_INFO_SETTINGS), page(Settings.ACTION_SETTINGS) };
        for (Intent page : pages) {
            try {
                startActivity(page);
                break;
            } catch (RuntimeException notThere) {
                // Try the next, more general page.
            }
        }
        finish();
    }

    private static Intent page(String action) {
        return new Intent(action).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
    }

    // The same request Android makes on a long press of the Wireless debugging quick tile: Settings answers with that
    // page alone, so nobody has to look through Developer options.
    private static Intent wirelessDebugging() {
        return page("android.service.quicksettings.action.QS_TILE_PREFERENCES")
                .setPackage("com.android.settings")
                .putExtra(Intent.EXTRA_COMPONENT_NAME, new ComponentName("com.android.settings",
                        "com.android.settings.development.qstile.DevelopmentTiles$WirelessDebugging"));
    }
}
