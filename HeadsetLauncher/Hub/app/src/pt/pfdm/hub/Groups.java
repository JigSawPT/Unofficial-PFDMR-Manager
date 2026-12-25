package pt.pfdm.hub;

import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;

/**
 * Which section of the Apps tab an app belongs in. The same rules are in the Manager on the PC
 * (StandaloneControl/app_groups.py and AppCatalogPanel.cs); a test fails when they differ.
 * Pure rules, no Android calls.
 */
final class Groups {
    private Groups() { }

    static final String INSIDE = "hub";      // 2D apps that open inside this window
    static final String WINDOW = "window";   // 2D apps that open in a window of their own
    static final String VR = "vr";           // immersive apps
    static final String SYSTEM = "system";   // the headset's own parts and the Manager's helpers
    static final String[] ORDER = {INSIDE, WINDOW, VR, SYSTEM};

    static final String[] SYSTEM_PREFIXES = {"com.yvr.", "com.pfdm.", "com.android.", "android."};
    static final Set<String> SYSTEM_PACKAGES = new HashSet<>(Arrays.asList("pt.pfdm.hub", "pt.pfdm.standaloneinput", "pt.pfdm.wifiauto"));
    static final Set<String> PC_VR_STREAMING = new HashSet<>(Arrays.asList("com.valvesoftware.steamlinkvr", "VirtualDesktop.Android"));
    // Parts of the headset's own software that are listed but not opened from here (the Home and the base screen lie under
    // this window; opening the others does nothing useful or upsets the headset). This app's own tile is not opened either.
    static final Set<String> NOT_OPENED = new HashSet<>(Arrays.asList("com.yvr.spatialhome", "com.yvr.main", "com.yvr.framework2d", "com.sohu.inputmethod.sogou.car", "com.sohu.inputmethod.sogou.vr", "pt.pfdm.standaloneinput", "com.yvr.eyecalibration", "com.yvr.handcalibration", "com.yvr.spacesetup", "com.yvr.roomsetting", "com.yvr.guardian", "com.yvr.yvrfactorytest"));
    static final String UNKNOWN_NOTE = "A system part of the headset.";
    static final Map<String, String> NOTES = new HashMap<>();

    private static void n(String pkg, String note) { NOTES.put(pkg, note); }

    static {
        n("com.yvr.appstore", "Find and install apps and games on the headset.");
        n("com.yvr.spatialhome", "The headset's Home, where your apps and windows are placed. Opening it from here does nothing.");
        n("com.yvr.main", "The headset's base screen behind the Home when no app is open. Opening it from here does nothing.");
        n("com.yvr.framework2d", "The headset's 2D window service: it gives 2D apps their windows in the Home.");
        n("com.yvr.picturebrowser", "Album: the photos and videos taken on the headset.");
        n("com.yvr.guardian", "The play-area boundary (Guardian) settings.");
        n("com.yvr.eyecalibration", "Sets the headset up for your eyes.");
        n("com.yvr.handcalibration", "Calibrates hand tracking.");
        n("com.yvr.roomsetting", "Room settings.");
        n("com.yvr.spacesetup", "Sets up your play space.");
        n("com.yvr.account", "Your Play For Dream account sign-in.");
        n("com.yvr.feedback", "Sends feedback to Play For Dream.");
        n("com.yvr.boxmanager", "Dream Box, a Play For Dream app.");
        n("com.yvr.launcher2d", "YVR Cinema: the headset's own video player.");
        n("com.yvr.yvrfactorytest", "The headset's factory test. Not for everyday use.");
        n("alvr.client.yvr", "PCVR Assistant: the headset's own PC streaming app.");
        n("com.android.settings", "Android settings of the headset.");
        n("com.android.documentsui", "Files: browse the files on the headset.");
        n("com.android.healthconnect.controller", "Android Health Connect: lets apps share health data.");
        n("org.chromium.chrome", "Browser: the headset's built-in web browser.");
        n("com.sohu.inputmethod.sogou.car", "Sogou keyboard: types text on the headset.");
        n("com.sohu.inputmethod.sogou.vr", "Sogou keyboard: types text on the headset.");
        n("pt.pfdm.hub", "This Manager's own app on the headset.");
        n("pt.pfdm.standaloneinput", "The Manager's helper on the headset: virtual controllers and input.");
        n("pt.pfdm.wifiauto", "The Manager's helper on the headset: keeps Wi-Fi debugging on.");
    }

    /** inside: the app was last opened by a plain start from this window, which puts it in this window. */
    static String classify(String pkg, Boolean vr, boolean system, boolean inside) {
        if (PC_VR_STREAMING.contains(pkg)) return VR;
        if (system || SYSTEM_PACKAGES.contains(pkg)) return SYSTEM;
        for (String prefix : SYSTEM_PREFIXES) if (pkg.startsWith(prefix)) return SYSTEM;
        if (Boolean.TRUE.equals(vr)) return VR;
        return inside ? INSIDE : WINDOW;
    }

    /**
     * False for a second tile of the same app with the same name and icon: nobody could tell them apart, and only the first in
     * Android's order is the app itself (a 3D engine can announce its helper screens as if they were apps).
     */
    static boolean newTile(Set<String> shown, String pkg, String label, int icon) {
        return shown.add(pkg + '\n' + icon + '\n' + label);
    }

    static String note(String pkg) {
        String found = NOTES.get(pkg);
        return found != null ? found : UNKNOWN_NOTE;
    }

    /** True when Hub should dismiss its own 2D window so the newly opened app is not hidden behind it. */
    static boolean shouldStepOutOfWay(boolean done, boolean inThisWindow) {
        return done && !inThisWindow;
    }
}
