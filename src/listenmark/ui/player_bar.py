from gi.repository import Gio, GLib, Gtk

from .. import RESOURCE
from ..core import text
from ..core.player import SPEEDS
from .widgets import set_artwork


def speed_label(speed: float) -> str:
    return f"{speed:g}×"


@Gtk.Template(resource_path=f"{RESOURCE}/ui/player_bar.ui")
class PlayerBar(Gtk.Box):
    __gtype_name__ = "ListenmarkPlayerBar"
    position_label = Gtk.Template.Child()
    remaining_label = Gtk.Template.Child()
    scale = Gtk.Template.Child()
    adjustment = Gtk.Template.Child()
    episode_button = Gtk.Template.Child()
    artwork = Gtk.Template.Child()
    title_label = Gtk.Template.Child()
    podcast_label = Gtk.Template.Child()
    back_button = Gtk.Template.Child()
    forward_button = Gtk.Template.Child()
    play_button = Gtk.Template.Child()
    play_stack = Gtk.Template.Child()
    play_icon = Gtk.Template.Child()
    play_spinner = Gtk.Template.Child()
    speed_button = Gtk.Template.Child()
    volume_button = Gtk.Template.Child()
    volume = Gtk.Template.Child()

    def __init__(self, app):
        super().__init__()
        self._app = app
        self._player = player = app.player
        self.volume_button.set_icons(["audio-volume-muted-symbolic", "audio-volume-high-symbolic",
                                      "audio-volume-low-symbolic", "audio-volume-medium-symbolic"])
        app.settings.bind("volume", self.volume, "value", Gio.SettingsBindFlags.DEFAULT)
        menu = Gio.Menu()
        for speed in SPEEDS:
            item = Gio.MenuItem.new(speed_label(speed), None)
            item.set_action_and_target_value("win.speed", GLib.Variant("d", speed))
            menu.append_item(item)
        self.speed_button.set_menu_model(menu)

        self.scale.connect("change-value", self._on_scrub)
        self.episode_button.connect(
            "clicked", lambda _: player.episode and app.window.show_episode(player.episode.id))
        player.connect("episode-changed", lambda _: self._show_episode())
        player.connect("tick", lambda _, position, duration: self._show_time(position, duration))
        player.connect("notify::playing", lambda *_: self._show_state())
        player.connect("notify::buffering", lambda *_: self._show_state())
        for key in ("playback-speed", "skip-back", "skip-forward"):
            app.settings.connect(f"changed::{key}", lambda *_: self._show_settings())
        self._show_settings()
        self._show_state()

    def _show_settings(self):
        settings = self._app.settings
        self.speed_button.set_label(speed_label(settings.get_double("playback-speed")))
        for button, word, key in ((self.back_button, "Back", "skip-back"),
                                  (self.forward_button, "Forward", "skip-forward")):
            button.set_tooltip_text(f"{word} {settings.get_int(key)} Seconds")

    def _show_episode(self):
        episode = self._player.episode
        if episode:
            self.title_label.set_text(episode.title)
            self.podcast_label.set_text(episode.podcast_title)
            set_artwork(self.artwork, self._app, episode.artwork_url)
            self._show_time(self._player.position(), self._player.duration())

    def _show_state(self):
        playing = self._player.playing
        self.play_stack.set_visible_child(
            self.play_spinner if playing and self._player.buffering else self.play_icon)
        self.play_icon.set_from_icon_name(f"media-playback-{'pause' if playing else 'start'}-symbolic")
        self.play_button.set_tooltip_text("Pause" if playing else "Play")

    def _show_time(self, position: float, duration: float):
        self.adjustment.set_upper(max(duration, position, 1))
        self.adjustment.set_value(position)
        self.position_label.set_text(text.clock(position))
        self.remaining_label.set_text("-" + text.clock(duration - position) if duration else "")

    def _on_scrub(self, _scale, _kind, value):
        self._player.seek(value)
        return True
