import os

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import APP_ID, RESOURCE
from .core import paths
from .core.artwork import ArtworkCache
from .core.db import Database
from .core.library import Library
from .core.mpris import Mpris
from .core.net import Http
from .core.player import Player
from .transcription.models import ModelStore
from .transcription.queue import TranscriptionQueue
from .ui import shortcuts
from .window import Window


def _open_settings() -> Gio.Settings:
    # The AppImage keeps them in a file, because some desktops lack the service that
    # normally saves them.
    path = os.environ.get("LISTENMARK_SETTINGS_FILE")
    if not path:
        return Gio.Settings(schema_id=APP_ID)
    return Gio.Settings.new_with_backend(APP_ID, Gio.keyfile_settings_backend_new(path, "/", None))


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, resource_base_path=RESOURCE)
        GLib.set_application_name("Listenmark")
        self.window: Window | None = None
        self._closed = False

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.settings = _open_settings()
        paths.make_private()
        self.db = Database(paths.ensure(paths.data_dir()) / "library.db")
        self.http = Http()
        self.artwork = ArtworkCache(self.http)
        self.library = Library(self.db, self.http)
        self.player = Player(self.db, self.settings)
        self.queue = TranscriptionQueue(self.library, self.settings)
        self.models = ModelStore(self.http)
        self.models.connect("finished", self._on_model)
        self._mpris = Mpris(self, self.player, self.settings)
        self.library.connect("download-finished", self._on_download)
        self.player.connect("finished", lambda _, i: self.library.emit("episode-changed", i))

        quit_action = Gio.SimpleAction(name="quit")
        quit_action.connect("activate", lambda *_: self.window.close() if self.window else self.quit())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Control>q"])
        shortcuts_action = Gio.SimpleAction(name="shortcuts")
        shortcuts_action.connect("activate", lambda *_: shortcuts.show(self.window))
        self.add_action(shortcuts_action)
        self.set_accels_for_action("app.shortcuts", ["<Control>question"])
        # Otherwise opening the show notes selects all of them.
        Gtk.Settings.get_default().set_property("gtk-label-select-on-focus", False)
        self._text_size = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self._text_size,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        self.settings.connect("changed::transcript-scale", lambda *_: self._set_text_size())
        self._set_text_size()

    def _set_text_size(self):
        scale = self.settings.get_double("transcript-scale")
        self._text_size.load_from_string(f"textview.transcript {{ font-size: {scale:.2f}em; }}")

    def do_activate(self):
        if self.window is None:
            Window(self)
            self.queue.resume()
            self.library.refresh_all()
        self.window.present()

    def close_down(self):
        if not self._closed:
            self._closed = True
            self.player.stop()
            self.queue.shut_down()

    def do_shutdown(self):
        if hasattr(self, "db"):
            self.close_down()
            self.db.close()
        Adw.Application.do_shutdown(self)

    # Things several pages need

    def play(self, episode_id: int, at: float | None = None):
        episode = self.db.episode(episode_id)
        if episode:
            self.player.load(episode, at=at)

    def toggle_episode(self, episode_id: int):
        if self.player.episode and self.player.episode.id == episode_id:
            self.player.toggle()
        else:
            self.play(episode_id)

    def transcribe(self, episode_id: int):
        problem = self.queue.problem()
        if problem:
            self.window.toast(problem, "Preferences", "win.preferences")
        else:
            self.queue.add(episode_id)

    def _on_model(self, _store, _name, path, error):
        if path:
            self.settings.set_string("whisper-model", path)
            self.window.toast("The Whisper model is ready")
        elif error:
            self.window.toast(error)

    def unsubscribe(self, podcast_id: int):
        for job in self.db.jobs():
            if self.db.episode(job.episode_id).podcast_id == podcast_id:
                self.queue.cancel(job.episode_id)
        if self.player.episode and self.player.episode.podcast_id == podcast_id:
            self.player.stop()
        self.library.unsubscribe(podcast_id)
        self.window.leave_podcast()

    def _on_download(self, _library, episode_id, error):
        if not error:
            self.player.use_download(self.db.episode(episode_id))
