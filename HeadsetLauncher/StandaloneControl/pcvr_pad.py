"""Small window that turns this PC's mouse and keyboard into the two emulated PC VR controllers.

It uses the same key layout as the Play window for headset apps (game_input.GameInput),
so one habit serves both: the mouse aims the right hand, left click is its trigger.
Keyboard and mouse input is window-local. The optional gamepad is polled only
while enabled and this window is focused (or explicitly using its test channel).
"""
from dataclasses import replace
import time
from game_input import GameInput, CONTROLLER_BUTTONS, hold, latin_key
from gamepad_input import GamepadInput, GAMEPAD_HELP
from hover_help import apply_controls,hide_controls
from pcvr_presentation import binding,request_fullscreen
from control_layout import place_after_map, ScrollPage

PRESENTATION_TITLE='Unofficial PFDMR Manager - PC VR game'  # The native game-picture window of this app.

def covers_monitor(window_rect, monitor_rect, tolerance=3):
    """True when the game picture fills its whole monitor (fullscreen)."""
    return window_rect is not None and monitor_rect is not None and all(abs(a-b)<=tolerance for a,b in zip(window_rect,monitor_rect))

def presentation_rects(title=PRESENTATION_TITLE):
    """Read-only: the game-picture window rectangle and its monitor rectangle, or (None, None)."""
    import ctypes as c
    from ctypes import wintypes as w
    user=c.WinDLL('user32',use_last_error=True)
    user.FindWindowW.argtypes=[w.LPCWSTR,w.LPCWSTR];user.FindWindowW.restype=w.HWND
    user.MonitorFromWindow.argtypes=[w.HWND,w.DWORD];user.MonitorFromWindow.restype=w.HANDLE
    class MonitorInfo(c.Structure):_fields_=[('size',w.DWORD),('monitor',w.RECT),('work',w.RECT),('flags',w.DWORD)]
    user.GetWindowRect.argtypes=[w.HWND,c.POINTER(w.RECT)];user.GetMonitorInfoW.argtypes=[w.HANDLE,c.POINTER(MonitorInfo)]
    hwnd=user.FindWindowW(None,title)
    if not hwnd or not user.IsWindowVisible(hwnd):return None,None
    rect=w.RECT();info=MonitorInfo();info.size=c.sizeof(MonitorInfo)
    if not user.GetWindowRect(hwnd,c.byref(rect)) or not user.GetMonitorInfoW(user.MonitorFromWindow(hwnd,2),c.byref(info)):return None,None
    m=info.monitor
    return (rect.left,rect.top,rect.right,rect.bottom),(m.left,m.top,m.right,m.bottom)

HELP = (
    'Click the dark area to take control  ·  RCtrl+Esc gives the mouse back\n'
    'The buttons above work without taking control: hold one to hold that controller button.\n'
    '\n'
    'Mouse            aim the right controller (hold Alt: left controller; hold G: move the controller)\n'
    'Left click       right trigger            V            left trigger\n'
    'Right click / F  right grip (F toggles)   Shift        left grip\n'
    'W A S D          left stick               Arrow keys   right stick (Q / E also turn)\n'
    'Space / R        A / B                    X / C        X / Y\n'
    'Tab              menu button              Left Ctrl    left stick click\n'
    'Mouse wheel      controller nearer or farther          Z   controllers back to the centre\n'
    'RCtrl+F          fullscreen or previous window\n'
    'RCtrl+M          show or hide Manager and this window over the game\n'
    '\n'
    'Reach buttons away from the centre by moving the controller (G), not only turning it.'
) + '\n\n' + GAMEPAD_HELP


def with_arrows(right, keys):
    """Arrow keys drive the right stick; many games teleport or turn with it."""
    sx = float('right' in keys) - float('left' in keys) + right.sx
    sy = float('up' in keys) - float('down' in keys) + right.sy
    return replace(right, sx=max(-1.0, min(1.0, sx)), sy=max(-1.0,min(1.0,sy)))


def sample(game):
    left, right = game.sample()
    return left, with_arrows(right, game.keys)


def place_pad(window):
    window.geometry('900x600')
    place_after_map(window)


# Shown once the virtual controllers are stopped. Nothing restarts unless the user presses the button.
RESTART_NOTICE = ('The virtual controllers are off. SteamVR gives the left and right roles back to the physical controllers '
                  'only after it restarts. The "Restart SteamVR" button closes the game; nothing restarts unless you press it.')


def restart_refusal(session_folder):
    """Why Restart SteamVR cannot run now, or None. The mirror ends with SteamVR, so it must be stopped first."""
    try:
        bound = binding(session_folder) is not None
    except (OSError, ValueError):
        bound = True
    return 'Press the "Stop showing" button in the PC VR Direct window first.' if bound else None


def window_has_focus(window):
    """True when focus is in this Tk window or one of its Tcl-internal popdowns (e.g. a Combobox dropdown)."""
    try:
        return window.focus_displayof() is not None
    except KeyError:
        return True


def pad_command(event, down, held, private=False):
    """'modifier' for Right Ctrl itself, 'fullscreen' or 'gamepad' for Right Ctrl + F / G, else None. Window commands are
    Right Ctrl + a letter; the private test channel keeps its own names (F11, F9)."""
    if event.keysym=='Control_R':held[0]=down;return 'modifier'
    if private and event.keysym in ('F11','F9'):return 'fullscreen' if event.keysym=='F11' else 'gamepad'
    return {'f':'fullscreen','g':'gamepad','escape':'release'}.get(latin_key(event).lower()) if held[0] else None


def run_pad(controllers, keep_going, *, title='Unofficial PFDMR Manager - SteamVR virtual controllers', session_folder=None, test_input=False,
            restart_steamvr=None, headset_displays=None, headset_menu=None):
    """Blocks until the window is closed or keep_going() turns false. Closing the window keeps the connection.

    restart_steamvr(game_pin) restarts this connection's SteamVR and returns the message to show; it is called
    only when the user presses Restart SteamVR after Stop virtual controllers.
    headset_displays() switches the physical displays and returns True when turning them on.
    headset_menu(seconds) presses the headset's left Menu for that long (pcvr_headset_simulator.press_connection_menu)."""
    import tkinter as tk
    from tkinter import ttk
    from confined_mouse import ConfinedMouse, EscapeChordHook
    from raw_mouse import RawMouse
    from test_window_desktop import TestWindowDesktop
    from test_input_channel import TestInputChannel, prepare_test_window, reveal_test_window
    from steamvr_restart import game_pin
    game = GameInput()
    activation=TestWindowDesktop(test_input)
    import window_theme
    window_theme.taskbar_identity()
    import language; language.install()
    window = tk.Tk()
    prepare_test_window(window, test_input)
    window.title(title)
    place_pad(window)
    import window_theme
    window_theme.apply(window, ttk.Style())  # the same look as the Control window's buttons
    page = ScrollPage(window, tk, ttk)
    status = tk.StringVar(value='Waiting for SteamVR to accept the controllers…')
    tk.Label(page.body, textvariable=status, bg=window_theme.NAVY, fg=window_theme.TEXT, font=('Segoe UI', 11, 'bold'), anchor='w').pack(fill='x', padx=12, pady=(10, 4))
    # One row per controller side, the same rows as the Control window. Each button holds its
    # controller button from mouse-down to mouse-up through the same path as its key.
    hands = {}
    for side in ('left', 'right'):
        hands[side] = ttk.Frame(page.body)
        hands[side].pack(fill='x', padx=10, pady=(0, 4))
        ttk.Label(hands[side], text=side.title(), width=6).pack(side='left', padx=(4, 0))
    pad_buttons = []
    for side, label, control in CONTROLLER_BUTTONS:
        pad_buttons.append((ttk.Button(hands[side], text=label, takefocus=False), control))
    pad_buttons.append((ttk.Button(hands['right'], text='Reset controllers (Z)', takefocus=False), 'z'))
    for widget, _ in pad_buttons:
        widget.pack(side='left', padx=4)
    input_options=ttk.Frame(page.body);input_options.pack(fill='x',padx=12,pady=(0,4))
    headset_options=ttk.Frame(page.body)
    if any(callback is not None for callback in (headset_displays, headset_menu)):
        headset_options.pack(fill='x',padx=12,pady=(0,4))
    gamepad_use=tk.BooleanVar(value=False)
    gamepad_status=tk.StringVar(value='Gamepad off')
    canvas = tk.Canvas(page.body, bg=window_theme.PANEL, highlightthickness=1, highlightbackground=window_theme.LINE, cursor='crosshair')
    canvas.pack(fill='both', expand=True, padx=14, pady=(0, 14))
    help_item=canvas.create_text(14, 12, anchor='nw', text=HELP, fill=window_theme.MUTED, font=('Consolas', 10))
    help_bounds = canvas.bbox(help_item)
    canvas.configure(width=help_bounds[2] + 14, height=help_bounds[3] + 12)
    help_visible=[True]
    def toggle_keys():
        help_visible[0]=not help_visible[0]
        canvas.itemconfigure(help_item,state='normal' if help_visible[0] else 'hidden')
    ttk.Button(input_options,text='Keys',command=toggle_keys).pack(side='right',padx=4)
    fullscreen_key=[False]
    def toggle_fullscreen():
        hide_controls(window)
        try:return request_fullscreen(session_folder)
        except (OSError,ValueError) as error:status.set(str(error));return False
    fullscreen_button=ttk.Button(input_options,text='Fullscreen (RCtrl+F)',command=toggle_fullscreen,state='disabled')
    fullscreen_button.pack(side='right',padx=4)
    channel = [None]
    # Stopping the virtual controllers keeps the connection; the notice under it offers the SteamVR restart.
    controllers_off={'off':False,'busy':False,'result':None,'game_pin':None}
    notice=tk.Frame(page.body,bg=window_theme.RAISED,highlightthickness=2,highlightbackground=window_theme.WARNING)
    notice_text=tk.StringVar(value=RESTART_NOTICE)
    tk.Label(notice,textvariable=notice_text,bg=window_theme.RAISED,fg=window_theme.TEXT,font=('Segoe UI',10,'bold'),
             justify='left',anchor='w',wraplength=640).pack(side='left',fill='x',expand=True,padx=10,pady=8)
    restart_button=ttk.Button(notice,text='Restart SteamVR',style=window_theme.PRIMARY)
    restart_button.pack(side='right',padx=10,pady=8)

    def stop_controllers():
        if controllers_off['off']:
            return
        controllers_off['off']=controllers_off['busy']=True
        release('Stopping the virtual controllers…')
        stop_button.configure(state='disabled')
        for widget,_ in pad_buttons:widget.configure(state='disabled')
        def work():
            try:controllers.close();controllers_off['result']=('stopped',None)
            except Exception as error:controllers_off['result']=('stopped',str(error))
        import threading
        threading.Thread(target=work,daemon=True).start()

    def restart():
        if controllers_off['busy'] or restart_steamvr is None:
            return
        refusal=restart_refusal(session_folder)
        if refusal:
            notice_text.set(RESTART_NOTICE+'\n'+refusal)
            return
        controllers_off['busy']=True
        restart_button.configure(state='disabled')
        notice_text.set('Restarting SteamVR… the game closes.')
        pin=controllers_off['game_pin']
        def work():
            try:controllers_off['result']=('restarted',restart_steamvr(pin))
            except Exception as error:controllers_off['result']=('restart_failed',str(error))
        import threading
        threading.Thread(target=work,daemon=True).start()

    restart_button.configure(command=restart)
    display_switch = {'busy': False, 'result': None}
    def toggle_headset_displays():
        if display_switch['busy'] or headset_displays is None:
            return
        display_switch['busy'] = True
        status.set('Switching the headset displays…')
        def work():
            try:
                on = headset_displays()
                display_switch['result'] = 'Headset displays are on.' if on else 'Headset displays are off.'
            except Exception as error:
                display_switch['result'] = 'Headset displays: ' + str(error)
        import threading
        threading.Thread(target=work, daemon=True).start()

    if headset_displays is not None:
        ttk.Button(headset_options,text='Headset displays on / off',command=toggle_headset_displays).pack(side='left',padx=4)
    # The headset's own left Menu held for 1.5 s: in Virtual Desktop it opens the client's menu over the game.
    menu_press={'busy':False,'result':None}
    def hold_headset_menu(seconds=1.5):
        if menu_press['busy'] or headset_menu is None:
            return
        menu_press['busy']=True
        status.set('Holding the headset Menu…' if seconds>1 else 'Pressing the headset Menu…')
        def work():
            try:headset_menu(seconds);menu_press['result']=('done',None)
            except Exception as error:menu_press['result']=('failed',str(error))
        import threading
        threading.Thread(target=work,daemon=True).start()
    if headset_menu is not None:
        ttk.Button(headset_options,text='Menu long press',command=hold_headset_menu).pack(side='left',padx=4)
        ttk.Button(headset_options,text='Menu press',command=lambda:hold_headset_menu(.2)).pack(side='left',padx=4)
    stop_button=ttk.Button(input_options,text='Stop virtual controllers',command=stop_controllers)
    if restart_steamvr is not None:stop_button.pack(side='right',padx=4)

    def publish():
        if controllers_off['off']:
            return
        controllers.update(*sample(game))

    gamepad=GamepadInput(game,publish,gamepad_status.set)
    def toggle_gamepad():
        try:gamepad.set_enabled(gamepad_use.get())
        except Exception as error:
            gamepad_use.set(False);gamepad_status.set(str(error))
    ttk.Checkbutton(input_options,text='Use gamepad (RCtrl+G)',variable=gamepad_use,command=toggle_gamepad).pack(side='left',padx=4)
    ttk.Label(input_options,textvariable=gamepad_status).pack(side='left',padx=8)

    def motion(dx, dy):
        game.mouse(dx, dy)
        publish()

    def button(number, down):
        wait = game.mouse_button(number, down)
        publish()
        # A tap shorter than the minimum press is still held in this sample: send the release when its time is up.
        if wait: window.after(int(wait * 1000) + 2, publish)

    def wheel(delta):
        target = 'left' if 'alt_l' in game.keys else 'right'
        hand = getattr(game, target)
        setattr(game, target, replace(hand, z=max(-1.7, min(.2, hand.z - delta * .05))))
        publish()

    def release(message='Mouse released · click the dark area to take control again'):
        gamepad_use.set(False);gamepad.set_enabled(False)
        raw.stop()
        game.release()
        publish()
        status.set(message)

    confinement = ConfinedMouse()
    escape_hook = EscapeChordHook()  # Right Ctrl+Esc must not also open Windows' Start menu
    raw = RawMouse(canvas, motion, button, wheel, error=lambda text: release('Mouse input skipped · ' + text))

    def capture(_event=None):
        if channel[0] and channel[0].dispatching:
            return
        if raw.active or controllers_off['off']:
            return
        try:
            canvas.focus_set()
            raw.start()
            status.set('Controlling both controllers · RCtrl+Esc gives the mouse back')
        except Exception as error:
            status.set(str(error))

    rctrl=[False]
    def key(event, down):
        command=pad_command(event,down,rctrl,bool(channel[0] and channel[0].dispatching))
        if command=='modifier':return 'break'
        if command=='fullscreen':
            if down and not fullscreen_key[0]:toggle_fullscreen()
            fullscreen_key[0]=down
            return 'break'
        if command=='gamepad':
            if down and 'f9' not in game.keys:
                gamepad_use.set(not gamepad_use.get());toggle_gamepad()
            game.key('f9',down)
            return 'break'
        if command == 'release':
            if down:
                release()
            return 'break'
        if event.keysym == 'Escape':return None
        if not raw.active and not (channel[0] and channel[0].dispatching):
            return None
        drive(latin_key(event), down)
        return 'break'

    def drive(control, down):
        """One key or mouse button down or up; the keys and the on-screen buttons both come here."""
        if controllers_off['off']:
            return
        if isinstance(control, str) and control.lower() == 'z' and down:
            game.left = replace(game.left, yaw=0, pitch=0)
            game.right = replace(game.right, yaw=0, pitch=0)
        hold(game, control, down)
        publish()

    for widget, control in pad_buttons:
        widget.bind('<ButtonPress-1>', lambda event, control=control: drive(control, True), add='+')
        widget.bind('<ButtonRelease-1>', lambda event, control=control: drive(control, False), add='+')
    canvas.bind('<Button-1>', capture)
    window.bind('<KeyPress>', lambda event: key(event, True))
    window.bind('<KeyRelease>', lambda event: key(event, False))
    window.bind('<FocusOut>', lambda event: release() if (raw.active or gamepad.enabled) and not window_has_focus(window) else None)
    state = {'open': True, 'ready': None, 'last_tick':time.monotonic()}

    def close():
        state['open'] = False
        if channel[0]:
            channel[0].close()
        release()
        window.destroy()

    window.protocol('WM_DELETE_WINDOW', close)
    channel[0] = TestInputChannel(window, canvas, session_folder, enabled=test_input,
                                 handlers={'raw_motion': motion, 'raw_button': button,
                                           'raw_wheel': wheel, 'key': key, 'stop': close,
                                           'headset_displays': toggle_headset_displays,
                                           'menu_hold': hold_headset_menu, 'menu_press': lambda: hold_headset_menu(.2)},
                                 describe=lambda:{'gamepad':gamepad.describe(),'fullscreen_available':state.get('fullscreen_available',False)})

    def tick():
        if not state['open']:
            return
        if not keep_going():
            close()
            return
        channel[0].poll()
        if not state['open']:
            return
        if menu_press['result'] is not None:
            outcome,error=menu_press['result']
            menu_press['result']=None;menu_press['busy']=False
            status.set('Headset Menu sent.' if outcome=='done' else 'Headset Menu: '+error)
        if display_switch['result'] is not None:
            status.set(display_switch['result'])
            display_switch.update(busy=False, result=None)
        raw.poll()
        if raw.active and not raw.foreground:
            release()
        hook_fired = escape_hook.take()
        chord = confinement.requested() or hook_fired
        escape_hook.sync(raw.active)
        if not controllers_off['off']:
            confined = confinement.foreign_clip(window.winfo_id())
            if confined and not state.get('foreign_clip'):
                status.set('Another window is holding the mouse. Press Right Ctrl + Esc to return here.')
            if chord and (confined or raw.active):
                release()
                confinement.release(window)
            if state.get('foreign_clip') and not confined and not raw.active:
                state['ready'] = None      # nothing holds the mouse any more: the line below is written again
            state['foreign_clip'] = confined
        # Keep the controller instructions window visible in its own place even while the game picture is fullscreen:
        # turning it transparent, borderless or always-on-top over the game monitor made it vanish and fight the Manager.
        finished,controllers_off['result']=controllers_off['result'],None
        if finished:
            kind,text=finished
            controllers_off['busy']=False
            if kind=='stopped':
                status.set('Virtual controllers off · the connection stays open')
                notice_text.set(RESTART_NOTICE+('\n'+text if text else ''))
                if restart_steamvr is not None:notice.pack(fill='x',padx=14,pady=(0,8),before=canvas)
            elif kind=='restarted':
                notice_text.set(text)
            else:
                notice_text.set(text);restart_button.configure(state='normal')
            # The restart notice changes the page's requested height after the first map.
            window.after_idle(page.layout)
        ready = controllers.ready()
        now=time.monotonic();elapsed=now-state['last_tick'];state['last_tick']=now
        if now-state.get('presentation_polled',0)>=1:
            state['presentation_polled']=now
            try:state['fullscreen_available']=binding(session_folder) is not None
            except (OSError,ValueError):state['fullscreen_available']=False
            fullscreen_button.configure(state='normal' if state['fullscreen_available'] else 'disabled')
            if state['fullscreen_available']:
                # Remembered while the mirror shows the game: Restart SteamVR closes only this pinned process.
                try:controllers_off['game_pin']=game_pin(session_folder) or controllers_off['game_pin']
                except (OSError,ValueError):pass
        if gamepad.enabled:
            gamepad.poll(elapsed,active=bool(ready and (test_input or window_has_focus(window))))
            if not gamepad.enabled:gamepad_use.set(False)
        if ready != state['ready'] and not raw.active and not controllers_off['off']:
            state['ready'] = ready
            status.set('Controllers ready · click the dark area to take control' if ready
                       else 'Waiting for SteamVR to accept the controllers…')
        window.after(16, tick)

    publish()
    window.after(16, tick)
    apply_controls(window, 'pcvr', enabled=lambda: not raw.active)
    window.update_idletasks()
    page.fit((900, 600), extra_width=notice.winfo_reqwidth() + 28 if restart_steamvr is not None else 0)
    reveal_test_window(window, test_input)
    try:window.mainloop()
    finally:
        try:raw.stop()
        except Exception:pass
        try:escape_hook.stop()
        except Exception:pass
        try:gamepad.close()
        finally:
            desktop_cleanup=activation.close()
            if test_input:channel[0]._write('desktop-cleanup.json',{'via':'via canal de teste',**desktop_cleanup})
