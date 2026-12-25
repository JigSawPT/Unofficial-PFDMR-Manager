package pt.pfdm.hub;

import android.content.ComponentName;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.graphics.drawable.Drawable;
import android.net.Uri;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.ScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.text.Collator;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Every app with an entry in the app library, with its icon and name, in sections that are never mixed: 2D apps inside this
 * window, 2D apps in their own window, VR games and apps, and system apps (each says what it is). A tap opens the app the way
 * the Home does.
 */
final class AppsTab implements HubTab {
    static final class Entry {
        String label, component, kind, pkg, group;
        Boolean vr;
        boolean system;
        Drawable icon;
    }

    private HubActivity activity;
    private final List<Entry> entries = new ArrayList<>();
    private TextView status, footer;
    private LinearLayout sections;
    private static final String PREFS = "pfdm_hub_apps", INSIDE_KEY = "opened_inside_this_window";
    private boolean loading;

    public String title() { return Texts.TAB_APPS; }

    public View create(final HubActivity a) {
        activity = a;
        LinearLayout box = new LinearLayout(a);
        box.setOrientation(LinearLayout.VERTICAL);
        status = Ui.text(a, Texts.APPS_LOADING, 18, Ui.MUTED, false);
        status.setPadding(0, 0, 0, Ui.dp(a, 12));
        box.addView(status);
        ScrollView scroll = new ScrollView(a);
        sections = new LinearLayout(a);
        sections.setOrientation(LinearLayout.VERTICAL);
        scroll.addView(sections, new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        box.addView(scroll, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        footer = Ui.text(a, Texts.APPS_VR_CLOSES, 16, Ui.MUTED, false);
        footer.setPadding(0, Ui.dp(a, 12), 0, 0);
        box.addView(footer);
        return box;
    }

    public void onShow() {
        if (loading) return;
        loading = true;
        activity.later(() -> {
            // The helper reopens this window after a VR game only when it runs and the choice is on.
            final String ping = activity.shell.request("ping");
            final boolean reopens = ShellClient.ok(ping) && "on".equals(SettingsTab.field(ShellClient.detail(ping), "reopen"));
            activity.main.post(() -> {
                footer.setText(reopens ? Texts.APPS_VR_CLOSES_REOPEN : Texts.APPS_VR_CLOSES);
                footer.setVisibility(SettingsTab.showVrNote(activity) ? View.VISIBLE : View.GONE);
            });
            List<Entry> found;
            try {
                found = read();
            } catch (Throwable unreadable) {   // never leave the grid "loading" for ever
                found = new ArrayList<>();
            }
            final List<Entry> listed = found;
            activity.main.post(() -> {
                entries.clear();
                entries.addAll(listed);
                render();
                status.setText(listed.isEmpty() ? Texts.APPS_EMPTY : "");
                status.setVisibility(listed.isEmpty() ? View.VISIBLE : View.GONE);
                loading = false;
            });
        });
    }

    private static final int COLUMNS = 4;

    private Set<String> inside() {
        return new HashSet<>(activity.getSharedPreferences(PREFS, android.content.Context.MODE_PRIVATE).getStringSet(INSIDE_KEY, new HashSet<String>()));
    }

    /** What the last open showed: a plain start from this window puts the app in this window; the Home's door gives it its own. */
    private void remember(String pkg, boolean insideThisWindow) {
        Set<String> now = inside();
        if (insideThisWindow ? !now.add(pkg) : !now.remove(pkg)) return;
        activity.getSharedPreferences(PREFS, android.content.Context.MODE_PRIVATE).edit().putStringSet(INSIDE_KEY, now).apply();
        regroup();
    }

    private void regroup() {
        Set<String> now = inside();
        for (Entry e : entries) e.group = Groups.classify(e.pkg, e.vr, e.system, now.contains(e.pkg));
        render();
    }

    private static String titleOf(String group) {
        return group.equals(Groups.INSIDE) ? Texts.APPS_INSIDE : group.equals(Groups.VR) ? Texts.APPS_VR_SECTION
                : group.equals(Groups.SYSTEM) ? Texts.APPS_SYSTEM : Texts.APPS_WINDOW;
    }

    private static String helpOf(String group) {
        return group.equals(Groups.INSIDE) ? Texts.APPS_INSIDE_HELP : group.equals(Groups.VR) ? Texts.APPS_VR_HELP
                : group.equals(Groups.SYSTEM) ? Texts.APPS_SYSTEM_HELP : Texts.APPS_WINDOW_HELP;
    }

    private void render() {
        sections.removeAllViews();
        for (String group : Groups.ORDER) {
            List<Entry> members = new ArrayList<>();
            for (Entry e : entries) if (group.equals(e.group)) members.add(e);
            if (members.isEmpty()) continue;
            TextView heading = Ui.text(activity, titleOf(group) + " (" + members.size() + ")", 22, Ui.ACCENT, true);
            heading.setPadding(0, Ui.dp(activity, 18), 0, Ui.dp(activity, 2));
            sections.addView(heading);
            TextView help = Ui.text(activity, helpOf(group), 15, Ui.MUTED, false);
            help.setPadding(0, 0, 0, Ui.dp(activity, 10));
            sections.addView(help);
            for (int start = 0; start < members.size(); start += COLUMNS) {
                LinearLayout row = new LinearLayout(activity);
                row.setOrientation(LinearLayout.HORIZONTAL);
                for (int i = 0; i < COLUMNS; i++) {
                    LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
                    lp.setMargins(Ui.dp(activity, 8), Ui.dp(activity, 8), Ui.dp(activity, 8), Ui.dp(activity, 8));
                    if (start + i < members.size()) {
                        final Entry e = members.get(start + i);
                        View t = tile(e);
                        t.setOnClickListener(v -> open(e));
                        row.addView(t, lp);
                    } else {
                        row.addView(new View(activity), lp);
                    }
                }
                sections.addView(row);
            }
        }
    }

    private View tile(Entry e) {
        LinearLayout t = new LinearLayout(activity);
        t.setOrientation(LinearLayout.VERTICAL);
        t.setGravity(Gravity.CENTER_HORIZONTAL);
        int pad = Ui.dp(activity, 14);
        t.setPadding(pad, pad, pad, pad);
        t.setBackground(Ui.rounded(Ui.CARD, Ui.dp(activity, 16)));
        t.setMinimumHeight(Ui.dp(activity, 200));
        ImageView icon = new ImageView(activity);
        icon.setImageDrawable(e.icon);
        t.addView(icon, new LinearLayout.LayoutParams(Ui.dp(activity, 96), Ui.dp(activity, 96)));
        TextView name = Ui.text(activity, e.label, 18, Ui.INK, true);
        name.setGravity(Gravity.CENTER);
        name.setMaxLines(2);
        name.setPadding(0, Ui.dp(activity, 8), 0, 0);
        t.addView(name);
        if (Groups.SYSTEM.equals(e.group)) {
            // One line on what it is, from the same table as the Manager on the PC.
            TextView what = Ui.text(activity, noteOf(e), 14, Ui.MUTED, false);
            what.setGravity(Gravity.CENTER);
            t.addView(what);
            if (!canOpen(e)) {
                TextView off = Ui.text(activity, Texts.APPS_NOT_OPENED, 14, Ui.MUTED, false);
                off.setGravity(Gravity.CENTER);
                t.addView(off);
            }
        } else if (e.kind != null) {
            TextView kind = Ui.text(activity, e.kind, 14, Ui.MUTED, false);
            kind.setGravity(Gravity.CENTER);
            t.addView(kind);
        }
        return t;
    }

    private List<Entry> read() {
        PackageManager pm = activity.getPackageManager();
        Intent launcher = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        List<Entry> list = new ArrayList<>();
        final Set<String> inside = inside(), shown = new HashSet<>();
        for (ResolveInfo r : pm.queryIntentActivities(launcher, 0)) {
            String pkg = r.activityInfo.packageName, label = String.valueOf(r.loadLabel(pm));
            if (!Groups.newTile(shown, pkg, label, r.getIconResource())) continue;
            Entry e = new Entry();
            e.pkg = pkg;
            e.label = label;
            e.component = pkg + "/" + r.activityInfo.name;
            e.icon = r.loadIcon(pm);
            String reply = reply(pkg);   // one question to the headset's app manager per app
            e.kind = reply == null ? null : kindOf(reply);
            e.vr = vrOf(reply);
            e.system = (r.activityInfo.applicationInfo.flags & (ApplicationInfo.FLAG_SYSTEM | ApplicationInfo.FLAG_UPDATED_SYSTEM_APP)) != 0;
            e.group = Groups.classify(pkg, e.vr, e.system, inside.contains(pkg));
            list.add(e);
        }
        final Collator order = Collator.getInstance();
        Collections.sort(list, new Comparator<Entry>() {
            public int compare(Entry x, Entry y) { return order.compare(x.label, y.label); }
        });
        return list;
    }

    private static final Pattern VR = Pattern.compile("isVrApp\"?\\s*[:=]\\s*(true|false)");
    private static final Pattern CONTROLLER = Pattern.compile("controllerType\"?\\s*[:=]\\s*(\\d+)");

    /** True for an immersive app, false for a 2D one, null when the headset's app manager cannot be read. */
    private static Boolean vrOf(String reply) {
        if (reply == null) return null;
        Matcher m = VR.matcher(reply);
        return m.find() ? Boolean.valueOf(m.group(1).equals("true")) : null;
    }

    /** What the headset's own app manager says (the data its Home uses); null when it cannot be read. */
    private String reply(String pkg) {
        try {
            Bundle reply = activity.getContentResolver().call(Uri.parse("content://com.yvr.downloadmanager.service"),
                    "getInstlledAppInfoNew", pkg, null);
            if (reply == null) return null;
            StringBuilder text = new StringBuilder();
            for (String key : reply.keySet()) text.append(key).append('=').append(reply.get(key)).append(' ');
            return text.toString();
        } catch (Throwable unavailable) {
            return null;
        }
    }

    static String kindOf(String reply) {
        Matcher vr = VR.matcher(reply);
        if (!vr.find() || !vr.group(1).equals("true")) return null;
        Matcher c = CONTROLLER.matcher(reply);
        return c.find() && c.group(1).equals("1") ? Texts.APPS_VR_CONTROLLERS : Texts.APPS_VR;
    }

    /** This app's own tile and the headset's own parts are listed, never opened from here. */
    private boolean canOpen(Entry e) {
        return !e.pkg.equals(activity.getPackageName()) && !Groups.NOT_OPENED.contains(e.pkg);
    }

    private String noteOf(Entry e) {
        return e.pkg.equals(activity.getPackageName()) ? Groups.note(e.pkg) + " " + Texts.APPS_YOU_ARE_IN_IT : Groups.note(e.pkg);
    }

    private void open(final Entry e) {
        if (!canOpen(e)) return;
        if (e.component.startsWith(HubActivity.STEAM_LINK + "/")) {
            // Steam Link only by the Manager's guarded way: never through the doors below.
            status.setVisibility(View.VISIBLE);
            activity.openSteamLink(status);
            return;
        }
        status.setVisibility(View.VISIBLE);
        status.setTextColor(Ui.MUTED);
        status.setText(String.format(Texts.APPS_OPENING, e.label));
        activity.later(() -> {
            // The helper's door first (the Home's own: it gives the app a window of its own). The app's own try at that door, by
            // reflection to the headset's hidden launcher class, is refused by Android every time, so it is gone.
            boolean opened = ShellClient.ok(activity.shell.request("open_app " + e.component));
            // Only a plain start from this window can put the app inside it; the helper's door gives it a window of its own.
            final boolean inThisWindow = !opened;
            if (!opened) opened = startActivity(e.component);
            final boolean done = opened;
            activity.main.post(() -> {
                if (done) {
                    if (e.group != null && !e.group.equals(Groups.SYSTEM) && !e.group.equals(Groups.VR)) remember(e.pkg, inThisWindow);
                    status.setVisibility(View.GONE);
                    if (Groups.shouldStepOutOfWay(done, inThisWindow)) activity.stepOutOfWay();
                } else {
                    status.setTextColor(Ui.DANGER);
                    status.setText(String.format(Texts.APPS_OPEN_FAILED, e.label));
                }
            });
        });
    }

    private boolean startActivity(String component) {
        try {
            String[] parts = component.split("/", 2);
            activity.startActivity(new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
                    .setComponent(new ComponentName(parts[0], parts[1])).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            return true;
        } catch (Throwable failed) {
            return false;
        }
    }
}
