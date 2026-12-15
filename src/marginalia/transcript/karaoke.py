"""Word lookup by time, and matching saved quotes back to a transcript."""

import re
from bisect import bisect_right

from ..core.models import Quote, Sentence, Word


class WordIndex:
    """All words of a transcript in order, with fast lookups."""

    def __init__(self):
        self.words: list[Word] = []
        self.sentence_of: list[int] = []
        self.sentences: list[tuple[int, int]] = []  # first and last word of each
        self._starts: list[float] = []

    def extend(self, sentences: list[Sentence]):
        for sentence in sentences:
            first = len(self.words)
            self.words.extend(sentence.words)
            self._starts.extend(w.start for w in sentence.words)
            self.sentence_of.extend([len(self.sentences)] * len(sentence.words))
            self.sentences.append((first, len(self.words) - 1))

    def at(self, time: float) -> int:
        """The latest word that has started by `time`, or -1 before the first."""
        return bisect_right(self._starts, time) - 1

    def sentence_range(self, word: int) -> tuple[int, int]:
        return self.sentences[self.sentence_of[word]]

    def quote(self, first: int, last: int) -> Quote:
        return Quote(self.words[first].start, self.words[last].end,
                     " ".join(w.text for w in self.words[first:last + 1]))

    def locate(self, quote: Quote) -> tuple[int, int] | None:
        """Find a saved quote, even if the episode was transcribed again."""
        if not self.words:
            return None
        wanted = _normal(quote.text)
        first = self.at(quote.start + 0.02)
        count = len(wanted)
        # Same transcript: the words sit exactly where they were.
        if first >= 0 and count and self._matches(first, wanted):
            return first, first + count - 1
        # New transcript, same wording, slightly different times.
        for distance in range(1, 40):
            for start in (first + distance, first - distance):
                if count and self._matches(start, wanted):
                    if abs(self.words[start].start - quote.start) <= 10:
                        return start, start + count - 1
        # Different wording: fall back to whatever is spoken at that time.
        inside = [i for i in range(max(0, first - 1), len(self.words))
                  if self.words[i].start < quote.end]
        inside = [i for i in inside
                  if (self.words[i].start + self.words[i].end) / 2 > quote.start
                  and (self.words[i].start + self.words[i].end) / 2 < quote.end]
        return (inside[0], inside[-1]) if inside else None

    def _matches(self, start: int, wanted: list[str]) -> bool:
        if start < 0 or start + len(wanted) > len(self.words):
            return False
        return all(_plain(self.words[start + i].text) == w for i, w in enumerate(wanted))


def _plain(text: str) -> str:
    return re.sub(r"\W+", "", text).casefold()


def _normal(text: str) -> list[str]:
    return [_plain(w) for w in text.split()]
