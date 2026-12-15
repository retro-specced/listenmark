"""A coarse loudness curve of an episode, used to find pauses."""

from array import array

RATE = 100  # readings per second
# ffmpeg filter that produces the curve: rectify, then average down.
FFMPEG_FILTER = f"aeval=abs(val(0)):c=same,aresample={RATE}"

_WINDOW = RATE * 30


class Loudness:
    def __init__(self, samples: array):
        self._samples = samples
        self._thresholds = []
        for start in range(0, max(1, len(samples)), _WINDOW):
            # Judge speech against its surroundings: a wide window copes with
            # quiet speakers and with intro music in the same episode.
            near = sorted(samples[max(0, start - _WINDOW): start + 2 * _WINDOW])
            if not near:
                self._thresholds.append(0)
                continue
            floor = near[len(near) // 20]
            loud = near[len(near) * 8 // 10]
            self._thresholds.append(max(floor * 2, loud * 0.08, 20))

    @classmethod
    def from_bytes(cls, raw: bytes) -> "Loudness":
        samples = array("h")
        samples.frombytes(raw[: len(raw) // 2 * 2])
        return cls(samples)

    @property
    def duration(self) -> float:
        return len(self._samples) / RATE

    def is_voiced(self, index: int) -> bool:
        return self._samples[index] > self._thresholds[index // _WINDOW]

    def speech_resumes(self, start: float, end: float, pause: float = 0.2) -> float:
        """Where speech picks up after the last pause in [start, end).

        Returns start if there is no pause of at least that length.
        """
        result, quiet, needed = start, 0, int(pause * RATE)
        for i in range(int(start * RATE), min(int(end * RATE), len(self._samples))):
            if self.is_voiced(i):
                if quiet >= needed:
                    result = i / RATE
                quiet = 0
            else:
                quiet += 1
        return result

    def cuts(self, length: float = 600.0, search: float = 45.0, window: float = 0.5) -> list[float]:
        """Cut points about `length` apart, each in the quietest spot nearby."""
        points, position = [], 0.0
        size = int(window * RATE)
        while self.duration - position > length + search:
            low = int((position + length - search) * RATE)
            high = int((position + length + search) * RATE)
            total = sum(self._samples[low: low + size])
            best, where = total, low
            for i in range(low + 1, high - size):
                total += self._samples[i + size - 1] - self._samples[i - 1]
                if total < best:
                    best, where = total, i
            position = (where + size // 2) / RATE
            points.append(position)
        return points
