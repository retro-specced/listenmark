"""Media keys and the desktop's media controls, over D-Bus (MPRIS)."""

from gi.repository import Gio, GLib

from .. import APP_ID

_XML = """
<node><interface name="org.mpris.MediaPlayer2">
  <method name="Raise"/><method name="Quit"/>
  <property name="CanQuit" type="b" access="read"/><property name="CanRaise" type="b" access="read"/>
  <property name="HasTrackList" type="b" access="read"/><property name="Identity" type="s" access="read"/>
  <property name="DesktopEntry" type="s" access="read"/>
  <property name="SupportedUriSchemes" type="as" access="read"/>
  <property name="SupportedMimeTypes" type="as" access="read"/>
</interface><interface name="org.mpris.MediaPlayer2.Player">
  <method name="Next"/><method name="Previous"/><method name="Pause"/><method name="PlayPause"/>
  <method name="Stop"/><method name="Play"/>
  <method name="Seek"><arg name="Offset" type="x" direction="in"/></method>
  <method name="SetPosition"><arg name="TrackId" type="o" direction="in"/>
    <arg name="Position" type="x" direction="in"/></method>
  <method name="OpenUri"><arg name="Uri" type="s" direction="in"/></method>
  <signal name="Seeked"><arg name="Position" type="x"/></signal>
  <property name="PlaybackStatus" type="s" access="read"/>
  <property name="Rate" type="d" access="readwrite"/>
  <property name="Metadata" type="a{sv}" access="read"/>
  <property name="Volume" type="d" access="readwrite"/>
  <property name="Position" type="x" access="read"/>
  <property name="MinimumRate" type="d" access="read"/><property name="MaximumRate" type="d" access="read"/>
  <property name="CanGoNext" type="b" access="read"/><property name="CanGoPrevious" type="b" access="read"/>
  <property name="CanPlay" type="b" access="read"/><property name="CanPause" type="b" access="read"/>
  <property name="CanSeek" type="b" access="read"/><property name="CanControl" type="b" access="read"/>
</interface></node>
"""
_PATH = "/org/mpris/MediaPlayer2"
_PLAYER = "org.mpris.MediaPlayer2.Player"


class Mpris:
    def __init__(self, app, player, settings):
        self._app = app
        self._player = player
        self._settings = settings
        self._bus = app.get_dbus_connection()
        if not self._bus:
            return
        for interface in Gio.DBusNodeInfo.new_for_xml(_XML).interfaces:
            self._bus.register_object(_PATH, interface, self._call, self._get, self._set)
        Gio.bus_own_name_on_connection(self._bus, f"org.mpris.MediaPlayer2.{APP_ID}",
                                       Gio.BusNameOwnerFlags.NONE, None, None)
        player.connect("notify::playing", lambda *_: self._changed("PlaybackStatus"))
        player.connect("episode-changed", lambda *_: self._changed(
            "Metadata", "PlaybackStatus", "CanPlay", "CanPause", "CanSeek"))
        player.connect("seeked", lambda _p, position: self._bus.emit_signal(
            None, _PATH, _PLAYER, "Seeked", GLib.Variant("(x)", (int(position * 1e6),))))
        settings.connect("changed::playback-speed", lambda *_: self._changed("Rate"))
        settings.connect("changed::volume", lambda *_: self._changed("Volume"))

    def _changed(self, *names):
        self._bus.emit_signal(None, _PATH, "org.freedesktop.DBus.Properties", "PropertiesChanged",
                              GLib.Variant("(sa{sv}as)", (_PLAYER, {n: self._value(n) for n in names}, [])))

    def _call(self, _bus, _sender, _path, _interface, method, args, invocation):
        player, values = self._player, args.unpack()
        if method == "Raise":
            self._app.activate()
        elif method == "Quit":
            self._app.quit()
        elif method == "PlayPause":
            player.toggle()
        elif method == "Play":
            player.play()
        elif method in ("Pause", "Stop"):
            player.pause()
        elif method == "Next":
            player.skip(self._settings.get_int("skip-forward"))
        elif method == "Previous":
            player.skip(-self._settings.get_int("skip-back"))
        elif method == "Seek":
            player.skip(values[0] / 1e6)
        elif method == "SetPosition" and values[0] == self._track():
            player.seek(values[1] / 1e6)
        invocation.return_value(None)

    def _get(self, _bus, _sender, _path, _interface, name):
        return self._value(name)

    def _set(self, _bus, _sender, _path, _interface, name, value):
        if name == "Rate":
            self._player.set_speed(max(0.5, min(3.0, value.unpack())))
        elif name == "Volume":
            self._settings.set_double("volume", max(0.0, min(1.0, value.unpack())))
        return True

    def _track(self) -> str:
        episode = self._player.episode
        return f"/io/github/retro_specced/Listenmark/episode/{episode.id}" if episode else "/org/mpris/MediaPlayer2/TrackList/NoTrack"

    def _value(self, name):
        player, episode = self._player, self._player.episode
        if name == "Metadata":
            fields = {"mpris:trackid": GLib.Variant("o", self._track())}
            if episode:
                fields["xesam:title"] = GLib.Variant("s", episode.title)
                fields["xesam:artist"] = GLib.Variant("as", [episode.podcast_title])
                fields["xesam:album"] = GLib.Variant("s", episode.podcast_title)
                fields["mpris:length"] = GLib.Variant("x", int(player.duration() * 1e6))
                if episode.artwork_url:
                    fields["mpris:artUrl"] = GLib.Variant("s", episode.artwork_url)
            return GLib.Variant("a{sv}", fields)
        status = "Stopped" if not episode else "Playing" if player.playing else "Paused"
        loaded = episode is not None
        return GLib.Variant(*{
            "CanQuit": ("b", True), "CanRaise": ("b", True), "HasTrackList": ("b", False),
            "Identity": ("s", "Listenmark"), "DesktopEntry": ("s", APP_ID),
            "SupportedUriSchemes": ("as", []), "SupportedMimeTypes": ("as", []),
            "PlaybackStatus": ("s", status), "Rate": ("d", player.speed),
            "Volume": ("d", self._settings.get_double("volume")),
            "Position": ("x", int(player.position() * 1e6)),
            "MinimumRate": ("d", 0.5), "MaximumRate": ("d", 3.0),
            "CanGoNext": ("b", loaded), "CanGoPrevious": ("b", loaded), "CanPlay": ("b", loaded),
            "CanPause": ("b", loaded), "CanSeek": ("b", loaded), "CanControl": ("b", True),
        }[name])
