"""The transcript: follows the audio, and lets you pick sentences or words."""

from bisect import bisect_right

from gi.repository import Adw, Gdk, GLib, GObject, Gtk

from ..core.color import rgba
from ..core import text
from ..core.models import Note, Quote, Sentence
from .karaoke import WordIndex
from .selection import Selection

DRAG_DISTANCE = 6
READING_LINE = 0.35  # how far down the window the current sentence sits


class TranscriptView(Gtk.TextView):
    __gtype_name__ = "ListenmarkTranscriptView"
    __gsignals__ = {
        "selection-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "play-from": (GObject.SignalFlags.RUN_FIRST, None, (float,)),
        "note-activated": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        "add-note": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self):
        super().__init__(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                         top_margin=24, bottom_margin=160, left_margin=24, right_margin=24,
                         pixels_inside_wrap=6, accepts_tab=False)
        self.add_css_class("transcript")
        self.update_property([Gtk.AccessibleProperty.LABEL], ["Transcript"])
        self.index = WordIndex()
        self.selection = Selection(self.index)
        self._word_start: list[int] = []
        self._word_end: list[int] = []
        self._headings: list[tuple[int, int, int]] = []  # start, end, first word
        self._paragraph = None
        self._notes: list[Note] = []
        self._quoted: list[tuple[int, int, int]] = []  # first word, last word, note id
        self._word = -1
        self._sentence: tuple[int, int] | None = None
        self._active = False

        # Later tags win, so this is also the painting order.
        buffer = self.get_buffer()
        self._tags = {name: buffer.create_tag(name) for name in (
            "time", "repeat", "dim", "sentence", "sung", "quoted", "found", "selected", "word")}
        self._tags["time"].set_property("scale", 0.72)
        self._tags["time"].set_property("pixels-above-lines", 18)
        self._tags["time"].set_property("pixels-below-lines", 2)
        style = Adw.StyleManager.get_default()
        self._style_handlers = [style.connect(f"notify::{name}", lambda *_: self._paint())
                                for name in ("dark", "accent-color", "high-contrast")]
        self.connect("realize", lambda _: self._paint())
        self._paint()

        drag = Gtk.GestureDrag(button=1, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        drag.connect("drag-begin", self._on_press)
        drag.connect("drag-update", self._on_drag)
        drag.connect("drag-end", self._on_release)
        self.add_controller(drag)
        self._pressed = None
        self._press_time = 0
        self._last_click = (0, -1)
        self._dragging = False

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        self.add_controller(motion)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

    def release(self):
        """Drop references held by the app-wide style manager."""
        style = Adw.StyleManager.get_default()
        for handler in self._style_handlers:
            style.disconnect(handler)
        self._style_handlers = []

    # Content

    def clear(self):
        self.get_buffer().set_text("")
        self.index = WordIndex()
        self.selection = Selection(self.index)
        self._word_start, self._word_end, self._headings = [], [], []
        self._paragraph, self._word, self._sentence, self._quoted = None, -1, None, []
        self._active = False

    def append(self, sentences: list[Sentence]):
        if not sentences:
            return
        buffer = self.get_buffer()
        position = base = buffer.get_char_count()
        parts, headings, repeats = [], [], []

        def put(piece):
            nonlocal position
            parts.append(piece)
            position += len(piece)

        word_number = len(self.index.words)
        for sentence in sentences:
            if sentence.paragraph != self._paragraph:
                self._paragraph = sentence.paragraph
                if position:
                    put("\n")
                start = position
                put(text.clock(sentence.start))
                headings.append((start, position, word_number))
                put("\n")
            else:
                put(" ")
            for i, word in enumerate(sentence.words):
                if i:
                    put(" ")
                self._word_start.append(position)
                put(word.text)
                self._word_end.append(position)
            if sentence.repeats > 1:
                start = position
                put(f" (×{sentence.repeats})")
                repeats.append((start, position))
            word_number += len(sentence.words)
        buffer.insert(buffer.get_end_iter(), "".join(parts))
        self._headings += headings
        for start, end, _word in headings:
            self._apply("time", start, end)
        for start, end in repeats:
            self._apply("repeat", start, end)
        if self._active:
            self._apply("dim", base, position)
        self.index.extend(sentences)
        self.set_notes(self._notes)

    def _apply(self, tag: str, start: int, end: int, on: bool = True):
        buffer = self.get_buffer()
        a, b = buffer.get_iter_at_offset(start), buffer.get_iter_at_offset(end)
        (buffer.apply_tag if on else buffer.remove_tag)(self._tags[tag], a, b)

    def _apply_words(self, tag: str, first: int, last: int, on: bool = True):
        self._apply(tag, self._word_start[first], self._word_end[last], on)

    def _wipe(self, tag: str):
        buffer = self.get_buffer()
        buffer.remove_tag(self._tags[tag], *buffer.get_bounds())

    def _paint(self):
        dark = Adw.StyleManager.get_default().get_dark()
        contrast = Adw.StyleManager.get_default().get_high_contrast()
        ink = 1.0 if dark else 0.0
        accent = Adw.StyleManager.get_default().get_accent_color_rgba()

        def grey(alpha):
            return rgba(ink, ink, ink, 1.0 if contrast else alpha)

        def tinted(alpha):
            return rgba(accent.red, accent.green, accent.blue, alpha)

        colors = {
            "time": {"foreground": grey(0.6)},
            "repeat": {"foreground": grey(0.6)},
            "dim": {"foreground": grey(0.62)},
            "sentence": {"foreground": grey(0.82)},
            "sung": {"foreground": grey(0.95)},
            "quoted": {"background": rgba(0.96, 0.76, 0.07, 0.28 if dark else 0.38)},
            "found": {"background": rgba(1.0, 0.47, 0.0, 0.45)},
            "selected": {"background": tinted(0.35 if dark else 0.25)},
            "word": {"background": tinted(1.0), "foreground": rgba(1, 1, 1, 1)},
        }
        for name, values in colors.items():
            for key, value in values.items():
                self._tags[name].set_property(f"{key}-rgba", value)

    # Following the audio

    def set_active(self, active: bool):
        """Whether this transcript belongs to the episode being played."""
        if active == self._active:
            return
        self._active = active
        if active:
            self.get_buffer().apply_tag(self._tags["dim"], *self.get_buffer().get_bounds())
        else:
            for tag in ("dim", "sentence", "sung", "word"):
                self._wipe(tag)
            self._word, self._sentence = -1, None

    @property
    def current_word(self) -> int:
        return self._word

    def show_time(self, seconds: float) -> bool:
        """Move the highlight. Returns True if a new sentence started."""
        word = self.index.at(seconds)
        if word == self._word or not self._active:
            return False
        old_word, old_sentence = self._word, self._sentence
        self._word = word
        self._sentence = self.index.sentence_range(word) if word >= 0 else None
        if old_word >= 0:
            self._apply_words("word", old_word, old_word, False)
        if old_sentence and old_sentence != self._sentence:
            self._apply_words("sentence", *old_sentence, False)
            self._apply_words("sung", *old_sentence, False)
        if word < 0:
            return False
        first, last = self._sentence
        if old_sentence != self._sentence:
            self._apply_words("sentence", first, last)
        elif word < old_word:
            self._apply_words("sung", first, last, False)
        self._apply_words("sung", first, word)
        # Between words the highlight rests, so long pauses are not lit up.
        self._apply_words("word", word, word)
        return old_sentence != self._sentence

    def scroll_target(self, word: int, page: float) -> float:
        place = self.get_iter_location(self.get_buffer().get_iter_at_offset(self._word_start[word]))
        return place.y + self.get_top_margin() - page * READING_LINE

    # Notes and search results

    def set_notes(self, notes: list[Note]):
        self._notes = notes
        self._wipe("quoted")
        self._quoted = []
        for note in notes:
            for quote in note.quotes:
                place = self.index.locate(quote)
                if place:
                    self._quoted.append((*place, note.id))
                    self._apply_words("quoted", *place)

    def note_at(self, word: int) -> int | None:
        # The shortest quote wins, so a note inside another stays reachable.
        hits = [(last - first, note) for first, last, note in self._quoted if first <= word <= last]
        return min(hits)[1] if hits else None

    def place_of(self, quote: Quote) -> tuple[int, int] | None:
        return self.index.locate(quote)

    def find(self, query: str) -> list[int]:
        """Mark every match. Returns the first word of each."""
        self._wipe("found")
        if not query.strip():
            return []
        buffer, found = self.get_buffer(), []
        place = buffer.get_start_iter()
        flags = Gtk.TextSearchFlags.CASE_INSENSITIVE
        while match := self._next_match(place, query, flags):
            start, end = match
            word = bisect_right(self._word_start, start.get_offset()) - 1
            if word >= 0 and start.get_offset() < self._word_end[word]:
                buffer.apply_tag(self._tags["found"], start, end)
                found.append(word)
            place = end
        return found

    @staticmethod
    def _next_match(place, query, flags):
        result = place.forward_search(query, flags, None)
        if isinstance(result, tuple) and len(result) == 3:
            return result[1:] if result[0] else None
        return result

    # Selecting

    def quotes(self) -> list[Quote]:
        return [self.index.quote(first, last) for first, last in self.selection.ranges]

    def clear_selection(self):
        self.selection.clear()
        self._show_selection()

    def _show_selection(self):
        self._wipe("selected")
        for first, last in self.selection.ranges:
            self._apply_words("selected", first, last)
        self.emit("selection-changed")

    def _locate(self, x: float, y: float, nearest: bool = False) -> tuple[str, int] | None:
        """What is at a point: ("word", n), ("time", first word), or None."""
        if not self._word_start:
            return None
        bx, by = self.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
        over, place = self.get_iter_at_location(bx, by)
        offset = place.get_offset()
        number = bisect_right(self._headings, (offset, float("inf"), 0)) - 1
        if number >= 0 and self._headings[number][0] <= offset <= self._headings[number][1]:
            if over:
                return "time", self._headings[number][2]
            return ("word", self._headings[number][2]) if nearest else None
        if not over and not nearest:
            return None
        return "word", max(0, bisect_right(self._word_start, offset) - 1)

    def _on_press(self, gesture, x, y):
        event = gesture.get_current_event()
        if event and event.get_device() and event.get_device().get_source() == Gdk.InputSource.TOUCHSCREEN:
            # A finger drag should scroll, not select.
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.grab_focus()
        self._pressed = self._locate(x, y)
        self._press_point = (x, y)
        self._dragging = False

    def _on_drag(self, gesture, dx, dy):
        if not self._dragging:
            if max(abs(dx), abs(dy)) < DRAG_DISTANCE:
                return
            start = self._locate(*self._press_point, nearest=True)
            if start is None:
                return
            self._dragging = True
            self._drag_word = start[1]
            modifiers = gesture.get_current_event_state()
            self.selection.begin_drag(add=bool(modifiers & Gdk.ModifierType.CONTROL_MASK))
        place = self._locate(self._press_point[0] + dx, self._press_point[1] + dy, nearest=True)
        if place:
            self.selection.drag(self._drag_word, place[1])
            self._show_selection()

    def _on_release(self, gesture, _dx, _dy):
        if self._dragging or self._pressed is None:
            self._dragging = False
            if self._pressed is None and self.selection.ranges and not gesture.get_current_event_state() & (
                    Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK) and not self._was_drag(_dx, _dy):
                self.clear_selection()
            return
        state = gesture.get_current_event_state()
        self.press_word(*self._pressed, GLib.get_monotonic_time(),
                        add=bool(state & Gdk.ModifierType.CONTROL_MASK),
                        extend=bool(state & Gdk.ModifierType.SHIFT_MASK))

    @staticmethod
    def _was_drag(dx, dy):
        return max(abs(dx), abs(dy)) >= DRAG_DISTANCE

    def press_word(self, kind: str, word: int, when: int, *, add=False, extend=False):
        if kind == "time":
            self.emit("play-from", self.index.words[word].start)
            return
        limit = self.get_settings().get_property("gtk-double-click-time") * 1000
        double = when - self._last_click[0] < limit and abs(word - self._last_click[1]) <= 1
        self._last_click = (0, -1) if double else (when, word)
        if double and not add and not extend:
            self.clear_selection()
            self.emit("play-from", self.index.words[word].start)
            return
        note = self.note_at(word)
        if note is not None and not add and not extend:
            self.clear_selection()
            self.emit("note-activated", note)
            return
        self.selection.click(word, add=add, extend=extend)
        self._show_selection()

    def _on_motion(self, _controller, x, y):
        place = self._locate(x, y)
        name = "text"
        if place and (place[0] == "time" or self.note_at(place[1]) is not None):
            name = "pointer"
        elif place is None:
            name = "default"
        self.set_cursor_from_name(name)

    def _on_key(self, _controller, key, _code, state):
        extend = bool(state & Gdk.ModifierType.SHIFT_MASK)
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        if key in (Gdk.KEY_Up, Gdk.KEY_Down):
            self.selection.move(1 if key == Gdk.KEY_Down else -1, extend=extend, fallback=self._word)
            self._show_selection()
            if self.selection.ranges:
                word = self.selection.ranges[-1][1] if key == Gdk.KEY_Down else self.selection.ranges[0][0]
                place = self.get_buffer().get_iter_at_offset(self._word_start[word])
                self.scroll_to_iter(place, 0.15, False, 0, 0)
            return True
        if key == Gdk.KEY_Escape and self.selection.ranges:
            self.clear_selection()
            return True
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and self.selection.ranges:
            self.emit("add-note")
            return True
        return False


class TranscriptPane(Adw.Bin):
    """The transcript plus the controls that float over it."""

    __gtype_name__ = "ListenmarkTranscriptPane"
    __gsignals__ = {
        "note-requested": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "play-requested": (GObject.SignalFlags.RUN_FIRST, None, (float,)),
        "note-activated": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
    }

    def __init__(self):
        super().__init__()
        self.view = TranscriptView()
        self.following = True
        self._animation = None
        self._matches: list[int] = []
        self._match = -1

        self.scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self.scroller.set_child(Adw.ClampScrollable(child=self.view, maximum_size=760,
                                                    tightening_threshold=600))
        self.find_entry = Gtk.SearchEntry(placeholder_text="Find in transcript", hexpand=True)
        self._find_count = Gtk.Label(css_classes=["dimmed", "numeric"])
        previous = Gtk.Button(icon_name="go-up-symbolic", tooltip_text="Previous match")
        following = Gtk.Button(icon_name="go-down-symbolic", tooltip_text="Next match")
        row = Gtk.Box(spacing=6)
        for child in (self.find_entry, self._find_count, previous, following):
            row.append(child)
        self.find_bar = Gtk.SearchBar(child=Adw.Clamp(child=row, maximum_size=500))
        self.find_bar.connect_entry(self.find_entry)
        self.find_entry.connect("search-changed", lambda _: self._find())
        self.find_entry.connect("activate", lambda _: self._step_match(1))
        self.find_entry.connect("next-match", lambda _: self._step_match(1))
        self.find_entry.connect("previous-match", lambda _: self._step_match(-1))
        previous.connect("clicked", lambda _: self._step_match(-1))
        following.connect("clicked", lambda _: self._step_match(1))

        self._count = Gtk.Label(css_classes=["numeric"], margin_start=6, margin_end=6)
        self.note_button = Gtk.Button(label="Add Note", css_classes=["suggested-action"],
                                      tooltip_text="Write a note about the selection (Enter)")
        play = Gtk.Button(icon_name="media-playback-start-symbolic", tooltip_text="Play From Here",
                          css_classes=["flat"])
        copy = Gtk.Button(icon_name="edit-copy-symbolic", tooltip_text="Copy", css_classes=["flat"])
        clear = Gtk.Button(icon_name="window-close-symbolic", tooltip_text="Clear Selection (Esc)",
                           css_classes=["flat"])
        bar = Gtk.Box(spacing=6, css_classes=["toolbar", "card", "floating-bar"])
        for child in (self._count, play, copy, self.note_button, clear):
            bar.append(child)
        self._bar = Gtk.Revealer(child=bar, halign=Gtk.Align.CENTER, valign=Gtk.Align.END,
                                 margin_bottom=18, can_target=False,
                                 transition_type=Gtk.RevealerTransitionType.SLIDE_UP)
        resume = Gtk.Button(css_classes=["pill", "suggested-action", "resume"],
                            child=Adw.ButtonContent(icon_name="go-jump-symbolic", label="Resume Following"))
        self._resume = Gtk.Revealer(child=resume, halign=Gtk.Align.CENTER, valign=Gtk.Align.END,
                                    margin_bottom=18, can_target=False,
                                    transition_type=Gtk.RevealerTransitionType.CROSSFADE)
        overlay = Gtk.Overlay(child=self.scroller)
        overlay.add_overlay(self._resume)
        overlay.add_overlay(self._bar)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self.find_bar)
        box.append(overlay)
        self.set_child(box)

        self.view.connect("selection-changed", lambda _: self._update_bars())
        self.view.connect("play-from", lambda _, t: self._play_from(t))
        self.view.connect("note-activated", lambda _, n: self.emit("note-activated", n))
        self.view.connect("add-note", lambda _: self.emit("note-requested", self.view.quotes()))
        self.note_button.connect("clicked", lambda _: self.emit("note-requested", self.view.quotes()))
        play.connect("clicked", lambda _: self._play_from(self.view.quotes()[0].start))
        copy.connect("clicked", lambda _: self._copy())
        clear.connect("clicked", lambda _: self.view.clear_selection())
        resume.connect("clicked", lambda _: self.follow())

        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL,
                                           propagation_phase=Gtk.PropagationPhase.CAPTURE)
        scroll.connect("scroll", lambda *_: self.pause_following() or False)
        self.scroller.add_controller(scroll)
        # Resizing the window or opening the notes moves every line.
        self._width = 0
        self._resettle = 0
        self.scroller.get_vadjustment().connect("notify::upper", lambda *_: self._on_layout())
        self.scroller.get_vadjustment().connect("notify::page-size", lambda *_: self._on_layout())
        grab = Gtk.GestureClick(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        grab.connect("pressed", lambda *_: self.pause_following())
        self.scroller.get_vscrollbar().add_controller(grab)

    # Following

    def set_active(self, active: bool):
        self.view.set_active(active)
        self._update_bars()

    def show_time(self, seconds: float, *, jump: bool = False):
        new_sentence = self.view.show_time(seconds)
        if self.following and (new_sentence or jump):
            self._scroll_to(self.view.current_word)

    def follow(self):
        self.following = True
        self._update_bars()
        self._scroll_to(self.view.current_word)

    def pause_following(self):
        if self.view._active and self.following:
            self.following = False
            if self._animation:
                self._animation.pause()
            self._update_bars()

    def _on_layout(self):
        size = (self.view.get_width(), self.scroller.get_height())
        if size == self._width:
            return
        self._width = size
        if self.view._active and self.following and not self._resettle:
            self._resettle = GLib.timeout_add(120, self._after_layout)

    def _after_layout(self):
        self._resettle = 0
        if self.following:
            self._scroll_to(self.view.current_word)
        return GLib.SOURCE_REMOVE

    def _play_from(self, seconds: float):
        self.following = True
        self._update_bars()
        self.emit("play-requested", seconds)

    def scroll_to_quote(self, quote: Quote):
        place = self.view.place_of(quote)
        if place:
            self.pause_following()
            self._scroll_to(place[0])

    def _scroll_to(self, word: int, settle: bool = True):
        adjustment = self.scroller.get_vadjustment()
        page = adjustment.get_page_size()
        if word < 0 or page <= 0:
            return

        def target():
            return max(0, min(self.view.scroll_target(word, page), adjustment.get_upper() - page))

        goal, here = target(), adjustment.get_value()
        if self._animation:
            self._animation.pause()
        if abs(goal - here) < 2:
            return
        if abs(goal - here) > page * 1.5:
            # Lines far away only have estimated heights until they are shown,
            # so jump there first and correct once they have been measured.
            adjustment.set_value(goal)
            if settle:
                GLib.timeout_add(60, lambda: self._scroll_to(word, False) or False)
            return
        self._animation = Adw.TimedAnimation.new(
            self, here, goal, 450, Adw.CallbackAnimationTarget.new(adjustment.set_value))
        self._animation.set_easing(Adw.Easing.EASE_IN_OUT_CUBIC)
        self._animation.play()

    # Floating controls

    def _update_bars(self):
        ranges = self.view.selection.ranges
        words = sum(last - first + 1 for first, last in ranges)
        if ranges:
            self._count.set_text(f"{words} word{'s' if words != 1 else ''}")
        for revealer, show in ((self._bar, bool(ranges)),
                               (self._resume, self.view._active and not self.following and not ranges)):
            revealer.set_reveal_child(show)
            revealer.set_can_target(show)

    def _copy(self):
        self.get_clipboard().set("\n\n".join(q.text for q in self.view.quotes()))

    # Finding

    def open_find(self):
        self.find_bar.set_search_mode(True)
        self.find_entry.grab_focus()

    def _find(self):
        query = self.find_entry.get_text()
        self._matches = self.view.find(query)
        self._match = -1
        if self._matches:
            self._step_match(1)
        else:
            self._find_count.set_text("No matches" if query.strip() else "")

    def _step_match(self, step: int):
        if self._matches:
            self._match = (self._match + step) % len(self._matches)
            self._find_count.set_text(f"{self._match + 1} of {len(self._matches)}")
            self.pause_following()
            self._scroll_to(self._matches[self._match])
