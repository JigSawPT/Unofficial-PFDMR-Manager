"""Dark look shared by the Python windows (Play and PC VR controllers).

Appearance only: widget types, texts and commands stay where each window defines them.
The colours follow the launcher: soft graphite surfaces and the warm accent for the main action.
The names NAVY and TEAL are kept for the code that uses them; they hold the background and the accent.
"""
from pathlib import Path

NAVY = '#15171b'      # window background
PANEL = '#1d2025'     # image and help areas
RAISED = '#272b32'    # buttons and fields
RAISED_HOVER = '#31363e'
RAISED_PRESSED = '#3a4049'
LINE = '#2c3037'
TEXT = '#e2e5ea'
MUTED = '#8b929d'
DISABLED = '#5e646e'
TEAL = '#f2b06a'
TEAL_HOVER = '#f6c470'
TEAL_PRESSED = '#e2955c'
WARNING = '#ec6862'
ON_ACCENT = '#20140e'
FONT = ('Segoe UI', 10)
FONT_BUTTON = ('Segoe UI', 10, 'bold')
PRIMARY = 'Primary.TButton'
HINT = 'Hint.TLabel'


TASKBAR_ID = 'UnofficialPFDMRManager.Manager'


def taskbar_identity():
    """Give this process the Manager's taskbar identity, so its windows share the Manager's taskbar button.

    Call before the first window exists. Without the Windows call, the windows simply keep their own button.
    """
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(TASKBAR_ID)
    except Exception:
        pass


def set_icon(window):
    """Use the launcher's icon instead of the default feather. A missing icon is not an error."""
    icon = Path(__file__).resolve().parent.parent / 'PFDMHeadset.ico'
    try:
        if icon.is_file():
            window.iconbitmap(default=str(icon))
    except Exception:
        pass


def dark_title(window):
    """Ask Windows for a dark title bar once the top-level frame exists. Older systems ignore the request."""
    applied = set()

    def request(_event=None):
        try:
            import ctypes
            from ctypes import wintypes
            wid = window.winfo_id()
            if not wid:
                return
            user32 = ctypes.WinDLL('user32', use_last_error=True)
            user32.GetParent.argtypes = [wintypes.HWND]
            user32.GetParent.restype = wintypes.HWND
            handle = user32.GetParent(wid)
            if not handle or handle in applied:
                return
            dwmapi = ctypes.WinDLL('dwmapi', use_last_error=True)
            dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
            dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
            value = ctypes.c_int(1)
            hr = dwmapi.DwmSetWindowAttribute(handle, 20, ctypes.byref(value), ctypes.sizeof(value))
            if hr != 0:
                hr = dwmapi.DwmSetWindowAttribute(handle, 19, ctypes.byref(value), ctypes.sizeof(value))
            if hr == 0:
                applied.add(handle)
                user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                                ctypes.c_int, ctypes.c_int, wintypes.UINT]
                user32.SetWindowPos.restype = wintypes.BOOL
                user32.SetWindowPos(handle, None, 0, 0, 0, 0, 0x27)
        except Exception:
            pass

    def on_map(event):
        if getattr(event, 'widget', None) is window:
            try:
                window.after_idle(request)
            except Exception:
                request()

    try:
        window.bind('<Map>', on_map, add='+')
    except Exception:
        pass
    try:
        window.after_idle(request)
    except Exception:  # decoration only: never a reason for a window not to open
        pass


def text_percent():
    """Windows accessibility text size, independent of the monitor DPI."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Accessibility') as key:
            value, kind = winreg.QueryValueEx(key, 'TextScaleFactor')
            if kind == winreg.REG_DWORD:
                return max(100, min(225, value))
    except (ImportError, OSError):
        pass
    return 100


def scale_text(window):
    # Set once per interpreter, before creating any widgets with point fonts.
    percent = text_percent()
    if percent > 100 and not getattr(window, '_pfdm_text_scaled', False):
        scale = float(window.tk.call('tk', 'scaling'))
        window.tk.call('tk', 'scaling', scale * percent / 100)
        window._pfdm_text_scaled = True


def apply(window, style):
    """Configure the ttk styles used by the Play window and its dialogs."""
    scale_text(window)
    window.configure(bg=NAVY)
    set_icon(window)
    dark_title(window)
    style.theme_use('clam')
    style.configure('.', background=NAVY, foreground=TEXT, font=FONT, bordercolor=LINE,
                    darkcolor=NAVY, lightcolor=NAVY, troughcolor=PANEL, focuscolor=TEAL)
    style.configure('TFrame', background=NAVY)
    style.configure('TLabel', background=NAVY, foreground=TEXT, font=FONT)
    style.configure(HINT, background=NAVY, foreground=MUTED, font=('Segoe UI', 9))
    style.configure('TButton', font=FONT_BUTTON, padding=(14, 7), background=RAISED, foreground=TEXT,
                    bordercolor=RAISED, darkcolor=RAISED, lightcolor=RAISED, relief='flat', focusthickness=1)
    style.map('TButton',
              background=[('disabled', NAVY), ('pressed', RAISED_PRESSED), ('active', RAISED_HOVER)],
              darkcolor=[('disabled', NAVY), ('pressed', RAISED_PRESSED), ('active', RAISED_HOVER)],
              lightcolor=[('disabled', NAVY), ('pressed', RAISED_PRESSED), ('active', RAISED_HOVER)],
              foreground=[('disabled', DISABLED)], bordercolor=[('focus', TEAL)])
    style.configure(PRIMARY, background=TEAL, darkcolor=TEAL, lightcolor=TEAL, bordercolor=TEAL, foreground=ON_ACCENT)
    style.map(PRIMARY,
              background=[('disabled', NAVY), ('pressed', TEAL_PRESSED), ('active', TEAL_HOVER)],
              darkcolor=[('disabled', NAVY), ('pressed', TEAL_PRESSED), ('active', TEAL_HOVER)],
              lightcolor=[('disabled', NAVY), ('pressed', TEAL_PRESSED), ('active', TEAL_HOVER)],
              bordercolor=[('disabled', LINE), ('focus', '#ffffff')], foreground=[('disabled', DISABLED)])
    # In this theme the box is indicatorbackground and the tick is indicatorforeground. A ticked box takes the accent
    # with a dark tick, as in the launcher (a black tick on the dark box could hardly be seen).
    style.configure('TCheckbutton', background=NAVY, foreground=TEXT, font=FONT, indicatorcolor=RAISED,
                    indicatorbackground=RAISED, indicatorforeground=ON_ACCENT, upperbordercolor=LINE, lowerbordercolor=LINE)
    style.map('TCheckbutton', background=[('active', NAVY)], foreground=[('disabled', DISABLED)],
              indicatorcolor=[('selected', TEAL), ('pressed', RAISED_PRESSED)],
              indicatorbackground=[('selected', TEAL), ('pressed', RAISED_PRESSED)])
    style.configure('TEntry', fieldbackground=RAISED, foreground=TEXT, insertcolor=TEXT, bordercolor=LINE,
                    darkcolor=RAISED, lightcolor=RAISED, padding=5)
    style.configure('TCombobox', fieldbackground=RAISED, background=RAISED, foreground=TEXT, arrowcolor=TEXT,
                    bordercolor=LINE, darkcolor=RAISED, lightcolor=RAISED, padding=5, selectbackground=RAISED,
                    selectforeground=TEXT)
    style.map('TCombobox', fieldbackground=[('readonly', RAISED), ('disabled', NAVY)],
              foreground=[('disabled', DISABLED)], selectbackground=[('readonly', RAISED)],
              selectforeground=[('readonly', TEXT)], background=[('active', RAISED_HOVER)])
    # The drop-down list of a combo box is a classic Tk list, styled through the option database.
    window.option_add('*TCombobox*Listbox.background', RAISED)
    window.option_add('*TCombobox*Listbox.foreground', TEXT)
    window.option_add('*TCombobox*Listbox.selectBackground', TEAL)
    window.option_add('*TCombobox*Listbox.selectForeground', ON_ACCENT)
    window.option_add('*TCombobox*Listbox.font', FONT)


APP_NAMES = {'com.yvr.spatialhome': 'Home', 'com.yvr.main': 'Home', 'com.yvr.appstore': 'App Store',
             'com.valvesoftware.steamlinkvr': 'Steam Link', 'VirtualDesktop.Android': 'Virtual Desktop', 'com.igalia.wolvic': 'Wolvic',
             'com.yvr.otaclient': 'System update'}


_catalog = {'mtime': None, 'names': {}}


def in_front_name(package):
    """What a status line calls the app in front: its name, not its package name; the headset's own permission request
    has no app name."""
    if str(package) == 'com.android.permissioncontroller':
        return "the headset's permission request"
    return app_name(package)


def app_name(package):
    """The name a person knows an app by, for status lines; the package name when it is not known.
    Apps listed by Refresh list in the main window take the name the headset shows for them."""
    package = str(package)
    if package in APP_NAMES:
        return APP_NAMES[package]
    path = Path(__file__).resolve().parents[1] / 'state/app-catalog.json'
    try:
        mtime = path.stat().st_mtime
        if mtime != _catalog['mtime']:
            import json
            apps = json.loads(path.read_text(encoding='utf-8-sig')).get('apps') or []
            _catalog.update(mtime=mtime, names={str(a.get('package')): str(a.get('label')) for a in apps if a.get('label')})
    except (OSError, ValueError, AttributeError):
        pass
    return _catalog['names'].get(package, package)
