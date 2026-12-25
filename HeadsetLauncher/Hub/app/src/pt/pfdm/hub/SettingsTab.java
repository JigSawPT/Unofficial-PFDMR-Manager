package pt.pfdm.hub;

import android.provider.Settings;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.io.BufferedReader;
import java.io.FileReader;
import java.util.ArrayList;
import java.util.List;

/**
 * What the Manager can change and the headset's own Settings do not have.
 * Every row shows the value read from the headset, never the last value written; changes go through the
 * shell-user helper the PC starts, and without it the controls stay visible but disabled. The tab has two headed
 * sections: what works on its own, and what needs the Manager on the PC.
 */
final class SettingsTab implements HubTab {
    /** Whether the charge-limit row is shown. It is off in this version. */
    static final boolean SHOW_CHARGE_LIMIT = false;

    private HubActivity activity;
    private TextView connection;
    private boolean connected;
    private final List<Button> needsHelper = new ArrayList<>();
    private TextView trackingResult, wifiValue, limitValue, powerValue;
    private Button wifiOn, wifiOff, reopenOn, reopenOff;
    private TextView reopenValue;
    private TextView noteValue;
    private Button noteOn, noteOff;
    private static final String PREFS = "pfdm_hub_settings", NOTE_KEY = "show_vr_note";
    private TextView levelValue, levelState, steamValue;
    private final List<Button> levelButtons = new ArrayList<>();
    private final LevelTaps level = new LevelTaps();

    public String title() { return Texts.TAB_SETTINGS; }

    public View create(HubActivity a) {
        activity = a;
        ScrollView scroll = new ScrollView(a);
        LinearLayout list = new LinearLayout(a);
        list.setOrientation(LinearLayout.VERTICAL);
        scroll.addView(list);

        heading(list, Texts.SECTION_OWN);
        // Only this app's own choice: it needs no helper, so these two buttons are always enabled.
        LinearLayout note = card(list, Texts.NOTE_TITLE, Texts.NOTE_HELP);
        noteValue = value(note);
        LinearLayout noteRow = row(note);
        noteOn = Ui.button(a, Texts.WIFI_ON, false);
        noteOff = Ui.button(a, Texts.WIFI_OFF, false);
        for (Button b : new Button[]{noteOn, noteOff}) {
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.setMarginEnd(Ui.dp(a, 10));
            noteRow.addView(b, lp);
        }
        noteOn.setOnClickListener(v -> setNote(true));
        noteOff.setOnClickListener(v -> setNote(false));
        showNote();

        LinearLayout power = card(list, Texts.POWER_TITLE, Texts.POWER_HELP);
        powerValue = value(power);

        heading(list, Texts.SECTION_PC);
        connection = Ui.text(a, Texts.NEEDS_PC, 18, Ui.ACCENT, false);
        connection.setPadding(0, 0, 0, Ui.dp(a, 12));
        list.addView(connection);

        LinearLayout steam = card(list, Texts.STEAMLINK_TITLE, Texts.STEAMLINK_HELP);
        // Said once, here: what this app does for Steam Link by itself, without a tap.
        TextView auto = Ui.text(a, Texts.STEAMLINK_AUTO, 16, Ui.MUTED, false);
        auto.setPadding(0, 0, 0, Ui.dp(a, 10));
        steam.addView(auto);
        steamValue = value(steam);
        LinearLayout steamRow = row(steam);
        helperButton(steamRow, Texts.STEAMLINK_OPEN).setOnClickListener(v -> activity.openSteamLink(steamValue));
        helperButton(steamRow, Texts.STEAMLINK_BUTTON).setOnClickListener(v -> change("steamlink_ready", steamValue));

        LinearLayout levelCard = card(list, Texts.LEVEL_TITLE, Texts.LEVEL_HELP);
        levelValue = value(levelCard);
        LinearLayout modes = row(levelCard);
        String[][] levelChoices = {{"off", Texts.LEVEL_OFF}, {"fixed", Texts.LEVEL_FIXED}, {"follow_head", Texts.LEVEL_FOLLOW}};
        for (final String[] choice : levelChoices) {
            Button b = helperButton(modes, choice[1]);
            b.setOnClickListener(v -> setLevel(choice[0], choice[0].equals("off") ? "0.0" : level.degrees()));
            levelButtons.add(b);
        }
        LinearLayout tilt = row(levelCard);
        helperButton(tilt, Texts.LEVEL_LEFT).setOnClickListener(v -> tilt(-0.5));
        helperButton(tilt, Texts.LEVEL_RIGHT).setOnClickListener(v -> tilt(0.5));
        // Under the buttons: above them it made every button move while an answer was on its way, and the next tap missed or hit another.
        levelState = Ui.text(a, "", 16, Ui.MUTED, false);
        levelState.setPadding(0, Ui.dp(a, 10), 0, 0);
        levelCard.addView(levelState);

        LinearLayout tracking = card(list, Texts.TRACKING_TITLE, Texts.TRACKING_HELP);
        Button fix = helperButton(row(tracking), Texts.TRACKING_BUTTON);
        trackingResult = value(tracking);
        fix.setOnClickListener(v -> fixTracking());

        LinearLayout wifi = card(list, Texts.WIFI_TITLE, Texts.WIFI_HELP);
        wifiValue = value(wifi);
        LinearLayout wifiRow = row(wifi);
        wifiOn = helperButton(wifiRow, Texts.WIFI_ON);
        wifiOff = helperButton(wifiRow, Texts.WIFI_OFF);
        wifiOn.setOnClickListener(v -> change("wifi_fast on", wifiValue));
        wifiOff.setOnClickListener(v -> change("wifi_fast off", wifiValue));

        LinearLayout reopen = card(list, Texts.REOPEN_TITLE, Texts.REOPEN_HELP);
        reopenValue = value(reopen);
        LinearLayout reopenRow = row(reopen);
        reopenOn = helperButton(reopenRow, Texts.WIFI_ON);
        reopenOff = helperButton(reopenRow, Texts.WIFI_OFF);
        reopenOn.setOnClickListener(v -> change("reopen on", reopenValue));
        reopenOff.setOnClickListener(v -> change("reopen off", reopenValue));

        if (SHOW_CHARGE_LIMIT) {
            LinearLayout limit = card(list, Texts.LIMIT_TITLE, Texts.LIMIT_HELP);
            limitValue = value(limit);
            LinearLayout limitRow = row(limit);
            for (final int percent : new int[]{60, 70, 80, 90, 100}) {
                helperButton(limitRow, percent + " %").setOnClickListener(v -> change("set yvr_battery_plugin_limit " + percent, limitValue));
            }
        }

        return scroll;
    }

    public void onShow() {
        activity.later(() -> {
            final String ping = activity.shell.request("ping");
            final String limit = Settings.System.getString(activity.getContentResolver(), "yvr_battery_plugin_limit");
            final String cpuMax = firstLine("/sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq");
            activity.main.post(() -> {
                connected = ShellClient.ok(ping);
                connection.setText(connected ? Texts.CONNECTED : Texts.NEEDS_PC);
                connection.setTextColor(connected ? Ui.MUTED : Ui.ACCENT);
                for (Button b : needsHelper) b.setEnabled(connected);
                for (Button b : needsHelper) b.setAlpha(connected ? 1f : 0.45f);
                showWifi(connected ? (ShellClient.detail(ping).contains("wifi_fast=on") ? "on" : "off") : null);
                showReopen(connected ? field(ShellClient.detail(ping), "reopen") : null);
                showLevel(connected ? field(ShellClient.detail(ping), "level") : null, connected ? field(ShellClient.detail(ping), "level_state") : null);
                String steam = connected ? field(ShellClient.detail(ping), "steamlink") : null;
                steamValue.setText(steam == null ? Texts.COULD_NOT_READ : Texts.steam(steam));
                if (limitValue != null) limitValue.setText(limit == null ? Texts.COULD_NOT_READ : limit + " %");
                powerValue.setText(powerMode(cpuMax));
            });
        });
    }

    /** Whether the line about VR games shows under the apps; on unless the person turned it off. */
    static boolean showVrNote(android.content.Context c) {
        return c.getSharedPreferences(PREFS, android.content.Context.MODE_PRIVATE).getBoolean(NOTE_KEY, true);
    }

    private void setNote(boolean on) {
        activity.getSharedPreferences(PREFS, android.content.Context.MODE_PRIVATE).edit().putBoolean(NOTE_KEY, on).apply();
        showNote();
    }

    private void showNote() {
        boolean on = showVrNote(activity);
        noteValue.setText(on ? Texts.WIFI_ON : Texts.WIFI_OFF);
        Ui.style(noteOn, on);
        Ui.style(noteOff, !on);
    }

    /** The value of "name=value" in the helper's ping reply, or null. */
    static String field(String reply, String name) {
        for (String part : reply.split(" ")) if (part.startsWith(name + "=")) return part.substring(name.length() + 1);
        return null;
    }

    /** One half-degree step, kept within -2 .. 2, as one-decimal text. */
    static String step(String degrees, double delta) {
        double value = Math.max(-2.0, Math.min(2.0, Double.parseDouble(degrees) + delta));
        if (value == 0.0) value = 0.0;
        return String.format(java.util.Locale.ROOT, "%.1f", value);
    }

    private void tilt(double delta) {
        setLevel(level.mode().equals("off") ? "fixed" : level.mode(), step(level.degrees(), delta));
    }

    private void setLevel(String mode, String degrees) {
        level.ask(mode, degrees);
        change(mode.equals("off") ? "level off" : "level " + mode + " " + degrees, levelValue, level::answered);
    }

    private void showLevel(String read, String state) {
        if (read == null || !read.contains(":")) {
            levelValue.setText(Texts.COULD_NOT_READ);
            levelState.setText("");
            return;
        }
        String levelMode = read.substring(0, read.indexOf(':')), levelDegrees = read.substring(read.indexOf(':') + 1);
        level.read(levelMode, levelDegrees);
        String[] modes = {"off", "fixed", "follow_head"};
        for (int i = 0; i < modes.length; i++) Ui.style(levelButtons.get(i), modes[i].equals(levelMode));
        String name = levelMode.equals("fixed") ? Texts.LEVEL_FIXED : levelMode.equals("follow_head") ? Texts.LEVEL_FOLLOW : Texts.LEVEL_OFF;
        String text = levelMode.equals("off") ? name : name + " · " + (levelDegrees.startsWith("-") ? "" : "+") + levelDegrees + "°";
        levelValue.setText(text);
        levelState.setText("paused".equals(state) ? Texts.LEVEL_PAUSED : "unavailable".equals(state) ? Texts.LEVEL_UNAVAILABLE : "");
    }

    private void showReopen(String state) {
        reopenValue.setText(state == null ? Texts.COULD_NOT_READ : state.equals("on") ? Texts.WIFI_ON : Texts.WIFI_OFF);
        Ui.style(reopenOn, "on".equals(state));
        Ui.style(reopenOff, "off".equals(state));
    }

    private void showWifi(String state) {
        wifiValue.setText(state == null ? Texts.COULD_NOT_READ : state.equals("on") ? Texts.WIFI_ON : Texts.WIFI_OFF);
        Ui.style(wifiOn, "on".equals(state));
        Ui.style(wifiOff, "off".equals(state));
    }

    /** The Manager's three modes, recognised by the CPU maximum they set (HeadsetLauncher/StandaloneControl/energy_profile.py). */
    static String powerMode(String cpuMax) {
        Integer khz = parse(cpuMax);
        if (khz == null) return Texts.COULD_NOT_READ;
        if (khz == 2361600) return Texts.POWER_DEFAULT;
        if (khz == 1920000) return Texts.POWER_ECO;
        if (khz == 1382400) return Texts.POWER_ULTRA;
        return Texts.POWER_CUSTOM;
    }

    private interface Answered { void now(boolean kept); }

    private void change(final String request, final TextView result) {
        change(request, result, kept -> { });
    }

    private void change(final String request, final TextView result, final Answered answered) {
        result.setText("…");
        activity.later(() -> {
            final String reply = activity.shell.request(request);
            activity.main.post(() -> {
                answered.now(ShellClient.ok(reply));
                if (!ShellClient.ok(reply)) {
                    result.setText(String.format(Texts.NOT_SAVED, reply == null ? Texts.NEEDS_PC : ShellClient.detail(reply)));
                    result.setTextColor(Ui.DANGER);
                } else {
                    result.setTextColor(Ui.INK);
                    onShow();   // only after a change that went through: a refresh would wipe the message of one that did not
                }
            });
        });
    }

    private void fixTracking() {
        trackingResult.setText("…");
        activity.later(() -> {
            final String reply = activity.shell.request("fix_tracking", 60000);   // it waits for the mode the headset really runs in
            activity.main.post(() -> trackingResult.setText(trackingAnswer(reply)));
        });
    }

    /** What Fix tracking says for the helper's reply (null: the helper is not running). It saves nothing, so never "Not saved". */
    static String trackingAnswer(String reply) {
        if (reply == null) return Texts.NEEDS_PC;
        if (ShellClient.ok(reply)) return Texts.TRACKING_DONE;
        if ("err tracking_pending".equals(reply)) return Texts.TRACKING_PENDING;
        if (reply.startsWith("err three_dof")) return Texts.TRACKING_3DOF;
        if (reply.startsWith("err not_6dof")) return Texts.TRACKING_NOT_6DOF;
        // "failed" carries a program's error (a command of the headset that did not end), not a sentence for the person.
        String sentence = reply.startsWith("err failed") ? "" : ShellClient.detail(reply);
        return sentence.isEmpty() ? Texts.TRACKING_PENDING : sentence;
    }

    static Integer parse(String text) {
        if (text == null) return null;
        String t = text.trim();
        return t.matches("-?[0-9]{1,9}") ? Integer.valueOf(t) : null;
    }

    private static String firstLine(String path) {
        try (BufferedReader r = new BufferedReader(new FileReader(path))) { return r.readLine(); } catch (Exception e) { return null; }
    }

    private void heading(LinearLayout parent, String title) {
        TextView h = Ui.text(activity, title, 28, Ui.INK, true);
        h.setPadding(0, Ui.dp(activity, 8), 0, Ui.dp(activity, 10));
        parent.addView(h);
    }

    private LinearLayout card(LinearLayout parent, String title, String help) {
        LinearLayout c = new LinearLayout(activity);
        c.setOrientation(LinearLayout.VERTICAL);
        int pad = Ui.dp(activity, 20);
        c.setPadding(pad, pad, pad, pad);
        c.setBackground(Ui.rounded(Ui.CARD, Ui.dp(activity, 16)));
        c.addView(Ui.text(activity, title, 24, Ui.INK, true));
        TextView h = Ui.text(activity, help, 18, Ui.MUTED, false);
        h.setPadding(0, Ui.dp(activity, 6), 0, Ui.dp(activity, 10));
        c.addView(h);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = Ui.dp(activity, 16);
        parent.addView(c, lp);
        return c;
    }

    private TextView value(LinearLayout card) {
        TextView v = Ui.text(activity, "", 20, Ui.INK, true);
        v.setPadding(0, Ui.dp(activity, 6), 0, Ui.dp(activity, 6));
        card.addView(v);
        return v;
    }

    private LinearLayout row(LinearLayout card) {
        LinearLayout r = new LinearLayout(activity);
        r.setOrientation(LinearLayout.HORIZONTAL);
        android.widget.HorizontalScrollView slide = new android.widget.HorizontalScrollView(activity);
        slide.addView(r);
        card.addView(slide);
        return r;
    }

    private Button helperButton(LinearLayout row, String label) {
        Button b = Ui.button(activity, label, false);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.setMarginEnd(Ui.dp(activity, 10));
        row.addView(b, lp);
        needsHelper.add(b);
        return b;
    }
}
