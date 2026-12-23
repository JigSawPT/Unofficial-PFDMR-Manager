"""The two video components the offline package does not carry: PyAV and FFmpeg.

Both are downloaded once from their publishers the first time the Manager is prepared (portable-runtime.json marks them
download_on_first_use). When one is missing, a feature that needs it says so in plain words and does not crash; the
Manager offers the download when the next session starts.
"""
import importlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FFMPEG = ROOT / '.tools' / 'ffmpeg' / 'bin' / 'ffmpeg.exe'

OFFER = 'The Manager offers to download it, once, when you start a session (internet needed once).'
AV_MISSING = ('The video decoder (PyAV, 26 MB) is not on this PC yet, so there is no picture. Stop the session and start it '
              'again from the Manager. ' + OFFER)
FFMPEG_MISSING = ('FFmpeg (110 MB) is not on this PC yet, so only the original recording was saved. ' + OFFER)
FFMPEG_NOTE = ' The copy arranged like the window was not made: FFmpeg (110 MB) is not on this PC yet. ' + OFFER


class VideoComponentMissing(RuntimeError):
    """A downloaded-on-first-use component is not here. The message is for the person, so it is shown as it is."""


def require_av():
    """The av module, or VideoComponentMissing with a message for the person."""
    try:
        return importlib.import_module('av')
    except ModuleNotFoundError as exc:
        if exc.name != 'av':
            raise
        raise VideoComponentMissing(AV_MISSING) from exc


def require_ffmpeg(path=None):
    """The ffmpeg program, or VideoComponentMissing."""
    path = Path(path) if path is not None else FFMPEG
    if not path.is_file():
        raise VideoComponentMissing(FFMPEG_MISSING)
    return path
