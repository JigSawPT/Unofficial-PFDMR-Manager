package pt.pfdm.hub;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** A 2D window in the headset's Home: a title, a row of tabs and the tab's content. */
public final class HubActivity extends Activity {
    /** The tabs, in order. Add a tab here. */
    static List<HubTab> tabs() {
        List<HubTab> list = new ArrayList<>();
        list.add(new AppsTab());
        list.add(new SettingsTab());
        return list;
    }

    static final String STEAM_LINK = "com.valvesoftware.steamlinkvr";

    final ExecutorService background = Executors.newSingleThreadExecutor();
    final Handler main = new Handler(Looper.getMainLooper());
    ShellClient shell;
    private final List<HubTab> tabs = tabs();
    private final List<Button> buttons = new ArrayList<>();
    private final List<View> views = new ArrayList<>();
    private FrameLayout content;
    private int current = -1;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        shell = new ShellClient(this);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Ui.BACKGROUND);
        int pad = Ui.dp(this, 24);
        root.setPadding(pad, pad, pad, pad);
        root.addView(Ui.text(this, Texts.TITLE, 30, Ui.INK, true));
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setPadding(0, Ui.dp(this, 16), 0, Ui.dp(this, 16));
        for (int i = 0; i < tabs.size(); i++) {
            final int index = i;
            Button b = Ui.button(this, tabs.get(i).title(), false);
            b.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) { show(index); }
            });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.setMarginEnd(Ui.dp(this, 12));
            bar.addView(b, lp);
            buttons.add(b);
            views.add(null);
        }
        root.addView(bar);
        content = new FrameLayout(this);
        root.addView(content, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        setContentView(root);
        show(state != null ? state.getInt("tab", 0) : 0);
    }

    void show(int index) {
        if (index < 0 || index >= tabs.size()) index = 0;
        if (views.get(index) == null) views.set(index, tabs.get(index).create(this));
        content.removeAllViews();
        content.addView(views.get(index));
        for (int i = 0; i < buttons.size(); i++) Ui.style(buttons.get(i), i == index);
        current = index;
        tabs.get(index).onShow();
    }

    /**
     * Steam Link from this app, from the Apps grid or the Settings card: only through the helper, which answers its
     * permissions and has the Manager's keeper watch it before its first image. Without the helper the app
     * does not open it by another door; it says what is missing.
     */
    /** Runs a job in the background; after onDestroy a late job is dropped, not a crash. */
    void later(Runnable job) {
        try {
            background.execute(job);
        } catch (java.util.concurrent.RejectedExecutionException closed) { }
    }

    /** Steps out of the way after opening an app in its own window, without touching the shell helper. */
    void stepOutOfWay() {
        if (!isFinishing()) finishAndRemoveTask();
    }

    void openSteamLink(final TextView result) {
        result.setTextColor(Ui.MUTED);
        result.setText(String.format(Texts.APPS_OPENING, "Steam Link"));
        later(() -> {
            final String reply = shell.request("open_steamlink");
            main.post(() -> {
                if (ShellClient.ok(reply)) {
                    stepOutOfWay();
                    return;
                }
                result.setTextColor(reply == null ? Ui.ACCENT : Ui.DANGER);
                result.setText(reply == null ? Texts.STEAMLINK_NEEDS_PC
                        : reply.startsWith("err absent") ? Texts.STEAMLINK_ABSENT
                        : reply.startsWith("err keeper_absent") ? Texts.STEAMLINK_NO_WATCH : Texts.STEAMLINK_OPEN_FAILED);
            });
        });
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (current >= 0) tabs.get(current).onShow();
    }

    @Override
    protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        state.putInt("tab", Math.max(0, current));
    }

    @Override
    protected void onDestroy() {
        background.shutdownNow();
        super.onDestroy();
    }
}
