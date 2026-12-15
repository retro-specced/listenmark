from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from . import APP_ID, RESOURCE, VERSION
from .core import feeds
from .core.player import SPEEDS
from .notes.export import export
from .notes.page import NotesPage
from .ui.add_podcast import AddPodcastDialog
from .ui.episode import EpisodePage
from .ui.pages import NewEpisodesPage, PodcastPage, PodcastsPage, QueuePage
from .ui.player_bar import PlayerBar
from .ui.preferences import Preferences
from .ui.widgets import open_file, save_file

_PAGES = (("New Episodes", "audio-headphones-symbolic", NewEpisodesPage),
          ("Podcasts", "view-grid-symbolic", PodcastsPage),
          ("Notes", "document-edit-symbolic", NotesPage),
          ("Queue", "view-list-symbolic", QueuePage))
NEW, PODCASTS, NOTES, QUEUE = range(4)


@Gtk.Template(resource_path=f"{RESOURCE}/ui/window.ui")
class Window(Adw.ApplicationWindow):
    __gtype_name__ = "ListenmarkWindow"
    toasts = Gtk.Template.Child()
    toolbar = Gtk.Template.Child()
    split = Gtk.Template.Child()
    sidebar_list = Gtk.Template.Child()
    content_page = Gtk.Template.Child()
    navigation = Gtk.Template.Child()

    def __init__(self, app):
        super().__init__(application=app)
        self._app = app
        app.window = self
        settings = app.settings
        self.set_default_size(settings.get_int("window-width"), settings.get_int("window-height"))
        if settings.get_boolean("window-maximized"):
            self.maximize()

        self._open: list = []
        for title, icon, _page in _PAGES:
            box = Gtk.Box(spacing=12)
            box.append(Gtk.Image(icon_name=icon))
            box.append(Gtk.Label(label=title, xalign=0, hexpand=True))
            badge = Gtk.Label(css_classes=["caption", "dimmed", "numeric"])
            box.append(badge)
            row = Gtk.ListBoxRow(child=box)
            row.badge = badge
            self.sidebar_list.append(row)
        self.sidebar_list.connect("row-activated", lambda _, row: self.show_section(row.get_index()))
        self.navigation.connect("popped", lambda _, page: self._close_page(page))
        self.toolbar.add_bottom_bar(PlayerBar(app))
        self._add_actions()

        app.player.connect("episode-changed", lambda player: self.toolbar.set_reveal_bottom_bars(
            player.episode is not None))
        app.player.connect("failed", lambda _, message: self.toast(f"Playback stopped: {message}"))
        app.library.connect("download-finished", self._on_download)
        app.queue.connect("changed", lambda _: self._show_badge())
        app.queue.connect("finished", self._on_transcribed)
        app.queue.connect("cpu-fallback", lambda _: self.toast(
            "Whisper ran on the processor, not the graphics card", "Preferences", "win.preferences"))
        self._show_badge()
        self.show_section(NEW if app.library.db.podcasts() else PODCASTS, reveal=False)

    def _add_actions(self):
        app, settings, player = self._app, self._app.settings, self._app.player
        for name, handler, keys in (
                ("add-podcast", lambda: AddPodcastDialog(app).present(self), ["<Control>d"]),
                ("import-opml", self._import_opml, []),
                ("export-opml", self._export_opml, []),
                ("export-notes", self._export_notes, []),
                ("refresh-all", self._refresh_all, ["<Control>r", "F5"]),
                ("preferences", lambda: Preferences(app).present(self), ["<Control>comma"]),
                ("about", self._about, []),
                ("play-pause", player.toggle, ["<Control>space"]),
                ("skip-back", lambda: player.skip(-settings.get_int("skip-back")), []),
                ("skip-forward", lambda: player.skip(settings.get_int("skip-forward")), []),
                ("faster", lambda: self._change_speed(1), ["<Control>plus", "<Control>equal"]),
                ("slower", lambda: self._change_speed(-1), ["<Control>minus"]),
                ("find", lambda: self._episode_action("find"), ["<Control>f"]),
                ("new-note", lambda: self._episode_action("new-note"), ["<Control>n"])):
            action = Gio.SimpleAction(name=name)
            action.connect("activate", lambda _a, _v, run=handler: run())
            self.add_action(action)
            app.set_accels_for_action(f"win.{name}", keys)
        speed = Gio.SimpleAction.new_stateful("speed", GLib.VariantType("d"),
                                              GLib.Variant("d", player.speed))
        speed.connect("activate", lambda _, value: player.set_speed(value.unpack()))
        settings.connect("changed::playback-speed", lambda *_: speed.set_state(
            GLib.Variant("d", player.speed)))
        self.add_action(speed)
        # Handled after text fields have had their say, where Ctrl+Left and
        # Ctrl+Right move by words.
        shortcuts = Gtk.ShortcutController(propagation_phase=Gtk.PropagationPhase.BUBBLE)
        for key, name in ((Gdk.KEY_Left, "skip-back"), (Gdk.KEY_Right, "skip-forward")):
            shortcuts.add_shortcut(Gtk.Shortcut.new(
                Gtk.KeyvalTrigger.new(key, Gdk.ModifierType.CONTROL_MASK),
                Gtk.NamedAction.new(f"win.{name}")))
        self.add_controller(shortcuts)

    def do_close_request(self):
        settings = self._app.settings
        settings.set_boolean("window-maximized", self.is_maximized())
        if not self.is_maximized():
            width, height = self.get_default_size()
            settings.set_int("window-width", width)
            settings.set_int("window-height", height)
        for page in self._open:
            page.release()
        self._open = []
        self._app.close_down()
        return Adw.ApplicationWindow.do_close_request(self)

    # Navigation

    def show_section(self, index: int, *, reveal: bool = True):
        self.sidebar_list.select_row(self.sidebar_list.get_row_at_index(index))
        title, _icon, make = _PAGES[index]
        page = make(self._app)
        old, self._open = self._open, [page]
        self.navigation.replace([page])
        for previous in old:
            previous.release()
        self.content_page.set_title(title)
        if reveal:
            self.split.set_show_content(True)

    def _push(self, page):
        self._open.append(page)
        self.navigation.push(page)
        self.split.set_show_content(True)

    def _close_page(self, page):
        if page in self._open:
            self._open.remove(page)
            page.release()

    def show_podcast(self, podcast_id: int):
        self._push(PodcastPage(self._app, podcast_id))

    def show_episode(self, episode_id: int) -> EpisodePage:
        current = self.navigation.get_visible_page()
        if isinstance(current, EpisodePage) and current.episode_id == episode_id:
            self.split.set_show_content(True)
            return current
        page = EpisodePage(self._app, episode_id)
        self._push(page)
        return page

    def show_note(self, note):
        self.show_episode(note.episode_id).open_note(note)

    def leave_podcast(self):
        self.show_section(PODCASTS)

    def _episode_action(self, name: str):
        page = self.navigation.get_visible_page()
        if isinstance(page, EpisodePage):
            page.activate_action(f"episode.{name}", None)

    # Messages

    def toast(self, message: str, button: str = "", action: str = ""):
        toast = Adw.Toast(title=message, use_markup=False)
        if button:
            toast.set_button_label(button)
            toast.set_action_name(action)
        self.toasts.add_toast(toast)

    def _show_badge(self):
        count = sum(j.state != "failed" for j in self._app.library.db.jobs())
        self.sidebar_list.get_row_at_index(QUEUE).badge.set_text(str(count) if count else "")

    def _on_download(self, _library, episode_id, error):
        if error and error != "cancelled" and self._app.queue.current != episode_id:
            self.toast(f"Download failed: {error}")

    def _on_transcribed(self, _queue, episode_id, error):
        episode = self._app.library.db.episode(episode_id)
        if episode:
            self.toast(f"Could not transcribe “{episode.title}”" if error
                       else f"Transcribed “{episode.title}”")

    # Actions

    def _change_speed(self, step: int):
        speed = self._app.player.speed
        options = [s for s in SPEEDS if (s > speed if step > 0 else s < speed)]
        if options:
            self._app.player.set_speed(options[0] if step > 0 else options[-1])

    def _refresh_all(self):
        def done(failures):
            if failures:
                self.toast(f"Could not refresh {failures[0]}" if len(failures) == 1
                           else f"Could not refresh {len(failures)} podcasts")
            else:
                self.toast("Podcasts are up to date")
        if self._app.library.db.podcasts():
            self._app.library.refresh_all(done)

    def _import_opml(self):
        def read(data):
            try:
                urls = feeds.read_opml(data)
            except feeds.FeedError as error:
                return self.toast(str(error))
            if not urls:
                return self.toast("This file has no podcasts in it")
            left, added = [len(urls)], []

            def done(podcast_id, error):
                if not error:
                    added.append(podcast_id)
                left[0] -= 1
                if left[0] == 0:
                    self.toast(f"Added {len(added)} of {len(urls)} podcasts")
            self.toast(f"Adding {len(urls)} podcasts…")
            for url in urls:
                self._app.library.subscribe(url, done)
        open_file(self, "Import Podcasts", ("OPML files", "*.opml", "*.xml"), read, self.toast)

    def _export_opml(self):
        save_file(self, "podcasts.opml", feeds.write_opml(self._app.library.db.podcasts()), self.toast)

    def _export_notes(self):
        for page in self._open:
            if isinstance(page, EpisodePage):
                page.editor.flush()
        notes = self._app.library.db.search_notes(oldest_first=True)
        if notes:
            save_file(self, "Podcast Notes.md", export(notes), self.toast)
        else:
            self.toast("There are no notes to export")

    def _about(self):
        Adw.AboutDialog(application_name="Listenmark", application_icon=APP_ID, version=VERSION,
                        comments="Read along with podcasts and take notes on what you hear.",
                        license_type=Gtk.License.GPL_3_0,
                        website="https://github.com/retro-specced/listenmark",
                        issue_url="https://github.com/retro-specced/listenmark/issues").present(self)
