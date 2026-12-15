"""Widget tests. Run through run.sh, which provides a hidden display."""

import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "src"))
import gi

for name, version in (("Gtk", "4.0"), ("Adw", "1"), ("Gst", "1.0"), ("Soup", "3.0")):
    gi.require_version(name, version)
from gi.repository import Adw, Gdk, GLib, Gtk

from marginalia.core.models import Note, Quote, Sentence, Word
from marginalia.notes.richtext import RichText
from marginalia.transcript.view import TranscriptPane

Adw.init()


def settle(seconds=0.05):
    end, context = time.monotonic() + seconds, GLib.MainContext.default()
    while time.monotonic() < end:
        context.iteration(False)


def block(kind, *spans, **extra):
    return {"type": kind, "spans": [s if isinstance(s, dict) else {"text": s} for s in spans], **extra}


def editor(*blocks):
    view = RichText()
    view.set_document({"blocks": list(blocks)})
    return view


def caret(view, line, column):
    place = view._line(line)
    place.forward_chars(column)
    view.buffer.place_cursor(place)


def kinds(view):
    return [(b["type"], "".join(s["text"] for s in b["spans"])) for b in view.get_document()["blocks"]]


def test_document_round_trip():
    blocks = [block("h1", "Title"), block("p", "plain ", {"text": "bold", "bold": True}, " end"),
              block("ul", "one"), block("ul", {"text": "two", "italic": True, "mark": True}),
              block("ol", "first"), block("ol", "second"), block("todo", "open", done=False),
              block("todo", "closed", done=True), block("p"),
              block("p", {"text": "site", "link": "https://example.com"})]
    assert editor(*blocks).get_document() == {"blocks": blocks}


def test_enter_continues_and_ends_lists():
    view = editor(block("ol", "one"))
    caret(view, 0, 6)
    assert view.press_enter()
    view.buffer.insert_at_cursor("two")
    settle()
    assert kinds(view) == [("ol", "one"), ("ol", "two")]
    assert view.buffer.get_property("text") == "1. one\n2. two"
    view.press_enter()
    view.press_enter()
    view.buffer.insert_at_cursor("after")
    settle()
    assert kinds(view) == [("ol", "one"), ("ol", "two"), ("p", "after")], kinds(view)


def test_enter_splits_item():
    view = editor(block("todo", "onetwo", done=True))
    caret(view, 0, 5)
    view.press_enter()
    settle()
    assert view.get_document()["blocks"] == [block("todo", "one", done=True), block("todo", "two", done=False)]


def test_heading_then_enter_is_plain():
    view = editor(block("h1", "Title"))
    caret(view, 0, 5)
    view.press_enter()
    view.buffer.insert_at_cursor("text")
    settle()
    assert kinds(view) == [("h1", "Title"), ("p", "text")]


def test_heading_on_empty_line():
    view = editor()
    view.toggle_kind("h1")
    view.buffer.insert_at_cursor("Title")
    settle()
    assert kinds(view) == [("h1", "Title")]


def test_typed_shortcuts():
    for typed, kind in (("-", "ul"), ("1.", "ol"), ("[]", "todo"), ("#", "h1")):
        view = editor()
        view.buffer.insert_at_cursor(typed)
        assert view.press_space(), typed
        view.buffer.insert_at_cursor("item")
        settle()
        assert kinds(view) == [(kind, "item")], (typed, kinds(view))


def test_backspace_removes_marker():
    view = editor(block("ul", "one"))
    caret(view, 0, 2)
    assert view.press_backspace()
    settle()
    assert kinds(view) == [("p", "one")]


def test_joining_list_lines_drops_stray_marker():
    view = editor(block("ul", "one"), block("ul", "two"))
    start = view._line_end(0)
    end = start.copy()
    end.forward_char()
    view.buffer.delete(start, end)
    settle()
    assert kinds(view) == [("ul", "onetwo")], kinds(view)


def test_numbers_follow_deletion():
    view = editor(block("ol", "a"), block("ol", "b"), block("ol", "c"))
    view.buffer.delete(view._line(1), view._line(2))
    settle()
    assert view.buffer.get_property("text") == "1. a\n2. c"


def test_bold_while_typing_and_undo():
    view = editor(block("p", "a "))
    caret(view, 0, 2)
    view.toggle_style("bold")
    view.buffer.insert_at_cursor("b")
    view.buffer.insert_at_cursor("c")
    settle()
    expected = {"blocks": [block("p", "a ", {"text": "bc", "bold": True})]}
    assert view.get_document() == expected, view.get_document()
    view.undo()
    assert kinds(view) == [("p", "a ")]
    view.redo()
    assert view.get_document() == expected


def test_undo_restores_formatting():
    view = editor(block("p", "word"))
    view.buffer.select_range(*view.buffer.get_bounds())
    view.toggle_style("mark")
    settle()
    assert view.get_document()["blocks"][0]["spans"][0].get("mark")
    view.undo()
    assert view.get_document() == {"blocks": [block("p", "word")]}


def test_pasted_lines_are_plain():
    view = editor(block("ul", "one"))
    caret(view, 0, 5)
    view.buffer.insert_at_cursor("\nx\ny")
    settle()
    assert kinds(view) == [("ul", "one"), ("p", "x"), ("p", "y")], kinds(view)


def test_links():
    view = editor(block("p", "see here"))
    view.buffer.select_range(view.buffer.get_iter_at_offset(4), view.buffer.get_iter_at_offset(8))
    view.set_link("https://example.com")
    settle()
    assert view.get_document()["blocks"][0]["spans"][1] == {"text": "here", "link": "https://example.com"}
    view.set_link("")
    settle()
    assert view.get_document() == {"blocks": [block("p", "see here")]}


def transcript(hours=0.02, window=True):
    sentences, t, n = [], 0.0, 0
    while t < hours * 3600:
        words = [Word(f"word{n + i}" + ("." if i == 11 else ""), t + i * 0.3, t + i * 0.3 + 0.28)
                 for i in range(12)]
        sentences.append(Sentence(words, len(sentences) // 4))
        t, n = t + 3.8, n + 12
    pane = TranscriptPane()
    began = time.monotonic()
    pane.view.append(sentences)
    loading = time.monotonic() - began
    holder = None
    if window:
        holder = Adw.Window(content=pane, default_width=800, default_height=700)
        holder.present()
        settle(0.5)
    return pane, loading, holder


def has(pane, tag, word):
    return pane.view.get_buffer().get_iter_at_offset(pane.view._word_start[word]).has_tag(pane.view._tags[tag])


def test_highlight_moves_and_cleans_up():
    pane, _, holder = transcript()
    pane.set_active(True)
    pane.show_time(0.35)
    assert has(pane, "word", 1) and has(pane, "sung", 0) and has(pane, "sentence", 11)
    pane.show_time(4.0)
    assert has(pane, "word", 12) and not has(pane, "word", 1) and not has(pane, "sung", 0)
    pane.show_time(0.0)
    assert has(pane, "word", 0) and not has(pane, "sentence", 12)
    pane.set_active(False)
    assert not any(has(pane, t, 0) for t in ("word", "dim", "sung", "sentence"))
    holder.destroy()


def test_clicks_select_and_play():
    pane, _, holder = transcript()
    view, played = pane.view, []
    pane.connect("play-requested", lambda _, t: played.append(round(t, 2)))
    view.press_word("word", 3, 10_000_000)
    assert view.selection.ranges == [(0, 11)] and has(pane, "selected", 5)
    view.press_word("word", 30, 20_000_000, add=True)
    assert [q.text.split()[0] for q in view.quotes()] == ["word0", "word24"]
    view.press_word("word", 14, 30_000_000)
    view.press_word("word", 14, 30_100_000)
    assert played == [4.4] and view.selection.ranges == []
    view.press_word("time", 48, 40_000_000)
    assert played[-1] == round(view.index.words[48].start, 2)
    holder.destroy()


def test_pointing_finds_the_right_word():
    pane, _, holder = transcript()
    view = pane.view
    for word in (0, 7, 25):
        place = view.get_iter_location(view.get_buffer().get_iter_at_offset(view._word_start[word] + 1))
        x, y = view.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, place.x + 2, place.y + 5)
        assert view._locate(x, y) == ("word", word), (word, view._locate(x, y))
    start = view._headings[1][0]
    place = view.get_iter_location(view.get_buffer().get_iter_at_offset(start))
    x, y = view.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, place.x + 2, place.y + 5)
    assert view._locate(x, y) == ("time", view._headings[1][2])
    holder.destroy()


def test_notes_are_marked_and_open():
    pane, _, holder = transcript()
    view, opened = pane.view, []
    pane.connect("note-activated", lambda _, n: opened.append(n))
    view.set_notes([Note(7, 1, {}, [view.index.quote(2, 4)])])
    assert has(pane, "quoted", 3) and not has(pane, "quoted", 5)
    view.press_word("word", 3, 10_000_000)
    assert opened == [7] and view.selection.ranges == []
    holder.destroy()


def test_find():
    pane, _, holder = transcript()
    assert pane.view.find("WORD20") and pane.view.find("nothing") == []
    assert pane.view.find("word1 ") == [1]
    holder.destroy()


def test_follow_scrolls_to_reading_line():
    pane, _, holder = transcript(0.5)
    pane.set_active(True)
    for moment in (900, 903.9, 10, 1500):
        pane.show_time(moment, jump=True)
        settle(0.9)
        view = pane.view
        place = view.get_iter_location(view.get_buffer().get_iter_at_offset(view._word_start[view.current_word]))
        _, y = view.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, place.x, place.y)
        height = pane.scroller.get_vadjustment().get_page_size()
        assert 0 <= y <= height * 0.45, (moment, y, height)
    pane.pause_following()
    before = pane.scroller.get_vadjustment().get_value()
    pane.show_time(600)
    settle(0.6)
    assert pane.scroller.get_vadjustment().get_value() == before
    holder.destroy()


def test_three_hour_transcript_is_fast():
    pane, loading, holder = transcript(3)
    words = len(pane.view.index.words)
    began = time.monotonic()
    pane.set_active(True)
    activate = time.monotonic() - began
    slowest, total, steps = 0.0, 0.0, 0
    moment = 5000.0
    while steps < 400:
        began = time.monotonic()
        pane.show_time(moment)
        spent = time.monotonic() - began
        slowest, total, steps, moment = max(slowest, spent), total + spent, steps + 1, moment + 0.3
        if steps % 10 == 0:
            settle(0.01)
    print(f"    {words} words: load {loading:.2f}s, activate {activate * 1000:.0f}ms, "
          f"step {total / steps * 1000:.2f}ms average, {slowest * 1000:.1f}ms slowest")
    assert words > 30000 and loading < 1.5 and total / steps < 0.004
    holder.destroy()


if __name__ == "__main__":
    failed = 0
    for name, test in list(globals().items()):
        if name.startswith("test_") and (len(sys.argv) < 2 or sys.argv[1] in name):
            try:
                test()
                print("ok  ", name)
            except Exception:
                failed += 1
                print("FAIL", name)
                traceback.print_exc()
    sys.exit(bool(failed))
