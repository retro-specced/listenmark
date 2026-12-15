from listenmark.core.models import Quote, Sentence, Word
from listenmark.transcript.karaoke import WordIndex
from listenmark.transcript.selection import Selection, merge, subtract


def index_of(*texts, shift=0.0, step=0.5):
    index, time, sentences = WordIndex(), shift, []
    for text in texts:
        words = []
        for word in text.split():
            words.append(Word(word, time, time + step))
            time += step
        sentences.append(Sentence(words))
    index.extend(sentences)
    return index


TEXT = ("One two three.", "Four five.", "Six seven eight nine.")


def test_lookup_by_time():
    index = index_of(*TEXT, shift=1.0)
    assert index.at(0.5) == -1
    assert index.at(1.0) == 0
    assert index.at(1.49) == 0
    assert index.at(1.5) == 1
    assert index.at(999) == 8


def test_extend_keeps_numbering():
    index = index_of("One two.")
    index.extend([Sentence([Word("Three", 5, 6)])])
    assert index.sentence_range(2) == (2, 2)
    assert index.at(5.5) == 2


def test_click_selects_sentence_and_toggles():
    s = Selection(index_of(*TEXT))
    s.click(1)
    assert s.ranges == [(0, 2)]
    s.click(0)
    assert s.ranges == []


def test_ctrl_click_adds_and_removes():
    s = Selection(index_of(*TEXT))
    s.click(0)
    s.click(6, add=True)
    assert s.ranges == [(0, 2), (5, 8)]
    s.click(0, add=True)
    assert s.ranges == [(5, 8)]


def test_shift_click_extends_both_ways():
    s = Selection(index_of(*TEXT))
    s.click(3)
    s.click(8, extend=True)
    assert s.ranges == [(3, 8)]
    s.click(0, extend=True)
    assert s.ranges == [(0, 4)]


def test_drag_selects_exact_words_and_shrinks():
    s = Selection(index_of(*TEXT))
    s.begin_drag()
    s.drag(4, 7)
    s.drag(4, 5)
    assert s.ranges == [(4, 5)]
    s.begin_drag(add=True)
    s.drag(1, 0)
    assert s.ranges == [(0, 1), (4, 5)]


def test_keyboard_movement_stops_at_the_ends():
    s = Selection(index_of(*TEXT))
    s.move(1, fallback=4)
    assert s.ranges == [(3, 4)]
    s.move(1)
    s.move(1)
    assert s.ranges == [(5, 8)]
    s.move(-1, extend=True)
    assert s.ranges == [(3, 8)]


def test_range_helpers():
    assert merge([(5, 6), (0, 2), (3, 4), (9, 9)]) == [(0, 6), (9, 9)]
    assert subtract([(0, 9)], (3, 5)) == [(0, 2), (6, 9)]


def test_quote_round_trip():
    index = index_of(*TEXT)
    assert index.locate(index.quote(4, 7)) == (4, 7)


def test_quote_survives_new_times():
    old = index_of(*TEXT)
    new = index_of("Extra words here.", *TEXT, shift=0.2)
    first, last = new.locate(old.quote(4, 7))
    assert [w.text for w in new.words[first:last + 1]] == ["five.", "Six", "seven", "eight"]


def test_quote_survives_new_wording():
    old = index_of("One two three.", "For fife.", "Six.")
    new = index_of("One two three.", "Four five.", "Six.")
    assert new.locate(old.quote(3, 4)) == (3, 4)


def test_quote_outside_transcript():
    assert index_of("One.").locate(Quote(500, 510, "gone")) is None
    assert WordIndex().locate(Quote(0, 1, "x")) is None
