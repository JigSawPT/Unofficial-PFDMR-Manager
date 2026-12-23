package pt.pfdm.hub;

import android.view.View;

/**
 * One tab of the app. The app is the hub for what comes later: a new tab is one class and one line in
 * HubActivity.TABS, nothing else changes.
 */
interface HubTab {
    String title();

    /** Built once, the first time the tab is shown. */
    View create(HubActivity activity);

    /** Called every time the tab comes to the front (re-read what it shows). */
    void onShow();
}
