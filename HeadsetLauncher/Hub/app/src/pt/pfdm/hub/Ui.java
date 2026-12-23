package pt.pfdm.hub;

import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.util.TypedValue;
import android.view.Gravity;
import android.widget.Button;
import android.widget.TextView;

/** The Manager's dark theme, with large text and large targets: the app is pointed at with a controller or a hand. */
final class Ui {
    static final int BACKGROUND = Color.rgb(20, 23, 28);
    static final int CARD = Color.rgb(29, 32, 37);
    static final int INK = Color.rgb(230, 234, 240);
    static final int MUTED = Color.rgb(154, 165, 181);
    static final int ACCENT = Color.rgb(240, 160, 90);
    static final int ACCENT_INK = Color.rgb(16, 21, 31);
    static final int BUTTON = Color.rgb(44, 50, 60);
    static final int DANGER = Color.rgb(240, 120, 110);

    private Ui() { }

    static int dp(Context c, float value) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value, c.getResources().getDisplayMetrics()));
    }

    static TextView text(Context c, String value, float sp, int color, boolean bold) {
        TextView t = new TextView(c);
        t.setText(value);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(color);
        if (bold) t.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        return t;
    }

    static GradientDrawable rounded(int color, float radius) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(radius);
        return d;
    }

    static Button button(Context c, String label, boolean selected) {
        Button b = new Button(c);
        b.setAllCaps(false);
        b.setText(label);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 22);
        b.setMinHeight(dp(c, 64));
        b.setMinWidth(dp(c, 120));
        b.setPadding(dp(c, 20), 0, dp(c, 20), 0);
        b.setGravity(Gravity.CENTER);
        style(b, selected);
        return b;
    }

    static void style(Button b, boolean selected) {
        b.setTextColor(selected ? ACCENT_INK : INK);
        b.setBackground(rounded(selected ? ACCENT : BUTTON, dp(b.getContext(), 12)));
    }
}
