"""Every note, with search and tag filters."""

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from .. import RESOURCE
from ..core import text
from ..core.models import Note
from ..ui.widgets import QuoteView, clear, tag_label
from .document import plain_text

LIMIT = 100


def note_card(note: Note, on_play, *, show_episode: bool) -> Gtk.ListBoxRow:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9, css_classes=["note-card"])
    if show_episode:
        box.append(Gtk.Label(label=note.episode_title, xalign=0, css_classes=["heading"],
                             ellipsize=Pango.EllipsizeMode.END))
        box.append(Gtk.Label(label=f"{note.podcast_title} · {text.day(note.created)}", xalign=0,
                             css_classes=["caption", "dimmed"], ellipsize=Pango.EllipsizeMode.END))
    for quote in note.quotes[:3]:
        box.append(QuoteView(quote, on_play, lines=3))
    if len(note.quotes) > 3:
        box.append(Gtk.Label(label=f"{len(note.quotes) - 3} more quotes", xalign=0,
                             css_classes=["caption", "dimmed"]))
    body = plain_text(note.body).strip()
    if body:
        box.append(Gtk.Label(label=body, xalign=0, wrap=True, lines=6,
                             wrap_mode=Pango.WrapMode.WORD_CHAR, ellipsize=Pango.EllipsizeMode.END))
    if note.tags:
        tags = Adw.WrapBox(child_spacing=6, line_spacing=6)
        for tag in note.tags:
            tags.append(tag_label(tag))
        box.append(tags)
    row = Gtk.ListBoxRow(child=box, activatable=True)
    row.note = note
    return row


@Gtk.Template(resource_path=f"{RESOURCE}/ui/notes.ui")
class NotesPage(Adw.NavigationPage):
    __gtype_name__ = "ListenmarkNotesPage"
    stack = Gtk.Template.Child()
    empty_page = Gtk.Template.Child()
    list_page = Gtk.Template.Child()
    search_entry = Gtk.Template.Child()
    tags_box = Gtk.Template.Child()
    list = Gtk.Template.Child()
    no_match = Gtk.Template.Child()

    def __init__(self, app):
        super().__init__()
        self._app = app
        self._db = app.library.db
        self._tags: set[str] = set()
        actions = Gio.SimpleActionGroup()
        self._sort = Gio.SimpleAction.new_stateful("sort", GLib.VariantType("s"), GLib.Variant("s", "newest"))
        self._sort.connect("activate", self._on_sort)
        actions.add_action(self._sort)
        self.insert_action_group("notes", actions)
        self.search_entry.connect("search-changed", lambda _: self._show_notes())
        self.list.connect("row-activated", lambda _, row: app.window.show_note(row.note))
        self._handler = app.library.connect("notes-changed", lambda *_: self.reload())
        self.reload()

    def release(self):
        self._app.library.disconnect(self._handler)

    def _on_sort(self, action, value):
        action.set_state(value)
        self._show_notes()

    def reload(self):
        tags = self._db.tags()
        self._tags &= {name for name, _count in tags}
        clear(self.tags_box)
        for name, count in tags:
            button = Gtk.ToggleButton(label=f"{name}  {count}", active=name in self._tags,
                                      css_classes=["tag-filter"])
            button.connect("toggled", self._on_tag, name)
            self.tags_box.append(button)
        self.tags_box.set_visible(bool(tags))
        self._show_notes()

    def _on_tag(self, button, name):
        (self._tags.add if button.get_active() else self._tags.discard)(name)
        self._show_notes()

    def _show_notes(self):
        query = self.search_entry.get_text()
        notes = self._db.search_notes(query, sorted(self._tags),
                                      self._sort.get_state().get_string() == "oldest")
        clear(self.list)
        for note in notes[:LIMIT]:
            self.list.append(note_card(note, lambda quote, n=note: self._app.play(n.episode_id, quote.start),
                                       show_episode=True))
        filtered = bool(query.strip() or self._tags)
        self.stack.set_visible_child(self.list_page if notes or filtered else self.empty_page)
        self.list.set_visible(bool(notes))
        self.no_match.set_visible(not notes)
