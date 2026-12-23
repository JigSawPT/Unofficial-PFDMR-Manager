"""dumpsys window also prints the window state saved at the last app hang (section «WINDOW MANAGER LAST ANR»),
with its own mTopFocusedDisplayId and mCurrentFocus. Only the current state counts: the old
focus (display 0) made the Cursor mode keyboard refuse to type into the App Store on display 17."""
import re


def current_windows(text):
    if not text or 'WINDOW MANAGER LAST ANR' not in text:
        return text
    sections = re.split(r'(?m)^(?=WINDOW MANAGER )', text)
    return ''.join(part for part in sections if not part.startswith('WINDOW MANAGER LAST ANR'))
