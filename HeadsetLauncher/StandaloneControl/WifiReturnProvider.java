package pt.pfdm.standaloneinput;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.os.Bundle;

/**
 * What the Manager on the PC asks this app, with Android's "content call" command: status, learn (remember the Wi-Fi the
 * headset is on now, because the PC just reached it there) and forget. The manifest lets in only callers that hold
 * android.permission.DUMP: the PC's authorised connection and the system, never another app.
 */
public final class WifiReturnProvider extends ContentProvider {
    @Override public boolean onCreate() {
        return true;
    }

    @Override public Bundle call(String method, String argument, Bundle extras) {
        SharedPreferences store = KnownNetworks.store(getContext());
        String here = here();
        boolean known = here != null && KnownNetworks.read(store).contains(here);
        if ("learn".equals(method)) {
            known = KnownNetworks.add(store, here);
        } else if ("forget".equals(method)) {
            KnownNetworks.clear(store);
            known = false;
        } else if (!"status".equals(method)) {
            throw new IllegalArgumentException("Unknown request: " + method);
        }
        Bundle reply = new Bundle();
        reply.putBoolean("allowed", WifiReturnService.allowed(getContext()));
        reply.putBoolean("watching", WifiReturnService.watching);
        reply.putBoolean("on_wifi", here != null);
        reply.putBoolean("known", known);
        reply.putInt("networks", KnownNetworks.read(store).size());
        return reply;
    }

    private String here() {
        ConnectivityManager connectivity = getContext().getSystemService(ConnectivityManager.class);
        for (Network network : connectivity.getAllNetworks()) {
            NetworkCapabilities capabilities = connectivity.getNetworkCapabilities(network);
            if (capabilities != null && capabilities.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) {
                return KnownNetworks.describe(connectivity.getLinkProperties(network));
            }
        }
        return null;
    }

    @Override public Cursor query(Uri uri, String[] projection, String selection, String[] arguments, String order) {
        return null;
    }

    @Override public String getType(Uri uri) {
        return null;
    }

    @Override public Uri insert(Uri uri, ContentValues values) {
        return null;
    }

    @Override public int delete(Uri uri, String selection, String[] arguments) {
        return 0;
    }

    @Override public int update(Uri uri, ContentValues values, String selection, String[] arguments) {
        return 0;
    }
}
