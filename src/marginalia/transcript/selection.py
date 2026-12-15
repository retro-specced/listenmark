"""Which words are selected. Knows nothing about widgets."""

from .karaoke import WordIndex

Range = tuple[int, int]


def merge(ranges: list[Range]) -> list[Range]:
    result: list[Range] = []
    for first, last in sorted(ranges):
        if result and first <= result[-1][1] + 1:
            result[-1] = (result[-1][0], max(result[-1][1], last))
        else:
            result.append((first, last))
    return result


def subtract(ranges: list[Range], hole: Range) -> list[Range]:
    result = []
    for first, last in ranges:
        if last < hole[0] or first > hole[1]:
            result.append((first, last))
            continue
        if first < hole[0]:
            result.append((first, hole[0] - 1))
        if last > hole[1]:
            result.append((hole[1] + 1, last))
    return result


class Selection:
    def __init__(self, index: WordIndex):
        self._index = index
        self.ranges: list[Range] = []
        self._anchor: Range | None = None
        self._before_drag: list[Range] = []

    def clear(self):
        self.ranges = []
        self._anchor = None

    def _covers(self, span: Range) -> bool:
        return any(a <= span[0] and span[1] <= b for a, b in self.ranges)

    def click(self, word: int, *, add: bool = False, extend: bool = False):
        """Select the sentence under `word`."""
        sentence = self._index.sentence_range(word)
        if extend and self._anchor:
            span = (min(self._anchor[0], sentence[0]), max(self._anchor[1], sentence[1]))
            self.ranges = merge(self.ranges + [span]) if add else [span]
            return
        if add:
            if self._covers(sentence):
                self.ranges = subtract(self.ranges, sentence)
            else:
                self.ranges = merge(self.ranges + [sentence])
        else:
            self.ranges = [] if self.ranges == [sentence] else [sentence]
        self._anchor = sentence if self.ranges else None

    def begin_drag(self, *, add: bool = False):
        self._before_drag = list(self.ranges) if add else []

    def drag(self, start: int, end: int):
        """Select exactly the words between two points."""
        span = (min(start, end), max(start, end))
        self.ranges = merge(self._before_drag + [span])
        self._anchor = span

    def move(self, step: int, *, extend: bool = False, fallback: int = 0):
        """Keyboard: go to the next or previous sentence."""
        if not self._index.sentences:
            return
        if self.ranges:
            edge = self.ranges[-1][1] if step > 0 else self.ranges[0][0]
            number = self._index.sentence_of[edge] + step
        else:
            number = self._index.sentence_of[max(0, fallback)]
        number = max(0, min(number, len(self._index.sentences) - 1))
        sentence = self._index.sentences[number]
        if extend and self.ranges:
            self.ranges = merge(self.ranges + [sentence])
        else:
            self.ranges = [sentence]
            self._anchor = sentence
