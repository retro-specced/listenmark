"""Small pieces shared by several pages."""

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from ..core import text
from ..core.models import Episode, Quote


def set_artwork(image: Gtk.Image, app, url: str):
    """Show a picture in an image, ignoring late answers for older requests."""
    image.wanted = url
    image.set_from_icon_name("audio-x-generic-symbolic")

    def ready(texture):
        if image.wanted == url:
            image.set_from_paintable(texture)

    app.artwork.load(url, ready)


def artwork(app, url: str, size: int) -> Gtk.Image:
    image = Gtk.Image(pixel_size=size, overflow=Gtk.Overflow.HIDDEN, css_classes=["artwork"],
                      valign=Gtk.Align.CENTER)
    if size < 60:
        image.add_css_class("small")
    set_artwork(image, app, url)
    return image


def clear(container):
    while child := container.get_first_child():
        container.remove(child)


def episode_details(episode: Episode, *, podcast: bool) -> str:
    parts = [episode.podcast_title] if podcast else []
    parts.append(text.day(episode.published))
    if episode.position > 30 and not episode.finished and episode.duration:
        parts.append(f"{text.length(episode.duration - episode.position)} left")
    elif episode.duration:
        parts.append(text.length(episode.duration))
    if episode.finished:
        parts.append("Played")
    if episode.transcript_status == "done":
        parts.append("Transcript")
    if episode.note_count:
        parts.append(f"{episode.note_count} note{'s' if episode.note_count != 1 else ''}")
    return " · ".join(p for p in parts if p)


class EpisodeRow(Adw.ActionRow):
    def __init__(self, app, episode: Episode, *, show_podcast: bool):
        super().__init__(activatable=True, use_markup=False, title_lines=2, subtitle_lines=1)
        self._app = app
        self._show_podcast = show_podcast
        self.episode_id = episode.id
        if show_podcast:
            self.add_prefix(artwork(app, episode.artwork_url, 48))
        self._download = Gtk.Button(valign=Gtk.Align.CENTER, css_classes=["flat", "circular"])
        self._download.connect("clicked", self._on_download)
        self._progress = Gtk.Label(css_classes=["caption", "numeric", "dimmed"], visible=False)
        self._play = Gtk.Button(valign=Gtk.Align.CENTER, css_classes=["flat", "circular"])
        self._play.connect("clicked", self._on_play)
        for widget in (self._progress, self._download, self._play):
            self.add_suffix(widget)
        self.update(episode)

    def update(self, episode: Episode):
        self.set_title(episode.title)
        self.set_subtitle(episode_details(episode, podcast=self._show_podcast))
        if episode.finished:
            self.add_css_class("dimmed")
        else:
            self.remove_css_class("dimmed")
        fraction = self._app.library.progress.get(episode.id)
        self._downloading = fraction is not None
        self._progress.set_visible(self._downloading)
        self._download.set_visible(self._downloading or not self._app.library.is_downloaded(episode))
        icon, tip = (("window-close-symbolic", "Cancel Download") if self._downloading
                     else ("folder-download-symbolic", "Download"))
        self._download.set_icon_name(icon)
        self._download.set_tooltip_text(tip)
        self.show_progress(fraction or 0.0)
        self.update_playing()

    def show_progress(self, fraction: float):
        self._progress.set_text(f"{fraction:.0%}" if fraction else "…")

    def update_playing(self):
        player = self._app.player
        playing = player.playing and player.episode and player.episode.id == self.episode_id
        self._play.set_icon_name(f"media-playback-{'pause' if playing else 'start'}-symbolic")
        self._play.set_tooltip_text("Pause" if playing else "Play")

    def _on_play(self, _button):
        self._app.toggle_episode(self.episode_id)

    def _on_download(self, _button):
        if self._downloading:
            self._app.library.cancel_download(self.episode_id)
        else:
            self._app.library.download(self.episode_id)


class EpisodeList(Gtk.Box):
    """A list of episodes that loads more on request and stays up to date."""

    PAGE = 50

    def __init__(self, app, fetch, *, show_podcast: bool):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._app = app
        self._fetch = fetch
        self._show_podcast = show_podcast
        self._rows: dict[int, EpisodeRow] = {}
        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        self._list.connect("row-activated", lambda _, row: app.window.show_episode(row.episode_id))
        self._more = Gtk.Button(label="Show More", halign=Gtk.Align.CENTER, css_classes=["pill"])
        self._more.connect("clicked", lambda _: self._load())
        self.append(self._list)
        self.append(self._more)
        library = app.library
        self._handlers = [
            (library, library.connect("episode-changed", self._on_changed)),
            (library, library.connect("download-progress", self._on_progress)),
            (app.player, app.player.connect("notify::playing", self._on_playing)),
            (app.player, app.player.connect("episode-changed", self._on_playing)),
        ]
        self.reload()

    def release(self):
        for source, handler in self._handlers:
            source.disconnect(handler)
        self._handlers = []

    @property
    def is_empty(self) -> bool:
        return not self._rows

    def reload(self):
        wanted = max(self.PAGE, len(self._rows))
        clear(self._list)
        self._rows = {}
        self._load(wanted)

    def _load(self, count: int = PAGE):
        # Ask for one extra to know whether there are more.
        episodes = self._fetch(count + 1, len(self._rows))
        for episode in episodes[:count]:
            row = EpisodeRow(self._app, episode, show_podcast=self._show_podcast)
            self._rows[episode.id] = row
            self._list.append(row)
        self._more.set_visible(len(episodes) > count)
        self._list.set_visible(bool(self._rows))

    def _on_changed(self, library, episode_id):
        if episode_id in self._rows:
            episode = library.db.episode(episode_id)
            if episode:
                self._rows[episode_id].update(episode)

    def _on_progress(self, _library, episode_id, fraction):
        if episode_id in self._rows:
            self._rows[episode_id].show_progress(fraction)

    def _on_playing(self, *_):
        for row in self._rows.values():
            row.update_playing()


class QuoteView(Gtk.Box):
    """A transcript quote with its time, as shown in notes."""

    def __init__(self, quote: Quote, on_play, on_remove=None, lines: int = 0):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=3, css_classes=["quote"])
        head = Gtk.Box(spacing=3)
        play = Gtk.Button(css_classes=["flat", "caption", "numeric"], child=Adw.ButtonContent(
            icon_name="media-playback-start-symbolic", label=text.clock(quote.start)),
            tooltip_text="Play From Here", halign=Gtk.Align.START, hexpand=True)
        play.connect("clicked", lambda _: on_play(quote))
        head.append(play)
        if on_remove:
            remove = Gtk.Button(icon_name="window-close-symbolic", css_classes=["flat", "circular"],
                                tooltip_text="Remove Quote")
            remove.connect("clicked", lambda _: on_remove(quote))
            head.append(remove)
        self.append(head)
        if quote.text:
            label = Gtk.Label(label=quote.text, xalign=0, wrap=True, css_classes=["dimmed"],
                              wrap_mode=Pango.WrapMode.WORD_CHAR)
            if lines:
                label.set_lines(lines)
                label.set_ellipsize(Pango.EllipsizeMode.END)
            else:
                label.set_selectable(True)
            self.append(label)


def tag_label(name: str) -> Gtk.Label:
    return Gtk.Label(label=name, css_classes=["tag"])


def save_file(window, name: str, content: str, on_done):
    dialog = Gtk.FileDialog(initial_name=name, title="Export")

    def chosen(dialog, result):
        try:
            file = dialog.save_finish(result)
        except GLib.Error:
            return  # dismissed
        try:
            file.replace_contents(content.encode(), None, False, Gio.FileCreateFlags.NONE, None)
        except GLib.Error as error:
            on_done(f"The file could not be saved: {error.message}")
        else:
            on_done(f"Saved “{file.get_basename()}”")

    dialog.save(window, None, chosen)


def open_file(window, title: str, filters, on_bytes, on_error):
    dialog = Gtk.FileDialog(title=title)
    if filters:
        store = Gio.ListStore(item_type=Gtk.FileFilter)
        wanted = Gtk.FileFilter(name=filters[0])
        for pattern in filters[1:]:
            wanted.add_pattern(pattern)
        store.append(wanted)
        dialog.set_filters(store)

    def chosen(dialog, result):
        try:
            file = dialog.open_finish(result)
        except GLib.Error:
            return  # dismissed
        try:
            _ok, data, _etag = file.load_contents(None)
        except GLib.Error as error:
            on_error(f"The file could not be opened: {error.message}")
        else:
            on_bytes(data)

    dialog.open(window, None, chosen)


