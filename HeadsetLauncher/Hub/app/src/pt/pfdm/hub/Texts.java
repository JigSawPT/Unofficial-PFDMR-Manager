package pt.pfdm.hub;

/** Every sentence the person reads in the app, in one place. */
final class Texts {
    private Texts() { }

    static final String TITLE = "Unofficial PFDMR Manager";
    static final String TAB_APPS = "Apps";
    static final String TAB_SETTINGS = "Settings";

    // Apps
    static final String APPS_LOADING = "Reading the apps on this headset…";
    static final String APPS_EMPTY = "No apps found.";
    static final String APPS_VR_CONTROLLERS = "VR · needs controllers";
    static final String APPS_VR = "VR";
    static final String APPS_INSIDE = "2D apps inside this window";
    static final String APPS_INSIDE_HELP = "These opened inside this window the last time you opened them from here.";
    static final String APPS_WINDOW = "2D apps in their own window";
    static final String APPS_WINDOW_HELP = "These open in a window of their own in the headset.";
    static final String APPS_VR_SECTION = "VR games and apps";
    static final String APPS_VR_HELP = "These fill the headset. Opening one closes this window.";
    static final String APPS_SYSTEM = "System apps";
    static final String APPS_SYSTEM_HELP = "The headset's own parts and this Manager's helpers. Each says what it is. Opening some of them does nothing useful or can upset the headset.";
    static final String APPS_NOT_OPENED = "Not opened from here.";
    static final String APPS_YOU_ARE_IN_IT = "You are in it.";
    static final String APPS_OPENING = "Opening %s…";
    static final String APPS_OPEN_FAILED = "%s did not open. Try again from the headset's app library.";
    // Below the grid, with "Reopen this app after a VR game" on and off.
    static final String APPS_VR_CLOSES_REOPEN = "Opening a VR game closes this window, as the headset does with every 2D window. It comes back by itself when you leave the game.";
    static final String APPS_VR_CLOSES = "Opening a VR game closes this window, as the headset does with every 2D window. Open it again from your apps when you leave the game.";

    // Settings: connection to the PC helper
    static final String SECTION_OWN = "Works on its own";
    static final String SECTION_PC = "Needs the Manager on your PC";
    static final String CONNECTED = "The Manager on your PC starts this part once after each headset restart. After that your PC can be switched off until the next restart.";
    static final String NEEDS_PC = "Open the Manager on your PC to use these. It starts them once after each headset restart.";
    static final String COULD_NOT_READ = "Could not read this from the headset.";
    static final String SAVED = "Saved.";
    static final String NOT_SAVED = "Not saved: %s";

    // Settings rows
    static final String TRACKING_TITLE = "Fix lost tracking";
    static final String TRACKING_HELP = "If the headset shows Lost Tracking, this turns tracking off and on again, which clears it.";
    static final String TRACKING_BUTTON = "Fix tracking";
    static final String TRACKING_DONE = "Tracking turned off and on again.";
    static final String TRACKING_PENDING = "No answer yet. Tracking may still be restarting. Wait a moment and check whether it works.";
    static final String TRACKING_3DOF = "Tracking is set to head turning only, so it was left as it is.";
    static final String TRACKING_NOT_6DOF = "Tracking is on again, but the headset has not gone back to 6DoF yet. Wait a moment and try again.";

    static final String WIFI_TITLE = "Keep Wi-Fi awake";
    static final String WIFI_HELP = "Keeps the headset's Wi-Fi awake at all times, even with the Manager on your PC closed, so other streaming apps stutter less. Steam Link opened from here, Virtual Desktop and the Manager's own sessions already keep it awake by themselves. It may use more battery. Your saved choice comes back after a headset restart once the Manager on your PC starts this part again.";
    static final String WIFI_ON = "On";
    static final String WIFI_OFF = "Off";

    static final String LIMIT_TITLE = "Stop charging at";
    static final String LIMIT_HELP = "The battery level at which the headset stops charging while plugged in. A lower limit is kinder to the battery.";

    static final String REOPEN_TITLE = "Reopen this app after a VR game";
    static final String REOPEN_HELP = "The headset closes every 2D window when a VR game opens. With this on, this app comes back by itself when you leave the game.";

    static final String NOTE_TITLE = "Show the note about VR games";
    static final String NOTE_HELP = "The line under your apps that says opening a VR game closes this window.";

    static final String POWER_TITLE = "Power mode";
    static final String POWER_HELP = "Change the power mode in the Manager on your PC.";
    static final String POWER_DEFAULT = "Default";
    static final String POWER_ECO = "Eco";
    static final String POWER_ULTRA = "Ultra eco";
    static final String POWER_CUSTOM = "Custom limits";

    static final String LEVEL_TITLE = "Level headset view";
    static final String LEVEL_HELP = "Experimental. Tilts the horizon inside the headset, up to 2° either way, if it looks slightly slanted on your head. Fixed levels the view straight ahead; Follow head is meant to keep the same tilt as you turn, but the tilt you see can still change as you turn your head, in both. Your saved choice comes back after a headset restart once the Manager on your PC starts this part again.";
    static final String LEVEL_OFF = "Off";
    static final String LEVEL_FIXED = "Fixed";
    static final String LEVEL_FOLLOW = "Follow head";
    static final String LEVEL_LEFT = "− 0.5°";
    static final String LEVEL_RIGHT = "+ 0.5°";
    static final String LEVEL_PAUSED = "Paused while the Manager on your PC is in a session; it comes back after.";
    static final String LEVEL_UNAVAILABLE = "Not available right now. Open the Manager on your PC to set it up again.";

    static final String STEAMLINK_TITLE = "Steam Link";
    static final String STEAMLINK_HELP = "Steam Link asks for location and notifications each time it starts, and in VR that question can leave it stuck on a flat window or make the headset restart. This answers it once, for good. While Steam Link runs, Wi-Fi stays awake and Steam Link is put back in VR if it lands on the wrong screen.";
    static final String STEAMLINK_AUTO = "While the Manager's fix for this is on, this app answers Steam Link's location and notifications questions for you, so it never gets stuck on them in VR.";
    static final String STEAMLINK_BUTTON = "Get Steam Link ready";
    static final String STEAMLINK_OPEN = "Open Steam Link";
    static final String STEAMLINK_OPEN_FAILED = "Steam Link did not open. Try again in a moment.";
    static final String STEAMLINK_NO_WATCH = "Steam Link was not opened: the protection that stops it from restarting the headset is not running. Open the Manager on your PC.";
    static final String STEAMLINK_NEEDS_PC = "To open Steam Link from here, open the Manager on your PC first: it keeps Steam Link from restarting the headset.";
    static final String STEAMLINK_READY = "Ready.";
    static final String STEAMLINK_ABSENT = "Steam Link is not installed. Install it from the Manager on your PC.";
    static final String STEAMLINK_CHECKING = "Checking…";
    static final String STEAMLINK_SWITCHED_OFF = "Not answered: this fix is switched off in the Manager on your PC.";
    static final String STEAMLINK_NOT_ANSWERED = "The headset did not keep the answers. Try again in a moment.";

    /** What the helper's Steam Link state says (absent, switched_off, failed, ready); anything else is still being checked. */
    static String steam(String state) {
        return state.equals("ready") ? STEAMLINK_READY : state.equals("absent") ? STEAMLINK_ABSENT
                : state.equals("switched_off") ? STEAMLINK_SWITCHED_OFF : state.equals("failed") ? STEAMLINK_NOT_ANSWERED : STEAMLINK_CHECKING;
    }
}
