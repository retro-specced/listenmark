"""Turn whisper-cli's JSON into words, sentences and paragraphs."""

import json
import re
from dataclasses import dataclass

from ..core.models import Sentence, Word
from .loudness import Loudness

_SPECIAL = re.compile(r"^\[_.*\]$|^<\|.*\|>$")
_SENTENCE_END = re.compile(r"[.!?…。！？]+[\"'”’)\]]*$")
_ABBREVIATION = re.compile(
    r"^(?:mr|mrs|ms|dr|prof|st|vs|etc|jr|sr|no|inc|ltd|e\.g|i\.e|u\.s|u\.k|[a-z])\.$", re.I)
# Scripts written without spaces between words.
_UNSPACED = re.compile(r"[぀-ヿ㐀-鿿฀-๿]")

MIN_WORD = 0.04
LONG_PAUSE = 1.5
MAX_SENTENCE = 60
LOOP_REPEATS = 4


@dataclass
class _Raw:
    text: str
    dtw: float  # roughly where the word ends; negative if unknown
    start: float
    end: float


def _raw_words(data: dict) -> list[_Raw]:
    words: list[_Raw] = []
    for segment in data.get("transcription", []):
        fresh = True
        for token in segment.get("tokens", []):
            text = token["text"]
            if _SPECIAL.match(text) or not text:
                continue
            offsets = token.get("offsets", {})
            start = offsets.get("from", segment["offsets"]["from"]) / 1000
            end = offsets.get("to", segment["offsets"]["to"]) / 1000
            dtw = token.get("t_dtw", -1) / 100
            spoken = any(c.isalnum() for c in text)
            if not spoken and not text.startswith(" ") and words:
                # Trailing punctuation. Its DTW time is meaningless.
                words[-1].text += text.rstrip()
                continue
            if not text.strip():
                continue
            starts_word = (text.startswith(" ") or fresh or not words
                           or _UNSPACED.search(text) is not None)
            fresh = False
            if starts_word:
                words.append(_Raw(text.strip(), dtw if spoken else -1, start, end))
            else:
                word = words[-1]
                word.text += text.rstrip()
                word.end = max(word.end, end)
                if spoken:
                    word.dtw = dtw
    return [w for w in words if any(c.isalnum() for c in w.text)]


def time_words(raw: list[_Raw], loudness: Loudness, offset: float) -> list[Word]:
    """Give each word a start and an end on the episode's own clock.

    whisper's DTW time marks the end of a word, so a word runs from the end of
    the one before it to its own end. After a pause the start moves forward to
    where the sound picks up again.
    """
    words, previous = [], offset
    for item in raw:
        if item.dtw >= 0:
            end = max(offset + item.dtw, previous + MIN_WORD)
            start = loudness.speech_resumes(previous, end)
            start = min(start, end - MIN_WORD)
        else:
            start = max(offset + item.start, previous)
            end = max(offset + item.end, start + MIN_WORD)
        words.append(Word(item.text, start, end))
        previous = end
    return words


def fit_before(words: list[Word], limit: float):
    """Squeeze words that overrun the end of their piece, keeping the order.

    Otherwise they would overlap the first words of the next piece.
    """
    for word in reversed(words):
        if word.end <= limit:
            break
        word.end = limit
        word.start = min(word.start, limit - MIN_WORD / 2)
        limit = word.start


def group_sentences(words: list[Word]) -> list[Sentence]:
    sentences, current = [], []
    for i, word in enumerate(words):
        current.append(word)
        following = words[i + 1] if i + 1 < len(words) else None
        ends = _SENTENCE_END.search(word.text) and not _ABBREVIATION.match(word.text)
        pause = following is not None and following.start - word.end >= LONG_PAUSE
        if following is None or ends or pause or len(current) >= MAX_SENTENCE:
            sentences.append(Sentence(current))
            current = []
    return sentences


def collapse_loops(sentences: list[Sentence]) -> list[Sentence]:
    """Fold whisper's stuck-record loops into one sentence with a count.

    People really do say "Yeah. Yeah.", so only long runs are touched.
    """
    result, i = [], 0
    while i < len(sentences):
        j = i + 1
        while j < len(sentences) and sentences[j].text == sentences[i].text:
            j += 1
        if j - i >= LOOP_REPEATS:
            sentences[i].repeats = j - i
            result.append(sentences[i])
        else:
            result.extend(sentences[i:j])
        i = j
    return result


def number_paragraphs(sentences: list[Sentence]) -> list[Sentence]:
    paragraph, count, length = 0, 0, 0
    for i, sentence in enumerate(sentences):
        if i:
            gap = sentence.start - sentences[i - 1].end
            if (gap >= 1.2 and count >= 2) or gap >= 4 or length >= 90:
                paragraph, count, length = paragraph + 1, 0, 0
        sentence.paragraph = paragraph
        count += 1
        length += len(sentence.words)
    return sentences


def parse_piece(raw_json: bytes, loudness: Loudness, offset: float,
                limit: float = float("inf")) -> list[Sentence]:
    """`offset` and `limit` are where the piece starts and ends in the episode."""
    data = json.loads(raw_json.decode("utf-8", errors="replace"))
    words = time_words(_raw_words(data), loudness, offset)
    fit_before(words, limit)
    return number_paragraphs(collapse_loops(group_sentences(words)))
