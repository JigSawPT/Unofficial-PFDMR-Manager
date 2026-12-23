"""Session-local JPEG publication for the isolated WinForms client. No network/ADB."""
import hashlib
import json
from pathlib import Path


def publish(folder, frame, size):
    folder = Path(folder)
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError('Existing session-local frame folder required.')
    sequence, _capture_time, jpeg = frame
    # Readers open with FILE_SHARE_DELETE. A locked image drops this picture;
    # it never blocks the host video or retries an input gesture.
    target = folder / 'frame.jpg'
    temporary = folder / 'frame.next'
    try:
        temporary.write_bytes(jpeg)
        temporary.replace(target)
        metadata = {'sequence': sequence, 'size': list(size), 'sha256': hashlib.sha256(jpeg).hexdigest()}
        temporary = folder / 'frame-info.next'
        temporary.write_text(json.dumps(metadata), encoding='utf-8')
        temporary.replace(folder / 'frame-info.json')
        return True
    except PermissionError:
        return False
