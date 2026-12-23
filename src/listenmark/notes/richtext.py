"""A small rich text editor built on Gtk.TextView.

Each line is a block. Its kind is a tag covering the line; list items also
begin with a marker ("• ", "1. ", "☐ ") that carries the "marker" tag and is
never part of the saved text.
"""

import re

from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Pango

from ..core.color import rgba
from .document import BLOCKS, INLINE

LISTS = ("ul", "ol", "todo")
OPEN_BOX, DONE_BOX = "☐ ", "☑ "
_MARKER = re.compile(r"(• |\d+\. |☐ |☑ )")
_SHORTCUTS = {"-": "ul", "*": "ul", "1.": "ol", "[]": "todo", "[ ]": "todo", "#": "h1", "##": "h2"}
HISTORY = 200


class RichText(Gtk.TextView):
    __gtype_name__ = "ListenmarkRichText"
    __gsignals__ = {
        "edited": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "style-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self):
        super().__init__(wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=12, bottom_margin=12,
                         left_margin=12, right_margin=12, pixels_below_lines=4,
                         pixels_inside_wrap=2, accepts_tab=False)
        self.add_css_class("note-text")
        self.update_property([Gtk.AccessibleProperty.LABEL], ["Note text"])
        buffer = self.buffer = self.get_buffer()
        buffer.set_enable_undo(False)  # it forgets formatting; see undo() below
        make = buffer.create_tag
        make("h1", weight=Pango.Weight.BOLD, scale=1.4, pixels_above_lines=8)
        make("h2", weight=Pango.Weight.BOLD, scale=1.15, pixels_above_lines=6)
        for kind in LISTS:
            make(kind, left_margin=34, indent=-20)
        make("done", strikethrough=True, foreground_rgba=rgba(0.5, 0.5, 0.5, 1))
        make("marker", strikethrough=False)
        make("bold", weight=Pango.Weight.BOLD)
        make("italic", style=Pango.Style.ITALIC)
        make("underline", underline=Pango.Underline.SINGLE)
        make("strike", strikethrough=True)
        make("mark", background_rgba=rgba(0.96, 0.76, 0.07, 0.4))
        self._busy = 0
        self._typing: set[str] = set()
        self._pending_kind: tuple[int, str] | None = None
        self._history: list[tuple[dict, int]] = [({"blocks": []}, 0)]
        self._step = 0
        self._idle = 0

        buffer.connect_after("insert-text", self._after_insert)
        buffer.connect("changed", self._on_changed)
        buffer.connect("mark-set", self._on_mark_set)
        self.connect("paste-clipboard", self._on_paste)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)
        click = Gtk.GestureClick(button=1, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", self._on_click)
        self.add_controller(click)

    # Lines

    def _line(self, number: int) -> Gtk.TextIter:
        result = self.buffer.get_iter_at_line(number)
        return result[1] if isinstance(result, tuple) else result

    def _line_end(self, number: int) -> Gtk.TextIter:
        end = self._line(number)
        if not end.ends_line():
            end.forward_to_line_end()
        return end

    def _cursor_line(self) -> int:
        return self._cursor().get_line()

    def _cursor(self) -> Gtk.TextIter:
        return self.buffer.get_iter_at_mark(self.buffer.get_insert())

    def _kind(self, number: int) -> str:
        names = {t.get_property("name") for t in self._line(number).get_tags()}
        if self._pending_kind and self._pending_kind[0] == number and not names & set(BLOCKS):
            return self._pending_kind[1]
        return next((k for k in BLOCKS if k in names), "p")

    def _is_done(self, number: int) -> bool:
        start = self._line(number)
        end = start.copy()
        end.forward_chars(len(DONE_BOX))
        return self.buffer.get_text(start, end, True) == DONE_BOX

    def _marker_length(self, number: int) -> int:
        start = self._line(number)
        if not start.has_tag(self._tag("marker")):
            return 0
        end = start.copy()
        end.forward_to_tag_toggle(self._tag("marker"))
        return min(end.get_offset(), self._line_end(number).get_offset()) - start.get_offset()

    def _tag(self, name: str) -> Gtk.TextTag:
        return self.buffer.get_tag_table().lookup(name)

    def _set_kind(self, number: int, kind: str, done: bool = False):
        """Change one line's block type, including its marker."""
        self._busy += 1
        length = self._marker_length(number)
        if length:
            start = self._line(number)
            end = start.copy()
            end.forward_chars(length)
            self.buffer.delete(start, end)
        if kind in LISTS:
            marker = {"ul": "• ", "ol": "1. ", "todo": DONE_BOX if done else OPEN_BOX}[kind]
            # Typing at the start of a line leaves the cursor before the new
            # marker unless it is moved along.
            at_start = self._cursor().get_offset() == self._line(number).get_offset()
            self.buffer.insert(self._line(number), marker)
            start = self._line(number)
            end = start.copy()
            end.forward_chars(len(marker))
            self.buffer.remove_all_tags(start, end)
            self.buffer.apply_tag(self._tag("marker"), start, end)
            if at_start:
                self.buffer.place_cursor(end)
        start, end = self._line(number), self._line_end(number)
        end.forward_char()
        for name in BLOCKS[1:] + ("done",):
            self.buffer.remove_tag(self._tag(name), start, end)
        if kind != "p":
            self.buffer.apply_tag(self._tag(kind), start, end)
        if done and kind == "todo":
            self.buffer.apply_tag(self._tag("done"), start, end)
        empty = self._line(number).equal(self._line_end(number))
        self._pending_kind = (number, kind) if empty and kind != "p" else None
        self._busy -= 1

    def _replace_marker(self, number: int, marker: str):
        column = self._cursor().get_line_offset() if self._cursor_line() == number else None
        old = self._marker_length(number)
        start = self._line(number)
        stop = start.copy()
        stop.forward_chars(old)
        self.buffer.delete(start, stop)
        self.buffer.insert(self._line(number), marker)
        start = self._line(number)
        stop = start.copy()
        stop.forward_chars(len(marker))
        self.buffer.remove_all_tags(start, stop)
        for name in ("marker", "ol"):
            self.buffer.apply_tag(self._tag(name), start, stop)
        if column is not None:
            place = self._line(number)
            place.forward_chars(max(len(marker), column + len(marker) - old))
            self.buffer.place_cursor(place)

    def _tidy(self):
        """Repair markers after any edit, and renumber lists."""
        self._busy += 1
        marker = self._tag("marker")
        count = 0
        for number in range(self.buffer.get_line_count()):
            kind = self._kind(number)
            length = self._marker_length(number)
            # Joining two lines can leave a marker stranded mid-line.
            place = self._line(number)
            place.forward_chars(length)
            end = self._line_end(number)
            while place.compare(end) < 0:
                if place.has_tag(marker):
                    stop = place.copy()
                    stop.forward_to_tag_toggle(marker)
                    if stop.compare(end) > 0:
                        stop = end
                    self.buffer.delete(place, stop)
                    end = self._line_end(number)
                elif not place.forward_to_tag_toggle(marker):
                    break
            if kind in LISTS:
                start = self._line(number)
                stop = start.copy()
                stop.forward_chars(length)
                if not _MARKER.fullmatch(self.buffer.get_text(start, stop, True)):
                    self._set_kind(number, "p")
                    kind = "p"
            count = count + 1 if kind == "ol" else 0
            if kind == "ol":
                wanted = f"{count}. "
                start = self._line(number)
                stop = start.copy()
                stop.forward_chars(self._marker_length(number))
                if self.buffer.get_text(start, stop, True) != wanted:
                    self._replace_marker(number, wanted)
        self._busy -= 1

    # Document

    def _styles_at(self, place: Gtk.TextIter) -> set[str]:
        found = set()
        for tag in place.get_tags():
            name = tag.get_property("name") or ""
            if name in INLINE or name.startswith("link:"):
                found.add(name)
        return found

    def get_document(self) -> dict:
        blocks = []
        for number in range(self.buffer.get_line_count()):
            kind = self._kind(number)
            block = {"type": kind, "spans": []}
            if kind == "todo":
                block["done"] = self._is_done(number)
            place, end = self._line(number), self._line_end(number)
            place.forward_chars(self._marker_length(number))
            while place.compare(end) < 0:
                stop = place.copy()
                if not stop.forward_to_tag_toggle(None) or stop.compare(end) > 0:
                    stop = end.copy()
                span = {"text": self.buffer.get_text(place, stop, True)}
                for name in self._styles_at(place):
                    if name.startswith("link:"):
                        span["link"] = name[5:]
                    else:
                        span[name] = True
                previous = block["spans"][-1] if block["spans"] else None
                if previous and {**previous, "text": ""} == {**span, "text": ""}:
                    previous["text"] += span["text"]
                else:
                    block["spans"].append(span)
                place = stop
            blocks.append(block)
        while blocks and blocks[-1]["type"] == "p" and not blocks[-1]["spans"]:
            blocks.pop()
        return {"blocks": blocks}

    def set_document(self, doc: dict):
        self._render(doc)
        self._history = [(self.get_document(), self.buffer.get_char_count())]
        self._step = 0

    def _render(self, doc: dict):
        self._busy += 1
        self.buffer.set_text("")
        self._pending_kind = None
        for number, block in enumerate(doc.get("blocks", [])):
            if number:
                self.buffer.insert(self.buffer.get_end_iter(), "\n")
                start = self.buffer.get_end_iter()
                start.backward_char()
            for span in block.get("spans", []):
                offset = self.buffer.get_char_count()
                # One block is one line, whatever the stored text says.
                self.buffer.insert(self.buffer.get_end_iter(), span["text"].replace("\n", " "))
                start = self.buffer.get_iter_at_offset(offset)
                self.buffer.remove_all_tags(start, self.buffer.get_end_iter())
                names = [n for n in INLINE if span.get(n)]
                if span.get("link"):
                    names.append(self._link_name(span["link"]))
                for name in names:
                    self.buffer.apply_tag(self._tag(name), self.buffer.get_iter_at_offset(offset),
                                          self.buffer.get_end_iter())
        # Kinds go on last, once every line has its final newline.
        for number, block in enumerate(doc.get("blocks", [])):
            kind = block["type"] if block["type"] in BLOCKS else "p"
            if kind != "p":
                self._set_kind(number, kind, bool(block.get("done")))
        self._tidy()
        self._typing = set()
        self._busy -= 1
        if self._idle:
            GLib.source_remove(self._idle)
            self._idle = 0

    def _link_name(self, url: str) -> str:
        name = "link:" + url
        if not self._tag(name):
            self.buffer.create_tag(name, underline=Pango.Underline.SINGLE,
                                   foreground_rgba=rgba(0.21, 0.52, 0.89, 1))
        return name

    # Formatting commands

    def active_styles(self) -> set[str]:
        bounds = self.buffer.get_selection_bounds()
        if bounds:
            return self._styles_at(bounds[0])
        return set(self._typing)

    def active_kind(self) -> str:
        return self._kind(self._cursor_line())

    def toggle_style(self, name: str):
        bounds = self.buffer.get_selection_bounds()
        if not bounds:
            self._typing ^= {name}
            self.emit("style-changed")
            return
        start, end = bounds
        if start.has_tag(self._tag(name)):
            self.buffer.remove_tag(self._tag(name), start, end)
        else:
            self._apply_outside_markers(self._tag(name), start, end)
        self._typing = self._styles_at(start)
        self._on_changed()
        self.emit("style-changed")

    def _apply_outside_markers(self, tag, start, end):
        for number in range(start.get_line(), end.get_line() + 1):
            first = self._line(number)
            first.forward_chars(self._marker_length(number))
            last = self._line_end(number)
            a = first if first.compare(start) > 0 else start
            b = last if last.compare(end) < 0 else end
            if a.compare(b) < 0:
                self.buffer.apply_tag(tag, a, b)

    def toggle_kind(self, kind: str):
        bounds = self.buffer.get_selection_bounds()
        first, last = ((bounds[0].get_line(), bounds[1].get_line()) if bounds
                       else (self._cursor_line(),) * 2)
        new = "p" if self._kind(first) == kind else kind
        for number in range(first, last + 1):
            self._set_kind(number, new)
        self._tidy()
        self._on_changed()
        self.emit("style-changed")

    def current_link(self) -> str:
        return next((n[5:] for n in self.active_styles() if n.startswith("link:")), "")

    def set_link(self, url: str):
        """Link the selection. With nothing selected, insert the address itself."""
        bounds = self.buffer.get_selection_bounds()
        if not bounds:
            if url:
                offset = self._cursor().get_offset()
                self.buffer.insert_at_cursor(url)
                bounds = (self.buffer.get_iter_at_offset(offset), self._cursor())
            else:
                return
        start, end = bounds
        table = []
        self.buffer.get_tag_table().foreach(lambda t: table.append(t))
        for tag in table:
            if (tag.get_property("name") or "").startswith("link:"):
                self.buffer.remove_tag(tag, start, end)
        if url:
            self._apply_outside_markers(self._tag(self._link_name(url)), start, end)
        self._typing = {n for n in self._typing if not n.startswith("link:")}
        self._on_changed()

    # Undo

    def undo(self):
        self._record()
        self._travel(-1)

    def redo(self):
        self._travel(1)

    def _travel(self, step: int):
        if 0 <= self._step + step < len(self._history):
            self._step += step
            doc, cursor = self._history[self._step]
            self._render(doc)
            self.buffer.place_cursor(self.buffer.get_iter_at_offset(
                min(cursor, self.buffer.get_char_count())))
            self.emit("edited")
            self.emit("style-changed")

    def _record(self) -> bool:
        doc = self.get_document()
        if doc == self._history[self._step][0]:
            return False
        del self._history[self._step + 1:]
        self._history.append((doc, self._cursor().get_offset()))
        del self._history[:-HISTORY]
        self._step = len(self._history) - 1
        return True

    # Events

    def _on_changed(self, *_):
        if not self._busy and not self._idle:
            self._idle = GLib.idle_add(self._settle)

    def _settle(self):
        self._idle = 0
        self._tidy()
        if self._record():
            self.emit("edited")
        return GLib.SOURCE_REMOVE

    def _after_insert(self, _buffer, place, text, _length):
        if self._busy:
            return
        self._busy += 1
        end = place.copy()
        start = place.copy()
        start.backward_chars(len(text))
        first, last = start.get_line(), end.get_line()
        kind = self._kind(first)
        pending = self._pending_kind
        for name in self._styles_at(start) | self._styles_at(place):
            self.buffer.remove_tag(self._tag(name), start, end)
        self.buffer.remove_tag(self._tag("marker"), start, end)
        for name in self._typing:
            self.buffer.apply_tag(self._tag(name), start, end)
        if kind != "p" and (first == last or pending):
            stop = self._line_end(first)
            stop.forward_char()
            self.buffer.apply_tag(self._tag(kind), self._line(first), stop)
        # Later pasted lines start out plain.
        for number in range(first + 1, last + 1):
            if self._marker_length(number) == 0:
                a, b = self._line(number), self._line_end(number)
                b.forward_char()
                for name in BLOCKS[1:] + ("done",):
                    self.buffer.remove_tag(self._tag(name), a, b)
        self._pending_kind = None
        self._busy -= 1

    def _on_mark_set(self, _buffer, place, mark):
        if self._busy or mark != self.buffer.get_insert():
            return
        number = place.get_line()
        length = self._marker_length(number)
        if length and place.get_line_offset() < length and not self.buffer.get_has_selection():
            inside = self._line(number)
            inside.forward_chars(length)
            self._busy += 1
            self.buffer.place_cursor(inside)
            self._busy -= 1
            place = inside
        before = place.copy()
        if place.get_line_offset() > length:
            before.backward_char()
            styles = self._styles_at(before)
            # A link should not swallow what is typed right after it.
            self._typing = {n for n in styles if not n.startswith("link:")
                            or place.has_tag(self._tag(n))}
        else:
            self._typing = set()
        self.emit("style-changed")

    def _on_paste(self, _view):
        self.stop_emission_by_name("paste-clipboard")

        def ready(clipboard, result):
            try:
                text = clipboard.read_text_finish(result)
            except GLib.Error:
                return
            if text:
                self.buffer.delete_selection(True, True)
                self.buffer.insert_at_cursor(text.replace("\r\n", "\n"))
                self.scroll_mark_onscreen(self.buffer.get_insert())

        self.get_clipboard().read_text_async(None, ready)

    def _on_key(self, _controller, key, _code, state):
        control = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        if control:
            name = Gdk.keyval_name(Gdk.keyval_to_lower(key))
            styles = {"b": "bold", "i": "italic", "u": "underline"}
            if name == "z":
                self.redo() if shift else self.undo()
            elif name in styles and not shift:
                self.toggle_style(styles[name])
            elif name == "x" and shift:
                self.toggle_style("strike")
            elif name == "h" and shift:
                self.toggle_style("mark")
            else:
                return False
            return True
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            return self.press_enter()
        if key == Gdk.KEY_BackSpace:
            return self.press_backspace()
        if key == Gdk.KEY_space:
            return self.press_space()
        return False

    def press_enter(self) -> bool:
        if self.buffer.get_has_selection():
            self.buffer.delete_selection(True, True)
        number = self._cursor_line()
        kind = self._kind(number)
        if kind == "p":
            return False
        if kind in LISTS:
            start = self._line(number)
            start.forward_chars(self._marker_length(number))
            if start.equal(self._line_end(number)):
                self._set_kind(number, "p")  # Enter on an empty item ends the list
                self._on_changed()
                self.emit("style-changed")
                return True
        done = kind == "todo" and self._is_done(number)
        self._busy += 1
        self.buffer.insert_at_cursor("\n")
        self._busy -= 1
        self._set_kind(number, kind, done)
        self._set_kind(number + 1, kind if kind in LISTS else "p")
        self._on_changed()
        self.scroll_mark_onscreen(self.buffer.get_insert())
        self.emit("style-changed")
        return True

    def press_backspace(self) -> bool:
        if self.buffer.get_has_selection():
            return False
        number, column = self._cursor_line(), self._cursor().get_line_offset()
        if self._kind(number) != "p" and column <= self._marker_length(number):
            self._set_kind(number, "p")
            self._on_changed()
            self.emit("style-changed")
            return True
        return False

    def press_space(self) -> bool:
        """Typing "- ", "1. ", "[] " or "# " at the start of a line."""
        number = self._cursor_line()
        if self.buffer.get_has_selection() or self._kind(number) != "p":
            return False
        start, here = self._line(number), self._cursor()
        kind = _SHORTCUTS.get(self.buffer.get_text(start, here, True))
        if not kind:
            return False
        self._busy += 1
        self.buffer.delete(start, here)
        self._busy -= 1
        self._set_kind(number, kind)
        self._on_changed()
        self.emit("style-changed")
        return True

    def toggle_done(self, number: int):
        self._set_kind(number, "todo", not self._is_done(number))
        self._on_changed()

    def _on_click(self, gesture, _presses, x, y):
        bx, by = self.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
        over, place = self.get_iter_at_location(bx, by)
        number = place.get_line()
        if self._kind(number) == "todo" and over and place.get_line_offset() < len(OPEN_BOX):
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.toggle_done(number)
        elif gesture.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK:
            for name in self._styles_at(place):
                if name.startswith("link:") and name[5:].startswith(("http://", "https://", "mailto:")):
                    gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                    Gio.AppInfo.launch_default_for_uri_async(name[5:], None, None, None)
