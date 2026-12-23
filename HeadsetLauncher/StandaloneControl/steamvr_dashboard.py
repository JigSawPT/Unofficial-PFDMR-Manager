"""Dismiss only SteamVR's automatic startup dashboard on the first game of a PC VR connection.

SteamVR 2.19.7: the system UI logs InitialOverlayToAutoShow, even if the game started
SteamVR and is already the scene. The normal transition_app_starting hide may never
come. The public API only offers ShowDashboard. vrmonitor's command is a toggle, so
never send it on a timer, for an unknown request, or twice. No Steam settings or CDP.
"""
import ctypes
import datetime as dt
import json
import os
import re
import threading
from contextlib import contextmanager

import steam_location
from steamvr_headset import _when, log_folder, read_text

SCENE = re.compile(r' - StartSceneApplicationTransitionFromProcess\( (\d+),')
UI = re.compile(r' - vrwebhelper \S+ startup with PID=(\d+)')
REQUEST = '| [DashboardRequest] Normalize '
INITIAL = '| [Dashboard] [ShowDashboardOverlay] InitialOverlayToAutoShow bOpenDashboard true'
TOGGLE = 'vrmonitor://debugcommands/system_dashboard_toggle'


def startup_menu(text, server, started):
    """True for an uninterrupted automatic opening, None while loading, False to leave it alone."""
    # Several sessions share this file. Match the UI process to this server.
    header = text.rfind(' - vrwebhelper ')
    if header < 0:
        return None
    line = text[text.rfind('\n', 0, header) + 1:text.find('\n', header)]
    match = UI.search(line)
    if not match or (_when(line) or dt.datetime.min) < started:
        return None
    if 'ProcessConnected BEGIN ' + match[1] + ' ' not in server:
        return None
    initial = shown = False
    for line in text[header:].splitlines():
        if line.startswith(REQUEST):
            request, _ = json.JSONDecoder().raw_decode(line[len(REQUEST):])
            action, reason = request.get('dashboard_visibility_action'), request.get('reason')
            if not initial and (action, reason) == (2, 'InitialOverlayToAutoShow'):
                initial = True
            elif (action, reason) != (0, 'CVRSteamPrivate::SwitchToDashboardOverlay'):
                # Including Steam's own game launch, System, ShowDashboard and any hide.
                return False
        elif line.startswith(INITIAL):
            shown = initial
        elif line.startswith('| [Dashboard] [HideDashboard]') and initial:
            return False
    return True if shown else None


@contextmanager
def openvr():
    """SteamVR's own 64-bit OpenVR C API. Background cannot start a server."""
    dll = ctypes.CDLL(str(steam_location.steamvr_folder() / 'bin/win64/openvr_api.dll'))
    error = ctypes.c_int()
    dll.VR_InitInternal2(ctypes.byref(error), 3, None)
    if error.value:
        raise RuntimeError('OpenVR init ' + str(error.value))
    try:
        def method(version, index, result):
            get = dll.VR_GetGenericInterface
            get.restype = ctypes.POINTER(ctypes.c_void_p)
            table = get(b'FnTable:' + version, ctypes.byref(error))
            if error.value or not table or not table[index]:
                raise RuntimeError('Unsupported OpenVR interface ' + version.decode())
            return ctypes.WINFUNCTYPE(result)(table[index])

        # Zero-based slots in the named (versioned) public function tables.
        scene = method(b'IVRApplications_007', 29, ctypes.c_uint32)  # GetCurrentSceneProcessId
        visible = method(b'IVROverlay_028', 68, ctypes.c_ubyte)      # IsDashboardVisible
        yield lambda: (scene(), bool(visible()))
    finally:
        dll.VR_ShutdownInternal()


def watch(folder, since, backend, stop, report, *, api=openvr, send=None, now=dt.datetime.now):
    path = folder / 'vrserver.txt'
    ui = folder / 'vrwebhelper_systemui.txt'
    previous = None
    while not stop.is_set():
        # With Virtual Desktop there may be no SteamVR until the user launches the game.
        try:
            info = path.stat()
            stamp = info.st_size, info.st_mtime_ns
        except FileNotFoundError:
            stamp = None
        if stamp is None or stamp == previous:
            stop.wait(.2)
            continue
        previous = stamp
        server = read_text(path)
        start = server.rfind(' - vrserver ')
        if start < 0:
            continue
        server = server[server.rfind('\n', 0, start) + 1:]
        started = _when(server.split('\n', 1)[0])
        if not started or started < since or ' startup with PID=' not in server.split('\n', 1)[0]:
            continue
        scenes = [line for line in server.splitlines() if SCENE.search(line)]
        if not scenes:
            continue
        scene = int(SCENE.search(scenes[0])[1])
        transition = _when(scenes[0])
        report.update(scene=scene, transition=scenes[0])
        if not transition or len(scenes) != 1:
            return 'ambiguous scene'
        hmd = 'Active HMD set to vrlink.' if backend == 'steamlink' else 'VirtualDesktop: Shimming new TrackedDeviceClass_HMD'
        if hmd not in server:
            previous = None
            if (now() - transition).total_seconds() > 5:
                return 'no headset'
            stop.wait(.1)
            continue
        while not stop.is_set() and 0 <= (now() - transition).total_seconds() < 5:
            server = read_text(path)
            menu = startup_menu(read_text(ui), server, started)
            if menu is False:
                return 'another dashboard request'
            if menu:
                with api() as state:
                    if state() != (scene, True):
                        return 'scene changed or menu hidden'
                    # Check again *after* attaching. Never retry even if delivery is uncertain.
                    if not startup_menu(read_text(ui), server, started) or state() != (scene, True):
                        return 'menu changed'
                    if stop.is_set() or (now() - transition).total_seconds() >= 5:
                        return 'cancelled or late'
                    report['requested'] = now().isoformat()
                    (send or os.startfile)(TOGGLE)
                    for _ in range(10):
                        if stop.wait(.1):
                            break
                        if state() == (scene, False):
                            report['hidden'] = now().isoformat()
                            return 'hidden'
                    return 'toggle unconfirmed'
            stop.wait(.05)
        return 'no confirmed startup menu'


@contextmanager
def first_game(connection, backend, since):
    """The CLI owns this lifetime, including while the controller window runs its own loop."""
    if connection.report.get('pc_vr_before') != [] or not connection._fix('pcvr_startup_dashboard'):
        yield
        return
    stop = threading.Event()
    report = connection.report['startup_dashboard'] = {}

    def run():
        try:
            folder = log_folder() or steam_location.steam_root() / 'logs'
            report['result'] = watch(folder, since, backend, stop, report) or 'stopped'
        except Exception as error:
            report['error'] = str(error)[:250]

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join(1)
