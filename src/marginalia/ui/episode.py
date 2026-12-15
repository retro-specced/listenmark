"""One episode: its transcript, its show notes, and your notes."""

from gi.repository import Adw, Gio, GLib, Gtk

from .. import RESOURCE
from ..core import text
from ..core.models import Note, Quote
from ..notes.editor import NoteEditor
from ..notes.export import export
from ..notes.page import note_card
from ..transcript.view import TranscriptPane
from .widgets import clear, episode_details, save_file, set_artwork


@Gtk.Template(resource_path=f"{RESOURCE}/ui/episode.ui")
class EpisodePage(Adw.NavigationPage):
    __gtype_name__ = "MarginaliaEpisodePage"
    split = Gtk.Template.Child()
    stack = Gtk.Template.Child()
    artwork = Gtk.Template.Child()
    title_label = Gtk.Template.Child()
    detail_label = Gtk.Template.Child()
    play_button = Gtk.Template.Child()
    about_label = Gtk.Template.Child()
    working_bar = Gtk.Template.Child()
    working_label = Gtk.Template.Child()
    working_progress = Gtk.Template.Child()
    transcript_stack = Gtk.Template.Child()
    empty_page = Gtk.Template.Child()
    busy_page = Gtk.Template.Child()
    busy_progress = Gtk.Template.Child()
    failed_page = Gtk.Template.Child()
    notes_title = Gtk.Template.Child()
    notes_back = Gtk.Template.Child()
    new_note = Gtk.Template.Child()
    delete_note = Gtk.Template.Child()
    notes_stack = Gtk.Template.Child()
    notes_empty = Gtk.Template.Child()
    notes_list_page = Gtk.Template.Child()
    notes_list = Gtk.Template.Child()

    def __init__(self, app, episode_id: int):
        super().__init__()
        self._app = app
        self._db = app.library.db
        self.episode_id = episode_id
        self._tick_id = 0
        self._have_text = False

        self.pane = TranscriptPane()
        self.transcript_stack.add_child(self.pane)
        self.pane.connect("play-requested", lambda _, t: app.play(episode_id, t))
        self.pane.connect("note-requested", lambda _, quotes: self.add_note(quotes))
        self.pane.connect("note-activated", lambda _, note_id: self.open_note(self._db.note(note_id)))
        self.editor = NoteEditor(app.library)
        self.editor.connect("play-requested", lambda _, t: self._play_quote(t))
        self.notes_stack.add_child(self.editor)
        self.notes_back.connect("clicked", lambda _: self._show_note_list())
        self.delete_note.connect("clicked", lambda _: self._ask_delete())
        self.notes_list.connect("row-activated", lambda _, row: self.open_note(row.note))
        self.play_button.connect("clicked", lambda _: app.toggle_episode(episode_id))

        self._actions = Gio.SimpleActionGroup()
        for name, handler in (
                ("download", lambda: app.library.download(episode_id)),
                ("cancel-download", lambda: app.library.cancel_download(episode_id)),
                ("delete-download", self._ask_delete_download),
                ("transcribe", lambda: app.transcribe(episode_id)),
                ("retranscribe", self._ask_retranscribe),
                ("cancel", lambda: app.queue.cancel(episode_id)),
                ("mark-played", lambda: app.library.set_finished(episode_id, True)),
                ("mark-unplayed", lambda: app.library.set_finished(episode_id, False)),
                ("find", self._find),
                ("new-note", self.note_now),
                ("export-notes", self._export_notes)):
            action = Gio.SimpleAction(name=name)
            action.connect("activate", lambda _a, _v, run=handler: run())
            self._actions.add_action(action)
        self.insert_action_group("episode", self._actions)

        player, library, queue = app.player, app.library, app.queue
        self._handlers = [(source, source.connect(signal, handler)) for source, signal, handler in (
            (player, "episode-changed", lambda _: self._sync_player()),
            (player, "notify::playing", lambda *_: self._sync_player()),
            (player, "seeked", lambda _, position: self._on_seeked(position)),
            (library, "episode-changed", lambda _, i: self._refresh() if i == episode_id else None),
            (library, "notes-changed", lambda _, i: self._notes_changed() if i in (0, episode_id) else None),
            (queue, "changed", lambda _: self._refresh()),
            (queue, "progress", self._on_progress),
            (queue, "piece-ready", self._on_piece),
        )]

        episode = self._db.episode(episode_id)
        self.set_title(episode.title)
        self.title_label.set_text(episode.title)
        set_artwork(self.artwork, app, episode.artwork_url)
        markup = text.show_notes_markup(episode.description)
        self.about_label.set_markup(markup or "This episode has no description.")
        if not self.about_label.get_text():
            self.about_label.set_text(text.strip_html(episode.description))
        self._status = episode.transcript_status
        self._load_transcript()
        self._refresh()
        self._notes_changed()
        self._sync_player()

    def release(self):
        self.editor.flush()
        for source, handler in self._handlers:
            source.disconnect(handler)
        self._handlers = []
        self._stop_following()
        self.pane.view.release()

    # State

    def _refresh(self):
        episode = self._db.episode(self.episode_id)
        if not episode:
            return
        self.detail_label.set_text(episode_details(episode, podcast=True))
        if self._status and not episode.transcript_status and self._have_text:
            self._load_transcript()  # it was deleted
        self._status = episode.transcript_status

        job = self._app.queue.job(self.episode_id)
        running = job is not None and job.state != "failed"
        if self._have_text:
            self.transcript_stack.set_visible_child(self.pane)
        elif running:
            self.transcript_stack.set_visible_child(self.busy_page)
            if job.state == "queued":
                self._show_progress(0.0, "Waiting for another episode")
            else:
                self._show_progress(self._app.queue.fraction, self._app.queue.stage or "Starting")
        elif job:
            self.failed_page.set_description(GLib.markup_escape_text(job.error))
            self.transcript_stack.set_visible_child(self.failed_page)
        else:
            self.transcript_stack.set_visible_child(self.empty_page)
        self.working_bar.set_visible(self._have_text and running)

        downloading = self.episode_id in self._app.library.progress
        downloaded = self._app.library.is_downloaded(episode)
        done = episode.transcript_status == "done"
        for name, enabled in (
                ("download", not downloaded and not downloading), ("cancel-download", downloading),
                ("delete-download", downloaded and not running), ("transcribe", not done and not running),
                ("retranscribe", done and not running), ("cancel", running),
                ("mark-played", not episode.finished), ("mark-unplayed", episode.finished),
                ("find", self._have_text)):
            self._actions.lookup_action(name).set_enabled(enabled)

    def _show_progress(self, fraction: float, stage: str):
        self.busy_page.set_description(f"{stage} · {fraction:.0%}" if fraction else stage)
        self.busy_progress.set_fraction(fraction)
        self.working_label.set_text(f"{stage} · {fraction:.0%}")
        self.working_progress.set_fraction(fraction)

    def _on_progress(self, _queue, episode_id, fraction, stage):
        if episode_id == self.episode_id:
            self._show_progress(fraction, stage)

    def _on_piece(self, _queue, episode_id, sentences):
        if episode_id != self.episode_id:
            return
        # Reload from the database: it has the final paragraph numbers.
        shown = len(self.pane.view.index.sentences)
        everything = self._db.sentences(self.episode_id)
        self.pane.view.append(everything[shown:])
        if everything and not self._have_text:
            self._have_text = True
            self.pane.view.set_notes(self._db.episode_notes(self.episode_id))
            self._sync_player()
        self._refresh()

    def _load_transcript(self):
        self.pane.view.clear()
        sentences = self._db.sentences(self.episode_id)
        self.pane.view.append(sentences)
        self._have_text = bool(sentences)
        self.pane.view.set_notes(self._db.episode_notes(self.episode_id))
        self._sync_player()

    # Following playback

    def _is_playing_this(self) -> bool:
        episode = self._app.player.episode
        return episode is not None and episode.id == self.episode_id

    def _sync_player(self):
        player = self._app.player
        mine = self._is_playing_this()
        playing = mine and player.playing
        self.play_button.set_label("Pause" if playing else "Play")
        self.pane.set_active(mine and self._have_text)
        if mine and self._have_text:
            self._follow_once(jump=True)
        if playing and self._have_text:
            if not self._tick_id:
                self._tick_id = self.add_tick_callback(self._on_frame)
        else:
            self._stop_following()

    def _stop_following(self):
        if self._tick_id:
            self.remove_tick_callback(self._tick_id)
            self._tick_id = 0

    def _on_frame(self, _widget, _clock):
        self._follow_once()
        return True

    def _follow_once(self, *, jump=False, position: float | None = None):
        if position is None:
            position = self._app.player.position()
        offset = self._app.settings.get_int("highlight-offset") / 1000
        self.pane.show_time(position - offset, jump=jump)

    def _on_seeked(self, position):
        if self._is_playing_this() and self._have_text:
            self._follow_once(jump=True, position=position)

    # Notes

    def _notes_changed(self):
        notes = self._db.episode_notes(self.episode_id)
        self.pane.view.set_notes(notes)
        clear(self.notes_list)
        for note in notes:
            self.notes_list.append(note_card(note, lambda quote: self._play_quote(quote.start),
                                             show_episode=False))
        self._actions.lookup_action("export-notes").set_enabled(bool(notes))
        if self.editor.note is None:
            self.notes_stack.set_visible_child(self.notes_list_page if notes else self.notes_empty)
        episode = self._db.episode(self.episode_id)
        if episode:
            self.detail_label.set_text(episode_details(episode, podcast=True))

    def _show_note_list(self):
        self.editor.close()
        self._set_editing(False)
        self._notes_changed()

    def _set_editing(self, editing: bool):
        self.notes_back.set_visible(editing)
        self.delete_note.set_visible(editing)
        self.new_note.set_visible(not editing)
        self.notes_title.set_title("Note" if editing else "Notes")
        self.pane.note_button.set_label("Add to Note" if editing else "Add Note")

    def open_note(self, note: Note | None):
        if not note:
            return
        self.editor.open(note)
        self._set_editing(True)
        self.notes_stack.set_visible_child(self.editor)
        self._reveal_notes()
        self.stack.set_visible_child_name("transcript")
        if note.quotes and self._have_text:
            self.pane.scroll_to_quote(note.quotes[0])

    def _reveal_notes(self):
        if self.split.get_width() > 0:
            self.split.set_show_sidebar(True)
            return

        # A page that was only just opened has no size yet, and the pane
        # cannot slide in until it does.
        def when_ready(*_):
            if self.split.get_width() > 0:
                self.split.set_show_sidebar(True)
                return False
            return True
        self.split.add_tick_callback(when_ready)

    def add_note(self, quotes: list[Quote]):
        """New note, or more quotes for the one being edited."""
        if not quotes:
            return
        self.pane.view.clear_selection()
        if self.editor.note is not None and self.split.get_show_sidebar():
            self.editor.add_quotes(quotes)
        else:
            self.editor.close()
            note = self._db.create_note(self.episode_id, quotes)
            self._app.library.notes_changed(self.episode_id)
            self.open_note(note)
        self.editor.text.grab_focus()

    def note_now(self):
        """A note about this moment: the current sentence, or just the time."""
        ranges = self.pane.view.selection.ranges
        if ranges:
            return self.add_note(self.pane.view.quotes())
        quote = Quote(0.0, 0.0, "")
        if self._is_playing_this():
            position = self._app.player.position()
            quote = Quote(position, position, "")
            word = self.pane.view.current_word
            if self._have_text and word >= 0:
                quote = self.pane.view.index.quote(*self.pane.view.index.sentence_range(word))
        self.editor.close()  # so this becomes a new note
        self.add_note([quote])

    def _play_quote(self, seconds: float):
        self.pane.following = True
        self._app.play(self.episode_id, seconds)

    def _confirm(self, heading, body, label, action):
        dialog = Adw.AlertDialog(heading=heading, body=body, default_response="cancel",
                                 close_response="cancel")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("go", label)
        dialog.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", lambda _, response: action() if response == "go" else None)
        dialog.present(self)

    def _ask_delete(self):
        def delete():
            note = self.editor.note
            self.editor.forget()
            self._db.delete_note(note.id)
            self._set_editing(False)
            self._app.library.notes_changed(self.episode_id)
        self._confirm("Delete Note?", "This cannot be undone.", "Delete", delete)

    def _ask_delete_download(self):
        def delete():
            if self._is_playing_this():
                self._app.player.stop()
            self._app.library.delete_download(self.episode_id)
        episode = self._db.episode(self.episode_id)
        if episode.transcript_status:
            self._confirm("Delete Download and Transcript?",
                          "A new download may contain different ads, so the transcript would no longer "
                          "line up. Your notes are kept.", "Delete", delete)
        else:
            delete()

    def _ask_retranscribe(self):
        def again():
            self._db.delete_transcript(self.episode_id)
            self._load_transcript()
            self._app.transcribe(self.episode_id)
        self._confirm("Transcribe Again?", "The current transcript will be replaced. Your notes are kept.",
                      "Replace", again)

    def _export_notes(self):
        self.editor.flush()
        notes = self._db.episode_notes(self.episode_id)
        name = "".join(c for c in notes[0].episode_title if c not in '/\\:*?"<>|')[:80].strip()
        save_file(self._app.window, f"{name or 'Notes'}.md", export(notes), self._app.window.toast)

    def _find(self):
        self.stack.set_visible_child_name("transcript")
        self.pane.open_find()
