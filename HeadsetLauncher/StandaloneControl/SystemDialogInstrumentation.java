package pt.pfdm.systemdialogs;

import android.app.Instrumentation;
import android.app.UiAutomation;
import android.os.Bundle;
import android.view.accessibility.AccessibilityNodeInfo;
import java.util.Arrays;
import java.util.TreeSet;
import java.util.List;
import java.util.Set;
import java.security.MessageDigest;
import java.nio.charset.StandardCharsets;
import org.json.JSONArray;
import org.json.JSONObject;

/** Explicit user actions on the current Android permission dialog. */
public final class SystemDialogInstrumentation extends Instrumentation {
    private Bundle arguments;
    private static final String PACKAGE = "com.android.permissioncontroller";
    private static final String PREFIX = PACKAGE + ":id/";
    private static final Set<String> BUTTONS = new TreeSet<String>(Arrays.asList(
        "permission_allow_button", "permission_allow_foreground_only_button",
        "permission_allow_one_time_button", "permission_deny_button",
        "permission_deny_and_dont_ask_again_button", "permission_allow_selected_button"));

    public void onCreate(Bundle args) {
        super.onCreate(args);
        arguments = args == null ? new Bundle() : args;
        start();
    }

    public void onStart() {
        Thread deadline = new Thread(new Runnable() {
            public void run() {
                try { Thread.sleep(18000); } catch (InterruptedException ignored) { }
                android.os.Process.killProcess(android.os.Process.myPid());
            }
        });
        deadline.setDaemon(true);
        deadline.start();
        Bundle result = new Bundle();
        AccessibilityNodeInfo root = null;
        try {
            UiAutomation automation = getUiAutomation();
            automation.waitForIdle(300, 4000);
            root = automation.getRootInActiveWindow();
            if (root == null || !PACKAGE.contentEquals(root.getPackageName()))
                throw new IllegalStateException("No supported Android permission dialog is active.");
            JSONObject payload = new JSONObject();
            payload.put("window", root.getWindowId());
            payload.put("package", PACKAGE);
            List<AccessibilityNodeInfo> messages = root.findAccessibilityNodeInfosByViewId(PREFIX + "permission_message");
            StringBuilder message = new StringBuilder();
            for (AccessibilityNodeInfo node : messages) {
                if (node.getText() != null) message.append(node.getText()).append('\n');
                node.recycle();
            }
            payload.put("message", message.toString().trim());
            StringBuilder identity = new StringBuilder(PACKAGE).append('\n').append(message.toString().trim()).append('\n');
            JSONArray buttons = new JSONArray();
            for (String name : BUTTONS) {
                List<AccessibilityNodeInfo> found = root.findAccessibilityNodeInfosByViewId(PREFIX + name);
                for (AccessibilityNodeInfo node : found) {
                    if (node.isVisibleToUser() && node.isEnabled() && node.isClickable()) {
                        JSONObject button = new JSONObject();
                        button.put("id", name);
                        button.put("label", String.valueOf(node.getText()));
                        buttons.put(button);
                        identity.append(name).append('\t').append(node.getText()).append('\n');
                    }
                    node.recycle();
                }
            }
            payload.put("buttons", buttons);
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(identity.toString().getBytes(StandardCharsets.UTF_8));
            StringBuilder token = new StringBuilder();
            for (byte value : digest) token.append(String.format("%02x", value & 255));
            payload.put("token", token.toString());
            String action = arguments.getString("action", "inspect");
            if ("click".equals(action)) {
                String resource = arguments.getString("resource", "");
                // Accessibility window IDs are reallocated when UiAutomation
                // reconnects. Bind to the actual request and available choices.
                if (message.toString().trim().length() == 0 || !token.toString().equals(arguments.getString("token", "")))
                    throw new IllegalStateException("The system dialog changed. Refresh before choosing again.");
                if (!BUTTONS.contains(resource)) throw new IllegalArgumentException("Unsupported permission action.");
                List<AccessibilityNodeInfo> found = root.findAccessibilityNodeInfosByViewId(PREFIX + resource);
                try {
                    if (found.size() != 1) throw new IllegalStateException("The chosen button is no longer unique.");
                    AccessibilityNodeInfo node = found.get(0);
                    if (!node.isVisibleToUser() || !node.isEnabled() || !node.isClickable()
                        || !PACKAGE.contentEquals(node.getPackageName()))
                        throw new IllegalStateException("The chosen button is no longer available.");
                    payload.put("accepted", node.performAction(AccessibilityNodeInfo.ACTION_CLICK));
                    payload.put("resource", resource);
                } finally {
                    for (AccessibilityNodeInfo node : found) node.recycle();
                }
            } else if (!"inspect".equals(action)) throw new IllegalArgumentException("Unsupported system dialog request.");
            result.putString("payload", payload.toString());
            finish(0, result);
        } catch (Exception error) {
            result.putString("error", error.toString());
            finish(1, result);
        } finally {
            if (root != null) root.recycle();
        }
    }
}
