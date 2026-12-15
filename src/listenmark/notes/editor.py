"""Editing one note: quotes, formatted text and tags."""

from gi.repository import Adw, GLib, GObject, Gtk

from .. import RESOURCE
from ..core.models import Note, Quote
from ..ui.widgets import QuoteView, clear
from .richtext import RichText

SAVE_DELAY = 600
_STYLES = (("bold", "format-text-bold-symbolic", "Bold (Ctrl+B)"),
           ("italic", "format-text-italic-symbolic", "Italic (Ctrl+I)"),
           ("underline", "format-text-underline-symbolic", "Underline (Ctrl+U)"),
           ("strike", "format-text-strikethrough-symbolic", "Strikethrough (Ctrl+Shift+X)"),
           ("mark", None, "Highlight (Ctrl+Shift+H)"))
_KINDS = (("h1", "H1", "Heading"), ("h2", "H2", "Subheading"), ("ul", "•", "Bulleted List"),
          ("ol", "1.", "Numbered List"), ("todo", "☑", "Checklist"))


@Gtk.Template(resource_path=f"{RESOURCE}/ui/note_editor.ui")
class NoteEditor(Adw.Bin):
    __gtype_name__ = "ListenmarkNoteEditor"
    __gsignals__ = {
        "play-requested": (GObject.SignalFlags.RUN_FIRST, None, (float,)),
    }
    quotes_box = Gtk.Template.Child()
    text_frame = Gtk.Template.Child()
    format_bar = Gtk.Template.Child()
    tags_box = Gtk.Template.Child()
    tag_entry = Gtk.Template.Child()
    saved_label = Gtk.Template.Child()

    def __init__(self, library):
        super().__init__()
        self._library = library
        self._db = library.db
        self.note: Note | None = None
        self._timer = 0
        self._chips: list[Gtk.Widget] = []
        self._syncing = False

        self.text = RichText()
        self.text.set_vexpand(True)
        self.text.set_size_request(-1, 180)
        self.text_frame.append(self.text)
        self._buttons = {}
        for name, icon, tip in _STYLES:
            self._add_button(name, tip, icon=icon, label=None if icon else "A",
                             toggled=self.text.toggle_style)
            if not icon:
                self._buttons[name].get_child().set_markup('<span background="#f5c211" foreground="black"> A </span>')
        for name, label, tip in _KINDS:
            self._add_button(name, tip, label=label, toggled=self.text.toggle_kind)
        self._link = Gtk.Button(icon_name="insert-link-symbolic", tooltip_text="Link",
                                css_classes=["flat"], focus_on_click=False)
        self._link.connect("clicked", lambda _: self._ask_link())
        self.format_bar.append(self._link)

        self.text.connect("edited", lambda _: self._changed())
        self.text.connect("style-changed", lambda _: self._sync_buttons())
        self.tag_entry.connect("activate", lambda _: self._add_tag(self.tag_entry.get_text()))
        self.tag_entry.connect("changed", lambda _: self._suggest())
        self._suggestions = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self._suggestions.connect("row-activated", lambda _, row: self._add_tag(row.tag))
        self._popover = Gtk.Popover(child=self._suggestions, autohide=False, has_arrow=False,
                                    position=Gtk.PositionType.BOTTOM, can_focus=False)
        self._popover.set_parent(self.tag_entry)
        self.tag_entry.connect("destroy", lambda _: self._popover.unparent())
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda _: self._popover.popdown())
        self.tag_entry.add_controller(focus)

    def _add_button(self, name, tip, *, toggled, icon=None, label=None):
        button = Gtk.ToggleButton(tooltip_text=tip, css_classes=["flat"], focus_on_click=False)
        if icon:
            button.set_icon_name(icon)
        else:
            button.set_child(Gtk.Label(label=label))
        button.connect("toggled", lambda _: None if self._syncing else self._press(toggled, name))
        self._buttons[name] = button
        self.format_bar.append(button)

    def _press(self, command, name):
        command(name)
        self.text.grab_focus()
        self._sync_buttons()

    def _sync_buttons(self):
        self._syncing = True
        styles, kind = self.text.active_styles(), self.text.active_kind()
        for name, button in self._buttons.items():
            button.set_active(name in styles or name == kind)
        self._syncing = False

    # Loading and saving

    def open(self, note: Note):
        self.flush()
        self.note = note
        self.text.set_document(note.body)
        self._show_quotes()
        self._show_tags()
        self._sync_buttons()
        self.saved_label.set_text("")

    def close(self):
        self.flush()
        self.note = None

    def forget(self):
        """Close without saving, because the note was deleted."""
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self.note = None

    def _changed(self):
        if self.note:
            if self._timer:
                GLib.source_remove(self._timer)
            self._timer = GLib.timeout_add(SAVE_DELAY, self._on_timer)
            self.saved_label.set_text("Saving…")

    def _on_timer(self):
        self._timer = 0
        self._save()
        return GLib.SOURCE_REMOVE

    def flush(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
            self._save()

    def _save(self):
        if not self.note:
            return
        self.note.body = self.text.get_document()
        self._db.update_note(self.note.id, body=self.note.body, quotes=self.note.quotes,
                             tags=self.note.tags)
        self.saved_label.set_text("Saved")
        self._library.notes_changed(self.note.episode_id)

    # Quotes

    def add_quotes(self, quotes: list[Quote]):
        known = {(q.start, q.end) for q in self.note.quotes}
        self.note.quotes += [q for q in quotes if (q.start, q.end) not in known]
        self.note.quotes.sort(key=lambda q: q.start)
        self._show_quotes()
        self._save()

    def _remove_quote(self, quote: Quote):
        self.note.quotes.remove(quote)
        self._show_quotes()
        self._save()

    def _show_quotes(self):
        clear(self.quotes_box)
        for quote in self.note.quotes:
            self.quotes_box.append(QuoteView(
                quote, lambda q: self.emit("play-requested", q.start), self._remove_quote))
        self.quotes_box.set_visible(bool(self.note.quotes))

    # Tags

    def _show_tags(self):
        for chip in self._chips:
            self.tags_box.remove(chip)
        self._chips = []
        for tag in reversed(self.note.tags):
            chip = Gtk.Box(css_classes=["tag"])
            chip.append(Gtk.Label(label=tag))
            remove = Gtk.Button(icon_name="window-close-symbolic", css_classes=["flat", "circular"],
                                tooltip_text=f"Remove Tag “{tag}”", valign=Gtk.Align.CENTER)
            remove.connect("clicked", lambda _, t=tag: self._remove_tag(t))
            chip.append(remove)
            self.tags_box.prepend(chip)
            self._chips.append(chip)

    def _add_tag(self, name: str):
        name = " ".join(name.replace(",", " ").lstrip("# ").split())
        self.tag_entry.set_text("")
        self._popover.popdown()
        if name and name.casefold() not in (t.casefold() for t in self.note.tags):
            # Reuse an existing tag's spelling.
            known = {t.casefold(): t for t, _count in self._db.tags()}
            self.note.tags.append(known.get(name.casefold(), name))
            self._show_tags()
            self._save()

    def _remove_tag(self, name: str):
        self.note.tags.remove(name)
        self._show_tags()
        self._save()

    def _suggest(self):
        typed = self.tag_entry.get_text()
        if typed.endswith(","):
            GLib.idle_add(lambda: self._add_tag(typed) or False)
            return
        typed = typed.strip().lstrip("#").casefold()
        mine = {t.casefold() for t in self.note.tags} if self.note else set()
        matches = [t for t, _count in self._db.tags()
                   if typed and typed in t.casefold() and t.casefold() not in mine][:6]
        clear(self._suggestions)
        for tag in matches:
            row = Gtk.ListBoxRow(child=Gtk.Label(label=tag, xalign=0))
            row.tag = tag
            self._suggestions.append(row)
        if matches and self.tag_entry.get_mapped():
            self._popover.popup()
        else:
            self._popover.popdown()

    # Links

    def _ask_link(self):
        entry = Adw.EntryRow(title="Address", text=self.text.current_link(), activates_default=True,
                             input_purpose=Gtk.InputPurpose.URL)
        group = Adw.PreferencesGroup()
        group.add(entry)
        dialog = Adw.AlertDialog(heading="Link", extra_child=group, default_response="apply",
                                 close_response="cancel")
        dialog.add_response("cancel", "Cancel")
        if entry.get_text():
            dialog.add_response("remove", "Remove Link")
        dialog.add_response("apply", "Apply")
        dialog.set_response_appearance("apply", Adw.ResponseAppearance.SUGGESTED)

        def answered(_dialog, response):
            url = entry.get_text().strip()
            if response == "apply" and url:
                if "://" not in url and not url.startswith("mailto:"):
                    url = "https://" + url
                self.text.set_link(url)
            elif response == "remove":
                self.text.set_link("")
            self.text.grab_focus()

        dialog.connect("response", answered)
        dialog.present(self)


