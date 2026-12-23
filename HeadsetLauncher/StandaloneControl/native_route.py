"""One simulated right controller across Home and immersive apps.

Home is an ordinary input-ready route here: the service-connected controller
draws its own ray there. The Home cursor remains an explicit alternative, using
the existing Home widget (kept idle while the hand is active) and CursorChannel.
The owner, the connection and the payload publisher live for the whole session.
"""
from dataclasses import replace
import threading
import time
from app_catalog import process_requests, video_stopped
from game_input import Hand
from home_widget import HOME
from live_session import LiveSession, live_foreground, visible_package
from session import APPS, utc
from simulated_session import SimulatedSession

PERMISSIONS = 'com.android.permissioncontroller'
CONTROL_OFF = 'Control is off · Cursor mode or Motion controllers mode switches it on.'


class NativeRouteSession(SimulatedSession):
    native_route = True

    def __init__(self, app='observe', status=None, *, package=HOME, **kwargs):
        super().__init__(app, status, package=package, **kwargs)
        self.mode_changing = False
        self.bridge_route = False
        self.report['native_route'] = True
        if any(app[1] == package for app in APPS.values()):
            self.last_hands = (Hand(x=-.15), Hand())

    def _start_input(self, running):
        # Starting from the picture must choose the same route as starting
        # control directly. These apps need the existing debugger bridge and
        # the ordinary two-controller publisher, not simulated payloads alone.
        key = next((key for key, app in APPS.items() if app[1] == self.package), None)
        self.bridge_route = key is not None
        self.native_route = not self.bridge_route
        self.report['native_route'] = self.native_route
        if key is None:
            self.experimental_label = 'Virtual controllers' if self.both else SimulatedSession.experimental_label
            self.default_right_z = SimulatedSession.default_right_z
            self.bridge = False
            self.report.update(input_route='native', input_method='service-connected-counter-free-right-controller')
            return super()._start_input(running)
        info = self.inspect()
        if not info['debuggable']:
            raise RuntimeError('This installed app does not allow the existing input bridge.')
        if info['running'] != running:
            raise RuntimeError('The existing app process changed; it was left untouched.')
        self.app = key
        self.name, _, self.activity = APPS[key]
        self.bridge = True
        self.experimental_label = None
        self.default_right_z = Hand().z
        self.pid = running
        self._ensure_host()
        # _start_controller retains its native physical-controller guard; a moving physical controller is waited for.
        self._start_controller_waiting()
        # _game uses the ordinary bridge loader and removes its own debugger
        # forward in finally. It adopts this PID; it does not start the app.
        self._game(key, running)
        self.active_package = self.observed_package = self.package
        self._reset_observed_fps()
        self.input_ready = self.input_enabled = True
        self.video_ready = False
        self.input_changed_at = time.monotonic()
        self.video_display = 0
        self.set_view_offset(0.0, 0.0)
        self.last_hands = tuple(replace(hand, trigger=0, buttons=0, sx=0, sy=0) for hand in self.last_hands)
        self._neutralize(*self.last_hands, view=(0, 0))
        self.report.update(ready=utc(), live_session=True, input_method='publisher-and-debugger',
                           input_route='debugger', adopted_pid=running)
        self._save()
        self.follower = threading.Thread(target=self._follow, daemon=True)
        self.follower.start()
        self._start_message_watch()

    def request_input_route(self, package):
        # The window serializes this replacement with the other control
        # switches. It stops/restores input first, then selects the new route;
        # the reservation, owner and FollowingVideo object stay in place.
        self.input_ready = False
        self.changed('input_route', package)

    def _input_lifetime_ready(self):
        # The ordinary Session.start has its supervisor; this switchable
        # session owns the same check in its follower, for either publisher.
        peers = (self.owner, self.producer) if self.bridge_route else (self.owner, self.producer, self.connection)
        if any(peer is None or peer.poll() is not None for peer in peers):
            self.input_ready = False
            if self._control_lost_to_physical():
                return False
            self.changed('unavailable', 'The input helper ended; restoring the headset.')
            self.changed('ended', self.close())
            return False
        return True

    def start(self):
        super().start()
        if self.package == HOME:
            # Home is drawn on its own display; open the first stream there.
            self.video_display = 2
        return self

    def _release(self):
        with self.lock:
            self.last_hands = tuple(replace(h, trigger=0, buttons=0, sx=0, sy=0) for h in self.last_hands)
            self._send_payload(*self.last_hands, immediate=True)

    def _follow(self):
        if self.bridge_route:
            return LiveSession._follow(self)
        previous = None
        while not self.follow_stop.wait(.8):
            try:
                if not self._input_lifetime_ready():return
                if self.input_ready:
                    try: LiveSession._watch_physical_controllers(self)
                    except Exception: pass
                    try: LiveSession._watch_app_fps(self)
                    except Exception: pass
                if process_requests(self):
                    previous = None
                with self.mode_lock:
                    if self.mode_changing:
                        continue
                    generation = self.input_generation
                activities = self.shell('dumpsys', 'activity', 'activities', timeout=4)
                windows = self.shell('dumpsys', 'window', timeout=4)
                package = live_foreground(activities, windows)
                shown = visible_package(activities, windows, package)
                if package == 'com.yvr.main':
                    package = HOME
                pid = self.shell('pidof', package, check=False, timeout=4)
                identity = (package, pid, shown)
                with self.mode_lock:
                    # A Hand/Cursor change may have run during the read above;
                    # its result must not be replaced by this older observation.
                    if self.mode_changing or self.input_generation != generation:
                        continue
                    if any(app[1] == package for app in APPS.values()):
                        self._release()
                        self.request_input_route(package)
                        return
                    if package == HOME and self.retired_cursors and self.home_widget and self.home_widget.read_focus() == 'active':
                        self._close_retired()
                    paused = package == PERMISSIONS or not pid.isdecimal()
                    if identity == previous and self.input_ready == (not paused):
                        continue
                    self.changed('changing', package)
                    with self.lock:
                        self.input_ready = False
                        if not video_stopped(self):
                            self.video_ready = False
                        self.input_generation += 1
                        self._reset_observed_fps()
                        self.input_changed_at = time.monotonic()
                        self._release()
                        home_replaced = bool(self.cursor and package == HOME and self.cursor.widget.home_pid != pid)
                        if self.cursor and (package != HOME or home_replaced):
                            self._retire_cursor()
                        if not self.cursor:
                            self.mode = 'hand'
                        if self.home_widget and package != HOME:
                            self.home_widget.set_mode('idle', wait=False)
                        self.active_package = package
                        self.observed_package = shown if shown != 'com.yvr.main' else package
                        self.video_display = 2 if package == HOME else 0
                        self.paused_for_foreground = paused
                        self.input_ready = not paused
                        previous = identity
                        self.report['foreground_changes'].append({
                            'utc': utc(), 'package': package, 'pid': pid, 'display': self.video_display,
                            'generation': self.input_generation, 'ready': self.input_ready})
                        self._save()
                    if self.input_ready:
                        if home_replaced and self.preferred_home_mode == 'cursor':
                            LiveSession._home(self)
                            self.request_mode('cursor', remember=False)
                        self.changed('ready', package)
                    else:
                        self.changed('unavailable', 'Input paused while ' + __import__('window_theme').in_front_name(package) + ' is in front.')
            except Exception as exc:
                self.input_ready = False
                self.input_generation += 1
                try:
                    self._release()
                except Exception as release_error:
                    self.report.setdefault('release_errors', []).append(str(release_error))
                self.report.setdefault('route_errors', []).append(str(exc))
                self.changed('unavailable', 'Gesture discarded: ' + str(exc))

    def send_game(self, left, right, *, view=None):
        if self.mode != 'hand' or self.mode_changing:
            return
        if self.bridge_route:
            return LiveSession.send_game(self, left, right, view=view)
        return super().send_game(left, right, view=view)

    def show_home(self):
        if not self.input_enabled:
            # Home (RCtrl+H) would prepare the Home widget: that is control.
            raise RuntimeError(CONTROL_OFF)
        if self.bridge_route:
            return LiveSession.show_home(self)
        with self.mode_lock:
            if self.cursor and not self.closed:
                # Same request as the cursor's own Home edge. Pausing input
                # here would end the cursor channel while Home stays in front.
                self.home_widget.broadcast('grid')
                return
        super().show_home()

    def request_mode(self, mode, *, remember=True, manual=False):
        if mode not in ('hand', 'cursor'):
            raise ValueError('Unknown input mode.')
        if not self.input_enabled:
            raise RuntimeError(CONTROL_OFF)
        if self.bridge_route:
            return LiveSession.request_mode(self, mode, remember=remember, manual=manual)
        with self.mode_lock:
            if self.active_package != HOME or not self.input_ready:
                raise RuntimeError('Switching between Cursor and Motion controllers is available in Home.')
            if mode == self.mode:
                return
            self.mode_changing = True
            self.input_ready = False
            self.video_ready = False
            self.input_generation += 1
            self.changed('changing_mode', mode)
            try:
                self._release()
                if mode == 'cursor':
                    if self.home_widget is None:
                        LiveSession._home(self, initial_mode='idle')
                    else:
                        # The widget's own hand would replace the native ray.
                        self.home_widget.set_mode('idle')
                    self.mode = 'cursor'
                    self.input_ready = True  # CursorChannel refuses to start otherwise
                    self._close_retired()
                    from cursor_channel import CursorChannel
                    channel = CursorChannel(self)
                    try:
                        channel.start()
                    except Exception:
                        # Left not ready: the follower announces the hand again.
                        self.mode = 'hand'
                        self.input_ready = False
                        self.home_widget.set_mode('idle', wait=False)
                        raise
                    self.cursor = channel
                else:
                    if self.cursor:
                        self.cursor.close()
                        self.cursor = None
                    self._close_retired()
                    self.home_widget.set_mode('idle')
                    self.mode = 'hand'
                self.video_display = 2
                self.input_changed_at = time.monotonic()
                self.input_ready = True
                if remember:
                    self.preferred_home_mode = mode
                self.report.setdefault('mode_changes', []).append({'utc': utc(), 'mode': mode, 'native_hand': True})
                self._save()
                self.changed('mode', mode)
            finally:
                self.mode_changing = False

    def _before_producer_stop(self):
        if self.bridge_route:
            return LiveSession._before_producer_stop(self)
        # Home's own component must confirm its restoration while the simulated
        # connection still exists; disconnecting first left it reading device 0.
        errors = []
        def acknowledge():
            if self.home_widget:
                self.report['native_home_widget_restore_ack'] = self.home_widget.finish_ack()
        for cleanup in (lambda: LiveSession._before_producer_stop(self), acknowledge, self._stop_connection):
            try:
                cleanup()
            except Exception as exc:
                errors.append(str(exc))
        if errors:
            raise RuntimeError('; '.join(errors))

    def _after_input_restore(self):
        if self.bridge_route:
            try:
                return LiveSession._after_input_restore(self)
            finally:
                # A session that began on the native route pushed its probe, and _start_push_beside() pushed
                # the connection/payload binaries before changing route.
                self.shell('rm', '-f', self.probe_remote, self.connection_remote, self.connection_stop, self.native_remote)
        return super()._after_input_restore()
