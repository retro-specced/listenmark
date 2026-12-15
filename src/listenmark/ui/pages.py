"""The simpler pages: new episodes, podcasts, one podcast, and the queue."""

from gi.repository import Adw, Gio, Gtk, Pango

from ..core import text
from .widgets import EpisodeList, artwork, clear


def page_body(child: Gtk.Widget, width: int = 860) -> Gtk.ScrolledWindow:
    child.set_margin_top(12)
    child.set_margin_bottom(24)
    child.set_margin_start(12)
    child.set_margin_end(12)
    return Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                              child=Adw.Clamp(child=child, maximum_size=width))


class Page(Adw.NavigationPage):
    def __init__(self, title: str):
        super().__init__(title=title)
        self.header = Adw.HeaderBar()
        self.stack = Gtk.Stack()
        view = Adw.ToolbarView(content=self.stack)
        view.add_top_bar(self.header)
        self.set_child(view)
        self._handlers = []

    def listen(self, source, signal, handler):
        self._handlers.append((source, source.connect(signal, handler)))

    def release(self):
        for source, handler in self._handlers:
            source.disconnect(handler)
        self._handlers = []


def add_button(label: str) -> Gtk.Button:
    return Gtk.Button(label=label, action_name="win.add-podcast", halign=Gtk.Align.CENTER,
                      css_classes=["pill", "suggested-action"])


class NewEpisodesPage(Page):
    def __init__(self, app):
        super().__init__("New Episodes")
        self._empty = Adw.StatusPage(icon_name="audio-headphones-symbolic", title="No New Episodes",
                                     description="Episodes from your podcasts appear here.",
                                     child=add_button("Find Podcasts"))
        self._list = EpisodeList(app, app.library.db.recent_episodes, show_podcast=True)
        self._body = page_body(self._list)
        self.stack.add_child(self._empty)
        self.stack.add_child(self._body)
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh All (Ctrl+R)",
                             action_name="win.refresh-all")
        self.header.pack_end(refresh)
        self.listen(app.library, "podcasts-changed", lambda _: self._reload())
        self._show()

    def _reload(self):
        self._list.reload()
        self._show()

    def _show(self):
        self.stack.set_visible_child(self._empty if self._list.is_empty else self._body)

    def release(self):
        super().release()
        self._list.release()


class PodcastsPage(Page):
    def __init__(self, app):
        super().__init__("Podcasts")
        self._app = app
        self._empty = Adw.StatusPage(icon_name="audio-headphones-symbolic", title="No Podcasts Yet",
                                     description="Find a show by name, or paste the address of its feed.",
                                     child=add_button("Find Podcasts"))
        self._grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                 min_children_per_line=2, max_children_per_line=6,
                                 column_spacing=6, row_spacing=6, valign=Gtk.Align.START)
        self._grid.connect("child-activated", lambda _, child: app.window.show_podcast(child.podcast_id))
        self._body = page_body(self._grid, 1100)
        self.stack.add_child(self._empty)
        self.stack.add_child(self._body)
        self.listen(app.library, "podcasts-changed", lambda _: self._reload())
        self._reload()

    def _reload(self):
        clear(self._grid)
        podcasts = self._app.library.db.podcasts()
        for podcast in podcasts:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["podcast-tile"])
            box.append(artwork(self._app, podcast.artwork_url, 140))
            box.append(Gtk.Label(label=podcast.title, css_classes=["heading"], lines=2, wrap=True,
                                 ellipsize=Pango.EllipsizeMode.END, justify=Gtk.Justification.CENTER,
                                 max_width_chars=16))
            child = Gtk.FlowBoxChild(child=box, tooltip_text=podcast.title)
            child.podcast_id = podcast.id
            self._grid.append(child)
        self.stack.set_visible_child(self._body if podcasts else self._empty)


class PodcastPage(Page):
    def __init__(self, app, podcast_id: int):
        podcast = app.library.db.podcast(podcast_id)
        super().__init__(podcast.title)
        self._app = app
        self._podcast_id = podcast_id
        self.header.set_show_title(False)

        menu = Gio.Menu()
        menu.append("Copy Feed Address", "podcast.copy")
        if podcast.site_url.startswith(("http://", "https://")):
            menu.append("Open Website", "podcast.website")
        danger = Gio.Menu()
        danger.append("Unsubscribe…", "podcast.unsubscribe")
        menu.append_section(None, danger)
        self.header.pack_end(Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=menu,
                                            tooltip_text="Podcast Menu"))
        self._refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh")
        self._refresh.connect("clicked", self._on_refresh)
        self.header.pack_end(self._refresh)
        actions = Gio.SimpleActionGroup()
        for name, handler in (
                ("copy", lambda *_: self.get_clipboard().set(podcast.feed_url)),
                ("website", lambda *_: Gtk.UriLauncher(uri=podcast.site_url).launch(app.window, None, None)),
                ("unsubscribe", lambda *_: self._ask_unsubscribe(podcast))):
            action = Gio.SimpleAction(name=name)
            action.connect("activate", handler)
            actions.add_action(action)
        self.insert_action_group("podcast", actions)

        top = Gtk.Box(spacing=18)
        top.append(artwork(app, podcast.artwork_url, 128))
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER, hexpand=True)
        words.append(Gtk.Label(label=podcast.title, xalign=0, wrap=True, css_classes=["title-2"]))
        if podcast.author:
            words.append(Gtk.Label(label=podcast.author, xalign=0, wrap=True, css_classes=["dimmed"]))
        about = text.strip_html(podcast.description)
        if about:
            words.append(Gtk.Label(label=about, xalign=0, wrap=True, lines=3,
                                   ellipsize=Pango.EllipsizeMode.END, tooltip_text=about[:600]))
        top.append(words)

        database = app.library.db
        self._list = EpisodeList(app, lambda limit, offset: database.episodes(podcast_id, limit, offset),
                                 show_podcast=False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        box.append(top)
        box.append(self._list)
        self.stack.add_child(page_body(box))

    def _on_refresh(self, _button):
        self._refresh.set_sensitive(False)

        def done(_podcast_id, error):
            self._refresh.set_sensitive(True)
            if error:
                self._app.window.toast(error)
            else:
                self._list.reload()
        self._app.library.refresh(self._podcast_id, done)

    def _ask_unsubscribe(self, podcast):
        notes = sum(e.note_count for e in self._app.library.db.episodes(podcast.id, -1))
        body = "Its downloads and transcripts will be deleted."
        if notes:
            body = (f"Its downloads, transcripts and {notes} note{'s' if notes != 1 else ''} will be "
                    "deleted. Export the notes first if you want to keep them.")
        dialog = Adw.AlertDialog(heading=f"Unsubscribe From “{podcast.title}”?", body=body,
                                 default_response="cancel", close_response="cancel")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("remove", "Unsubscribe")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", lambda _, response:
                       self._app.unsubscribe(podcast.id) if response == "remove" else None)
        dialog.present(self)

    def release(self):
        super().release()
        self._list.release()


class QueuePage(Page):
    def __init__(self, app):
        super().__init__("Queue")
        self._app = app
        self._rows = {}
        self._empty = Adw.StatusPage(icon_name="view-list-symbolic", title="Nothing in the Queue",
                                     description="Episodes you transcribe or download appear here.")
        self._jobs = Adw.PreferencesGroup(title="Transcription",
                                          description="Episodes are transcribed one at a time.")
        self._downloads = Adw.PreferencesGroup(title="Downloads")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        box.append(self._jobs)
        box.append(self._downloads)
        self._body = page_body(box)
        self.stack.add_child(self._empty)
        self.stack.add_child(self._body)
        self._shown = []
        self.listen(app.queue, "changed", lambda _: self._reload())
        self.listen(app.queue, "progress", self._on_progress)
        self.listen(app.library, "download-progress", self._on_download)
        self.listen(app.library, "episode-changed", lambda *_: self._reload())
        self._reload()

    def _add(self, group, key, title, subtitle, *buttons):
        row = Adw.ActionRow(use_markup=False, title_lines=1, activatable=True)
        row.set_title(title)
        row.set_subtitle(subtitle)
        row.connect("activated", lambda _: self._app.window.show_episode(key[1]))
        bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, width_request=110, visible=False)
        row.add_suffix(bar)
        for icon, tip, action in buttons:
            button = Gtk.Button(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.CENTER,
                                css_classes=["flat", "circular"])
            button.connect("clicked", lambda _, a=action: a())
            row.add_suffix(button)
        row.bar = bar
        group.add(row)
        self._shown.append((group, row))
        self._rows[key] = row

    def _reload(self):
        for group, row in self._shown:
            group.remove(row)
        self._shown, self._rows = [], {}
        queue, library = self._app.queue, self._app.library
        jobs = library.db.jobs()
        for job in jobs:
            episode_id = job.episode_id
            buttons = [("window-close-symbolic", "Remove", lambda i=episode_id: queue.cancel(i))]
            if job.state == "failed":
                buttons.insert(0, ("view-refresh-symbolic", "Try Again", lambda i=episode_id: queue.add(i)))
            status = {"queued": "Waiting", "failed": job.error}.get(job.state, queue.stage or "Starting")
            self._add(self._jobs, ("job", episode_id), job.episode_title,
                      f"{job.podcast_title} · {status}", *buttons)
            if job.state == "running":
                self._on_progress(queue, episode_id, queue.fraction, queue.stage or "Starting")
        downloads = [i for i in library.progress if i != queue.current]
        for episode_id in downloads:
            episode = library.db.episode(episode_id)
            self._add(self._downloads, ("download", episode_id), episode.title, episode.podcast_title,
                      ("window-close-symbolic", "Cancel", lambda i=episode_id: library.cancel_download(i)))
            self._on_download(library, episode_id, library.progress[episode_id])
        self._jobs.set_visible(bool(jobs))
        self._downloads.set_visible(bool(downloads))
        self.stack.set_visible_child(self._body if jobs or downloads else self._empty)

    def _on_progress(self, _queue, episode_id, fraction, stage):
        row = self._rows.get(("job", episode_id))
        if row:
            episode = self._app.library.db.episode(episode_id)
            row.set_subtitle(f"{episode.podcast_title} · {stage} · {fraction:.0%}")
            row.bar.set_visible(True)
            row.bar.set_fraction(fraction)

    def _on_download(self, _library, episode_id, fraction):
        row = self._rows.get(("download", episode_id))
        if row:
            row.bar.set_visible(True)
            row.bar.set_fraction(fraction)
