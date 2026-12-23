package pt.pfdm.hub;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;

/**
 * Where the PC leaves the secret the app proves to the shell-user helper.
 *
 * Reading and writing need android.permission.DUMP (manifest), which the shell user and the system hold and no
 * ordinary app can: the PC writes it with `content insert --uri content://pt.pfdm.hub.secret --bind token:s:<hex>`,
 * clears it with `content delete`, and `content query` says whether one is set and the first 16 hex digits of its
 * SHA-256 ("check"), never the value, so the PC can tell whether the app holds the running helper's secret.
 * The secret itself stays in this app's private preferences. (A file the shell writes under Android/data is not readable by
 * the app on Android 14: the folder ends up owned by the shell user.)
 */
public final class SecretProvider extends ContentProvider {
    static final String PREFS = "helper", KEY = "token";

    static String secret(Context context) {
        String value = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY, "");
        return value == null ? "" : value;
    }

    @Override
    public boolean onCreate() { return true; }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        String token = values == null ? null : values.getAsString(KEY);
        if (token == null || !token.matches("[0-9a-f]{32,128}")) return null;
        getContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY, token).commit();
        return uri;
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        getContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().remove(KEY).commit();
        return 1;
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] selectionArgs, String sortOrder) {
        String secret = secret(getContext());
        MatrixCursor cursor = new MatrixCursor(new String[]{"set", "check"});
        cursor.addRow(new Object[]{secret.isEmpty() ? 0 : 1, secret.isEmpty() ? "" : check(secret)});
        return cursor;
    }

    /** The first 16 hex digits of the secret's SHA-256 (what hub_control.py compares with the helper's file). */
    static String check(String secret) {
        try {
            byte[] d = java.security.MessageDigest.getInstance("SHA-256").digest(secret.getBytes(java.nio.charset.StandardCharsets.US_ASCII));
            StringBuilder s = new StringBuilder();
            for (int i = 0; i < 8; i++) s.append(String.format(java.util.Locale.ROOT, "%02x", d[i] & 0xff));
            return s.toString();
        } catch (java.security.NoSuchAlgorithmException e) {
            return "";
        }
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) { return 0; }

    @Override
    public String getType(Uri uri) { return null; }
}
