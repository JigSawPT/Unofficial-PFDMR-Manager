"""Start one live input backend, preserving the ordinary Home/game route."""
from session import APPS, DEOVR_PACKAGES
from home_widget import HOME
from live_session import LiveSession
from deovr_session import DeovrSession
from simulated_session import SimulatedSession, PhysicalControllersPresent
from native_route import NativeRouteSession


def start_view(app, *, package, tracking, on_session, status, changed, seconds=0):
    """Picture only in the control window. Control switches on later in this
    same session (enable_input) through the one native route; there is no
    physical-controller fallback for a switch-on, which refuses cleanly instead."""
    current = NativeRouteSession('observe', package=HOME if app == 'home' else package,
                                 status=status, changed=changed, seconds=seconds)
    on_session(current)
    current.start_view(tracking)
    return current


def start_live(app, *, package, on_session, status, changed, seconds=0, simulated=False, native_route=False):
    def make(kind, app=app, package=package):
        current = kind(app, package=package, status=status, changed=changed, seconds=seconds)
        on_session(current)
        return current

    # With native_route, Home and immersive apps share one simulated-controller
    # session. Each physical-controller refusal falls back to the route that
    # was already used for that entry point.
    fallback = None
    if app == 'home' and native_route:
        current = make(NativeRouteSession, 'observe', HOME)
        fallback = LiveSession
    elif app == 'observe':
        kind = (NativeRouteSession if native_route else SimulatedSession) if simulated else DeovrSession if package in DEOVR_PACKAGES else LiveSession
        current = make(kind)
        fallback = DeovrSession if package in DEOVR_PACKAGES else None
    elif app in APPS:
        # The same switchable session selects the established debugger route
        # for supported games; starting from a picture or from control agrees.
        current = make(NativeRouteSession, 'observe', package)
    else:
        current = make(LiveSession)
    try:
        current.start()
    except PhysicalControllersPresent:
        errors = current.close()
        if errors:
            raise RuntimeError('The first backend did not restore cleanly: ' + '; '.join(errors))
        if fallback is None:
            raise
        # This route retains its existing physical-controller checks. It starts
        # only after the simulation preflight has closed and released its owner.
        current = make(fallback)
        current.start()
    return current
