"""Measured image points to controller angles; no device or UI side effects."""
import math
from dataclasses import dataclass


def direction_plane(yaw, pitch):
    y, p = math.radians(yaw), math.radians(pitch)
    return -math.tan(y), math.tan(p) / math.cos(y)


def solve(rows, values):
    # Small, normalized least-squares system; avoid another runtime dependency.
    size = len(rows[0])
    matrix = [[sum(row[i] * row[j] for row in rows) for j in range(size)] +
              [sum(row[i] * value for row, value in zip(rows, values))] for i in range(size)]
    for col in range(size):
        pivot = max(range(col, size), key=lambda i: abs(matrix[i][col]))
        matrix[col], matrix[pivot] = matrix[pivot], matrix[col]
        if abs(matrix[col][col]) < 1e-10:
            raise ValueError('Aim samples must cover different rows and columns of the image.')
        divisor = matrix[col][col]
        matrix[col] = [v / divisor for v in matrix[col]]
        for i in range(size):
            if i != col:
                factor = matrix[i][col]
                matrix[i] = [a - factor * b for a, b in zip(matrix[i], matrix[col])]
    return tuple(row[-1] for row in matrix)


@dataclass(frozen=True)
class AimMap:
    coefficients: tuple

    @classmethod
    def headset_right(cls):
        """Initial right-hand projection measured on the headset's normalized left-eye image."""
        return cls((.94883874,-.05912541,-.18611910,-.03673980,-.90385619,.05338630,-.06077998,.00253004))

    @classmethod
    def fit(cls, samples):
        """Samples are (image_u, image_v, yaw, pitch), measured in one scene."""
        if len(samples) < 4:
            raise ValueError('At least four measured aim samples are required.')
        rows, values = [], []
        for u, v, yaw, pitch in samples:
            if not all(math.isfinite(x) for x in (u, v, yaw, pitch)) or not (0 <= u <= 1 and 0 <= v <= 1):
                raise ValueError('Invalid aim sample.')
            x, y = 2 * u - 1, 2 * v - 1
            a, b = direction_plane(yaw, pitch)
            rows.extend(((x, y, 1, 0, 0, 0, -a*x, -a*y),
                         (0, 0, 0, x, y, 1, -b*x, -b*y)))
            values.extend((a, b))
        return cls(solve(rows, values))

    def pose(self, u, v):
        if not all(math.isfinite(x) for x in (u, v)) or not (0 <= u <= 1 and 0 <= v <= 1):
            raise ValueError('Point inside the headset image.')
        x, y = 2 * u - 1, 2 * v - 1
        h = self.coefficients
        denominator = h[6]*x + h[7]*y + 1
        if abs(denominator) < 1e-8:
            raise ValueError('This point is outside the measured aim projection.')
        a = (h[0]*x + h[1]*y + h[2]) / denominator
        b = (h[3]*x + h[4]*y + h[5]) / denominator
        yaw = math.atan(-a)
        pitch = math.atan(b * math.cos(yaw))
        return math.degrees(yaw), math.degrees(pitch)
