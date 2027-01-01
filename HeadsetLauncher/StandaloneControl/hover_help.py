"""Plain English hover help; importing this module does not create a window."""

TEXT = {
    'Hide panel': 'Hides this side panel. Click the strip to show it again. The session keeps running.',
    'layoutShowPanel': 'Shows this side panel again. The session keeps running.',
    'layoutGroup': 'Shows or hides this group. The session keeps running.',
    'pageScroll': 'Scroll to see the rest of this window. This does not send input to the headset.',
    'layoutScroll': 'Scrolls the controls in this side panel without changing the headset.',
    'appChoice': 'Chooses the app to start when this panel is used on its own.',
    'playCanvas': 'In Cursor mode, click and scroll in the image. During an app change, wait for the new picture before clicking. In Motion controllers mode, aim and select in the current app.',
    'Start': 'Starts control of the chosen app or attaches to the current headset app.',
    'Stop session': 'Ends this control session and restores the headset settings it changed. Does the same as the "Stop session" button in the main window. If the Manager closes, the session ends too.',
    'Capture mouse': 'Keeps the mouse in this window for relative aiming; press again or Right Ctrl + Esc to release it.',
    'Release mouse (RCtrl+Esc)': 'Keeps the mouse in this window for relative aiming; press again or Right Ctrl + Esc to release it.',
    'Keys': 'Shows or hides the table of keys that drive the virtual controllers.',
    'Fullscreen (RCtrl+F)': 'Switches the headset picture between fullscreen and its previous window. Key: RCtrl+F.',
    'pcvr Fullscreen (RCtrl+F)': 'Switches the game picture between fullscreen and its previous window. It does not capture the mouse. Key: RCtrl+F.',
    'videoView': 'Chooses 2D left eye or 3D Half SBS. Cursor and Align aim select through the left eye.',
    'videoMirror': 'Standard shows what you see in the lenses, including games\' start screens and the room. Raw is the headset\'s own picture of the eye: sharper and lighter on the headset, but some games\' start screens do not show, nor the room when the headset has no 6DoF. The picture stays while the mirror changes.',
    'Use gamepad (RCtrl+G)': 'Uses one Windows XInput gamepad as both virtual controllers. Off by default. Keys shows the mapping; Right Ctrl + Esc turns it off.',
    'play Use gamepad (RCtrl+G)': 'Uses the selected gamepad mode: VR motion controllers by default, or an Android gamepad for a focused 2D headset app. Off by default; RCtrl+G or Right Ctrl + Esc here turns it off.',
    'gamepadMode': 'VR motion controllers uses the existing two-hand mapping. Android gamepad forwards the PC pad to a focused 2D headset app; it stays on in the background until RCtrl+G off, Right Ctrl + Esc here or the "Stop session" button.',
    'buttonPress': "How long a quick click or key tap stays pressed in the app. Automatic adjusts to the app's speed. Short makes rapid presses reach fast games sooner; if an app misses some presses, go back to Automatic. Long helps a slow app that misses quick clicks. Saved for future sessions.",
    'keysTable': 'The same keyboard and controller reference as the host control window.',
    'releaseInputs': 'Releases held inputs and leaves the control session running.',
    'Headset view': 'Shows the headset picture, as seen in the lenses.',
    'Select headset apps': 'Reads the installed launchable apps through the current control session so you can choose one.',
    'appPickerList': 'Choose an installed app, then press the "Open on headset" button. The image confirms whether it opened.',
    'Open on headset': 'Requests opening the selected installed app on the headset; check the result in the image.',
    'Refresh list': 'Reads the installed app list again through the current headset control session.',
    'Close': 'Closes this box without choosing an action.',
    'A (Space)': 'Presses and releases the right controller A button once.',
    'B (R)': 'Presses and releases the right controller B button once.',
    'Trigger (left click)': 'Presses and releases the right controller trigger once.',
    'Reset controllers (Z)': 'Returns both virtual controllers to their starting position and direction.',
    'Mouse turns the view (M)': 'On: the mouse turns the view instead of aiming the controller. With the mouse free, drag on the picture with the left button; with the mouse captured, just move it. Off: the mouse aims, and holding the right button turns the view for a moment. Key: M.',
    'Cursor mode': 'Switches control on in Cursor mode in this window, or changes to it from Motion controllers mode. When Cursor mode is already on, switches control off: the picture keeps running. Does the same as the "Cursor mode" button in the main window. If Cursor mode fails to start, return to Home and press the "Cursor mode" button to try again.',
    'Motion controllers mode': 'Switches control on in Motion controllers mode in this window, or changes to it from Cursor mode. When it is already on, switches control off: the picture keeps running. Does the same as the "Motion controllers mode" button in the main window.',
    'Home (RCtrl+H)': 'Shows the headset Home and keeps the control session running.',
    'Read system dialog': 'Reads the Android system dialog so you can choose one of its visible actions.',
    'Type text': 'Opens a box for text to send to the field you already selected in the headset app.',
    'Click image to aim': 'Click a target in the left-eye picture to aim and pull the selected trigger. Use the "Align aim" button if the ray misses. Clear for relative hand movement.',
    'Align aim (experimental)': 'Measures the visible ray at six positions to align mouse pointing in the current immersive app; press again to cancel.',
    'textEntry': 'Enter the text to send to the headset field; nothing is sent until you press the "Send text" button.',
    'hardwareKeyboard': 'Uses a temporary keyboard for apps that ignore ordinary typing; preparation takes a few seconds.',
    'Send text': 'Sends this text once to the selected headset app and closes this box.',
    'Cancel': 'Closes this box without sending text.',
    'Refresh system dialog': 'Reads the current system dialog again without choosing an action.',
    'systemAction': 'Sends only the Android dialog action whose label you choose.',
    'pcvrCanvas': 'Click here to aim and drive both PC VR controllers. Right Ctrl + Esc gives the mouse back.',
    # Control window: each click presses and releases once, like a short key press.
    'Trigger (V)': 'Presses and releases the left controller trigger once. Key: V.',
    'Grip (Shift)': 'Presses and releases the left controller grip once. Key: Shift.',
    'X (X)': 'Presses and releases the left controller X button once. Key: X.',
    'Y (C)': 'Presses and releases the left controller Y button once. Key: C.',
    'Stick up (W)': 'Moves the left stick up for one press. Key: W.',
    'Stick down (S)': 'Moves the left stick down for one press. Key: S.',
    'Stick left (A)': 'Moves the left stick left for one press. Key: A.',
    'Stick right (D)': 'Moves the left stick right for one press. Key: D.',
    'Stick up (I)': 'Moves the right stick up for one press. Key: I.',
    'Stick down (K)': 'Moves the right stick down for one press. Key: K.',
    'Stick left (Q)': 'Moves the right stick left for one press. Key: Q.',
    'Stick right (E)': 'Moves the right stick right for one press. Key: E.',
    'mouseHand': 'Selects the controller moved by the mouse. Hold G to move its position. Release G to rotate it.',
    'System (N)': 'Presses and releases the right controller system button. Key: N.',
    'Stick click (B)': 'Presses and releases the right controller stick. Key: B.',
    'Menu (Tab)': 'Presses and releases the left controller menu button once. Key: Tab.',
    'play Headset settings': "Opens the headset's own Settings panel in Home. Press again to close it.",
    'play Straighten picture on PC': "Straightens the picture on your PC when the headset is resting at an angle. The view inside the headset stays unchanged. Untick it when you put the headset on.",
    'levelHeadsetView': "Experimental. Fine-tunes a slightly tilted horizon while wearing the headset, limited to 2° either way. Fixed levels the view straight ahead; Follow head is meant to keep the same tilt as you turn, but the tilt you see can still change as you turn your head, in both. Put back when the session ends.",
    'levelHeadsetDegrees': "How much to tilt the horizon inside the headset, in 0.5° steps from -2° to +2°. Negative tilts left, positive tilts right. Put back when the session ends.",
    'play Headset displays on / off': "Turns the headset's own displays on or off while the session runs. Off saves power when nobody wears the headset; on lets you see inside it. The picture on this PC stays either way.",
    'pcvr Headset displays on / off': "Turns the headset's own displays on or off while the PC VR connection stays open. Turn them off when nobody is wearing the headset.",
    'play Long press': 'Holds the left Menu for 1.5 seconds. Opens the Virtual Desktop menu during VR and goes back in Wolvic. Available in Motion controllers mode and while mirroring with motion control off.',
    'Stick click (Left Ctrl)': 'Presses and releases the left stick click once. Key: Left Ctrl.',
    'Grip (F)': 'Turns the right controller grip on or off, like the F key. Press again to let go.',
    'Reset mouse/keyboard view (Home)': 'Undoes the view rotation you made with the mouse or keyboard. Returns to the direction the headset is facing. Key: Home on the keyboard.',
    'Screenshot (RCtrl+S)': 'Saves the original image, the displayed view and a capture record in Pictures/PFDM Manager. Key: RCtrl+S.',
    'Open captures folder': 'Opens the folder on this PC where headset screenshots and videos are saved.',
    'Retry': 'Attempts to start the session again without closing this window.',
    'Take back headset control': 'Stops stale helpers, clears an abandoned lock, and restores the headset so you can retry.',
    'Got it': 'Dismisses this first-time quick-control guide.',
    'Screenshot': 'Saves the current picture in Pictures/PFDM Manager.',
    'Straighten': 'Levels the picture on this PC only. Press again to undo it. The view in the headset stays unchanged.',
    'Undo straighten': 'Shows the original picture from the headset again.',
    'Show controls': 'Expands the side panels to switch control modes or access session tools.',
    'Fix tracking': 'Toggles headset tracking off and on again to clear a stuck Lost Tracking card.',
    'Record 10 s': 'Records up to ten seconds of the current picture in Videos/PFDM Manager, without sound. Press the "Stop recording" button to finish early.',
    'Stop recording': 'Finishes this video recording early; the mirror and control session keep running.',
    'Performance (RCtrl+P)': 'Shows read-only app FPS, runtime CPU/GPU, battery and net current from the active session, with source/read ages. No extra headset app is installed. Key: RCtrl+P.',
    'PERFORMANCE (RCtrl+P)': 'Shows read-only app FPS, runtime CPU/GPU, battery and net current from the active session, with source/read ages. No extra headset app is installed. Key: RCtrl+P.',
    'Hide performance (RCtrl+P)': 'Hides the performance panel. Readings pause when CSV logging is also off. Key: RCtrl+P.',
    'Log performance to CSV (RCtrl+L)': 'Logs the same performance samples shown here to telemetry.csv in this session folder. The "Stop session" button closes the file. Key: RCtrl+L.',
    # PC VR controllers window: the controller button is held while this button is held down.
    'pcvr Trigger (V)': 'Holds the left controller trigger while you hold this button down. Key: V.',
    'pcvr Grip (Shift)': 'Holds the left controller grip while you hold this button down. Key: Shift.',
    'pcvr X (X)': 'Holds the left controller X button while you hold this button down. Key: X.',
    'pcvr Y (C)': 'Holds the left controller Y button while you hold this button down. Key: C.',
    'pcvr Menu (Tab)': 'Holds the left controller menu button while you hold this button down. Key: Tab.',
    'pcvr Stick click (Left Ctrl)': 'Holds the left stick click while you hold this button down. Key: Left Ctrl.',
    'pcvr Trigger (left click)': 'Holds the right controller trigger while you hold this button down. Key: left click.',
    'pcvr A (Space)': 'Holds the right controller A button while you hold this button down. Key: Space.',
    'pcvr B (R)': 'Holds the right controller B button while you hold this button down. Key: R.',
    'pcvr Reset controllers (Z)': 'Turns both controllers to face straight ahead again; their position stays. Key: Z.',
    'Menu press': "Closes the Virtual Desktop menu if it is open and returns to the game.",
    'Menu long press': "Opens the Virtual Desktop menu over the game with a 1.5-second left Menu press.",
    'Stop virtual controllers': 'Switches the two virtual controllers off and keeps the connection. The physical controllers work again only after SteamVR restarts.',
    'Restart SteamVR': 'Closes the game and restarts SteamVR, so the physical controllers get the left and right roles back. Steam and Virtual Desktop stay open.',
}


def purpose(kind, label, scope):
    # Layout-only line breaks keep the same approved label and explanation.
    label = ' '.join(label.split())
    if scope == 'system' and kind in ('TButton', 'Button'):
        return TEXT['Refresh system dialog' if label in ('Refresh', 'Refresh system dialog') else 'systemAction']
    if kind in ('TCombobox', 'Combobox'):
        return TEXT['appChoice']
    if kind in ('TEntry', 'Entry'):
        return TEXT['textEntry']
    if kind in ('Scale', 'TScale'):
        return TEXT['levelHeadsetDegrees']
    if kind == 'Canvas':
        return TEXT['pcvrCanvas' if scope == 'pcvr' else 'playCanvas']
    for mode in ('Cursor mode', 'Motion controllers mode'):
        # The button of the mode that is on says 'Turn off'; the explanation is the same.
        if label == 'Turn off ' + mode:
            return TEXT[mode]
    if label in ('Mouse hand: Right (H)', 'Mouse hand: Left (H)'):
        return TEXT['mouseHand']
    if label.startswith('Use a temporary hardware keyboard'):
        return TEXT['hardwareKeyboard']
    if scope + ' ' + label in TEXT:
        return TEXT[scope + ' ' + label]
    return TEXT.get(label)


def picture_tip_position(canvas, area, pointer_y, width, height):
    """Keep initial help away from the target and the middle of the picture."""
    from control_layout import clamped_position
    left, top, right, bottom = canvas
    top, bottom = max(top, area[1]), min(bottom, area[3])
    x = (max(left, area[0]) + min(right, area[2]) - width) // 2
    y = bottom - height if 2 * pointer_y < top + bottom else top
    return clamped_position((x, y, x + width, y + height), area)


class HoverHelp:
    def __init__(self, widget, text, enabled=lambda: True, once=False):
        self.widget, self.text, self.enabled = widget, text, enabled
        # once: for the picture itself, where the pointer rests most of the time. The help is shown the first time
        # only and goes away by itself, so it does not sit over the image.
        self.once, self.shown = once, False
        self.pending = None
        self.popup = None
        # Add bindings; never replace the app's capture, focus or click handlers.
        widget.bind('<Enter>', self.enter, add='+')
        for event in ('<Leave>', '<ButtonPress>', '<KeyPress>', '<FocusOut>', '<Destroy>'):
            widget.bind(event, self.hide, add='+')

    def enter(self, event=None):
        self.hide()
        if self.enabled() and not (self.once and self.shown):
            self.pending = self.widget.after(600, self.show)

    def for_something_inside(self):
        """The pointer went straight to something inside this widget: Windows tells both, and two helps showed, the panel's over the
        button's own. A picture or a list explains only itself; any other widget gives way to what has a help of its own."""
        from tkinter import TclError
        try:
            under = self.widget.winfo_containing(*self.widget.winfo_pointerxy())
            if under is None or under is self.widget:
                return False
            inside, own = under, False
            while inside is not None and inside is not self.widget:
                own = own or getattr(inside, '_pfdm_hover_help', None) is not None
                inside = getattr(inside, 'master', None)
            return inside is self.widget and (own or self.widget.winfo_class() == 'Canvas')
        except (TclError, KeyError):       # KeyError: the pointer is over a combo box's open list, which tkinter does not know
            return False

    def show(self):
        self.pending = None
        if self.enabled() and self.widget.winfo_exists() and not self.for_something_inside():
            self.popup = self.create_popup()
            if self.once:
                self.shown = True
                self.pending = self.widget.after(5000, self.hide)

    def create_popup(self):
        import tkinter as tk
        popup = tk.Toplevel(self.widget)
        from control_layout import logical_work, clamped_position
        area = logical_work(self.widget, self.widget)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.attributes('-topmost', True)
        # Same dark look as the main window's hover help (Theme.Tip): raised surface, light text.
        popup.configure(background='#3a4049')
        tk.Label(popup, text=self.text, justify='left', wraplength=min(max(1, area[2]-area[0]-28), round(360*self.widget.winfo_fpixels("1i")/96)),
                 background='#272b32', foreground='#e2e5ea', relief='flat', borderwidth=0,
                 padx=10, pady=7, font=('Segoe UI', -round(10*self.widget.winfo_fpixels('1i')/72))).pack(padx=1, pady=1)
        popup.update_idletasks()
        width, height = popup.winfo_reqwidth(), popup.winfo_reqheight()
        if self.once:
            x, y = self.widget.winfo_rootx(), self.widget.winfo_rooty()
            top, bottom = y, y + self.widget.winfo_height()
            for child in self.widget.winfo_children():
                if child.winfo_ismapped() and child.winfo_manager() == 'place':
                    anchor = child.place_info().get('anchor')
                    if anchor == 's':
                        bottom = min(bottom, child.winfo_rooty())
                    elif anchor in ('n', 'nw'):
                        top = max(top, child.winfo_rooty() + child.winfo_height())
            canvas = (x, top, x + self.widget.winfo_width(), bottom)
            point = picture_tip_position(canvas, area, self.widget.winfo_pointery(), width, height)
        else:
            x, y = self.widget.winfo_pointerx() + 16, self.widget.winfo_pointery() + 20
            point = clamped_position((x, y, x + width, y + height), area)
        popup.geometry('+%d+%d' % point)
        popup.deiconify()
        # No focus, grab, raw input or session callback is used by this window.
        return popup

    def hide(self, event=None):
        from tkinter import TclError
        pending, self.pending = self.pending, None
        popup, self.popup = self.popup, None
        if pending is not None:
            try: self.widget.after_cancel(pending)
            except TclError: pass  # The containing window may already be gone.
        if popup is not None:
            try: popup.destroy()
            except TclError: pass


def hide_controls(root):
    """Cancel pending and visible help without changing app bindings or focus."""
    tip = getattr(root, '_pfdm_hover_help', None)
    if tip is not None:
        tip.hide()
    for child in root.winfo_children():
        hide_controls(child)

def apply_controls(root, scope, *, enabled=lambda: True):
    """Apply once after creation; call again only after adding dynamic controls."""
    for widget in [root, *root.winfo_children()]:
        if widget is not root:
            apply_controls(widget, scope, enabled=enabled)
    kind = root.winfo_class()
    if kind not in ('TButton','Button','TCheckbutton','Checkbutton','TCombobox','Combobox','TEntry','Entry','Scale','TScale','Canvas'):
        return
    label = str(root.cget('text')) if kind in ('TButton','Button','TCheckbutton','Checkbutton') else ''
    text = purpose(kind, label, scope)
    if text and not hasattr(root, '_pfdm_hover_help'):
        root._pfdm_hover_help = HoverHelp(root, text, enabled, once=kind == 'Canvas')
