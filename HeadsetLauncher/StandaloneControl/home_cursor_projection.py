"""Firmware 190 Home ray correction for the normalized left-eye video.

Measured from the native cursor, not from Windows cursor decoration. Four
Settings points determine the affine map; independent larger grids in Settings
and App Store validate it.
This belongs to the Home camera, including its Android windows, not to a game.
"""

def home_cursor_point(u, v):
    # Observed pixel position = [u-.5, v-.5] * matrix + optical center.
    # Invert it once for every original edge; do not alter frame times or poses.
    a, b = 1366.7072227414913, -3.982176813745127
    c, d = 2.575042167582068, 1262.0524328273218
    x, y = u * 1280 - 640.9621217004544, v * 1184 - 598.6639633759842
    determinant = a * d - b * c
    return .5 + (d * x - b * y) / determinant, .5 + (a * y - c * x) / determinant
