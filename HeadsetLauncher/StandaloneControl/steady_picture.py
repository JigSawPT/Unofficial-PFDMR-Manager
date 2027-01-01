"""Keeps back the Raw mirror's pictures that came without the open app.

The headset's VR runtime gives the Raw mirror the layers it has at that instant. When the app (the Home included) did
not finish its picture in time, the layer is missing and only what is behind it is drawn: the room through the cameras,
or black. In the headset nothing shows, because it repeats the app's last picture; in the mirror the two alternate
several times a second. Seen with the Home at immersion 1 over the cameras, where it draws 55 pictures a second instead
of 80: 20 to 40 % of the mirror's pictures came without it. At immersion 0 (80 a second) none did.

keep(picture, now) says whether to show a picture. It only holds pictures back after the two views took turns, or while
a picture is suddenly all black, and never for longer than HOLD_SECONDS: a view that stays is a real change.
"""
import numpy as np

SIDE = 180              # small enough to be cheap, large enough to keep the grain of the cameras
DIFFERENT = 6.0         # mean change (0-255) that can be another view
SUDDEN = 25.0           # a change too large for a moving head ...
SUDDEN_HOLD_SECONDS = 0.15   # ... is shown when it lasts longer than this: what came without the app is gone before
SAME = 0.5              # a picture is a view's again when it is this much nearer to it than the views are to each other
TURNS = 2               # the first view came back this often ...
TURNS_SECONDS = 10.0    # ... in this time: the two views take turns
SHORT_SECONDS = 1.0     # a view that stayed longer than this was not a turn
HOLD_SECONDS = 1.5      # the wanted view did not come for this long: what comes now is what the headset shows
BLACK = 2.0             # mean of a picture with nothing on it
BLACK_HOLD_SECONDS = 0.2
FEW = 15                # fewer pictures than this a second are left: the movement shows it
FEW_SECONDS = 4.0


def small(frame):
    """The decoded picture as the small grey one that keep() compares."""
    return frame.reformat(SIDE, SIDE, 'gray').to_ndarray().astype(np.int16)


def distance(a, b):
    return float(np.abs(a - b).mean())


def grain(new, old, where):
    """How much single points changed between two pictures of one view, apart from movement shared with their
    neighbours. The cameras have noise in every picture; what an app draws has next to none."""
    change = new - old
    rough = np.abs(change[1:, 1:] - change[:-1, :-1])[where[1:, 1:]]
    return float(rough.mean()) if rough.size else 0.0


class SteadyPicture:
    def __init__(self):
        self.held = 0
        self.taking_turns = False
        self.few = False          # taking turns for FEW_SECONDS with fewer than FEW pictures a second left
        self._counted = (0.0, 0)
        self._start(None, 0.0)

    def _start(self, picture, now):
        """One view is known: this picture's."""
        self.last = [picture, None]
        self.at = [now, 0.0]
        self.noise = [[], []]
        self.current = 0
        self.since = now
        self.turns = []
        self.held_since = None   # when the first picture after the last shown one was held back
        self.showing = 0         # the view of the last picture that was shown
        self.taking_turns = False

    def _wanted(self):
        """The view with the app: the other one is black, or is the cameras alone (more grain)."""
        dark = [view.mean() < BLACK for view in self.last]
        if dark[0] != dark[1]:
            return 1 if dark[0] else 0
        if not self.noise[0] or not self.noise[1]:
            return None
        return 0 if np.median(self.noise[0]) <= np.median(self.noise[1]) else 1

    def keep(self, picture, now):
        shown = self._keep(picture, now)
        self._count(shown, now)
        if shown:
            self.held_since, self.showing = None, self.current
        else:
            self.held += 1
            if self.held_since is None:
                self.held_since = now
        return shown

    def _count(self, shown, now):
        since, pictures = self._counted
        if not self.taking_turns:
            self.few, self._counted = False, (now, 0)
        elif now - since >= FEW_SECONDS:
            self.few, self._counted = pictures / (now - since) < FEW, (now, 0)
        else:
            self._counted = (since, pictures + bool(shown))

    def _keep(self, picture, now):
        if self.last[0] is None:
            # The runtime's very first picture can be black; the window still has the one of the mirror before.
            if picture.mean() < BLACK and (self.held_since is None or now - self.held_since <= BLACK_HOLD_SECONDS):
                return False
            self._start(picture, now)
            return True
        moving = False
        near = distance(picture, self.last[self.current])
        other = 1 - self.current
        if self.last[other] is None:
            if near < DIFFERENT:
                self._add(self.current, picture, now)
                return True
            view = other
        else:
            apart = distance(self.last[0], self.last[1])
            far = distance(picture, self.last[other])
            view = other if far < near and far < SAME * max(apart, near) else self.current
            if view == self.current and near > DIFFERENT and near > SAME * apart:
                # Neither of the two: a third view takes the place of the one that was not showing.
                # If it follows a picture that was held back, everything is moving: nothing to hold back.
                moving = self.current != self.showing
                self.last[other], self.noise[other] = None, []
                view = other
        if view != self.current:
            returned = self.last[view] is not None and now - self.at[view] < SHORT_SECONDS
            self.turns = [turn for turn in self.turns if now - turn < TURNS_SECONDS]
            if returned:
                self.turns.append(now)
            self.current, self.since = view, now
        self._add(view, picture, now)
        self.taking_turns = len(self.turns) >= TURNS and self.last[1 - view] is not None
        # Counted from the first picture held back, never from the last one shown: a busy headset also sends nothing at
        # all for a moment, and the picture without the app comes right after that.
        waited = now - self.held_since if self.held_since is not None else 0.0
        if waited > HOLD_SECONDS:
            self._start(picture, now)
            return True
        if picture.mean() < BLACK and self.last[1 - view] is not None and self.last[1 - view].mean() >= BLACK:
            return now - self.since > BLACK_HOLD_SECONDS
        if not self.taking_turns:
            held = (view != self.showing and not moving and self.last[1 - view] is not None
                    and distance(picture, self.last[1 - view]) > SUDDEN)
            return not held or waited > SUDDEN_HOLD_SECONDS
        wanted = self._wanted()
        return wanted is None or view == wanted

    def _add(self, view, picture, now):
        before, other = self.last[view], self.last[1 - view]
        if before is not None and other is not None and now - self.at[view] < SHORT_SECONDS:
            where = np.abs(picture - other) > DIFFERENT
            self.noise[view] = (self.noise[view] + [grain(picture, before, where)])[-15:]
        self.last[view], self.at[view] = picture, now
