"""Audio playback."""

import os

from gi.repository import GLib, GObject, Gst

from .models import Episode

SPEEDS = (0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5)
_FLAG_AUDIO, _FLAG_SOFT_VOLUME, _FLAG_BUFFERING = 0x2, 0x10, 0x100


class Player(GObject.Object):
    __gsignals__ = {
        "episode-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "tick": (GObject.SignalFlags.RUN_FIRST, None, (float, float)),
        "seeked": (GObject.SignalFlags.RUN_FIRST, None, (float,)),
        "finished": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        "failed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }
    playing = GObject.Property(type=bool, default=False)
    buffering = GObject.Property(type=bool, default=False)

    def __init__(self, db, settings):
        super().__init__()
        Gst.init(None)
        self._db = db
        self._settings = settings
        self.episode: Episode | None = None
        self._local = False
        self._pending: float | None = None  # where to go once audio is ready
        self._ready = False
        self._saved_at = 0.0
        self._last = 0.0

        self._bin = Gst.ElementFactory.make("playbin3") or Gst.ElementFactory.make("playbin")
        self._bin.set_property("flags", _FLAG_AUDIO | _FLAG_SOFT_VOLUME | _FLAG_BUFFERING)
        # Keeps voices at their natural pitch when the speed changes.
        self._bin.set_property("audio-filter", Gst.ElementFactory.make("scaletempo"))
        if os.environ.get("MARGINALIA_SILENT"):
            sink = Gst.ElementFactory.make("fakesink")
            sink.set_property("sync", True)
            self._bin.set_property("audio-sink", sink)
        settings.bind("volume", self._bin, "volume", 0)
        bus = self._bin.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self._on_message)
        GLib.timeout_add(250, self._tick)

    @property
    def speed(self) -> float:
        return self._settings.get_double("playback-speed")

    def set_speed(self, speed: float):
        position = self.position()
        self._settings.set_double("playback-speed", speed)
        if self._ready:
            self._seek(position)

    # Loading

    def load(self, episode: Episode, *, at: float | None = None, play: bool = True):
        if self.episode and self.episode.id == episode.id and self._ready:
            if at is not None:
                self.seek(at)
            if play:
                self.play()
            return
        self.save_position()
        self.episode = episode
        self._set_source(episode)
        start = episode.position if at is None else at
        if at is None and episode.duration and start > episode.duration - 10:
            start = 0.0
        self._pending = self._last = start
        self.emit("episode-changed")
        self.playing = play
        self._bin.set_state(Gst.State.PLAYING if play else Gst.State.PAUSED)

    def _set_source(self, episode: Episode):
        self._bin.set_state(Gst.State.NULL)
        self._ready = False
        self._local = bool(episode.file_path) and os.path.exists(episode.file_path)
        self._bin.set_property("uri", Gst.filename_to_uri(episode.file_path) if self._local
                               else episode.audio_url)

    def use_download(self, episode: Episode):
        """Swap a stream for the downloaded file, keeping the place."""
        if self.episode and self.episode.id == episode.id and not self._local:
            position, playing = self.position(), self.playing
            self.episode = episode
            self._set_source(episode)
            self._pending = self._last = position
            self._bin.set_state(Gst.State.PLAYING if playing else Gst.State.PAUSED)

    # Transport

    def play(self):
        if self.episode:
            if not self._ready and self._pending is None:
                self._pending = self._last
            self.playing = True
            self._bin.set_state(Gst.State.PLAYING)

    def pause(self):
        if self.episode:
            self.playing = False
            self._bin.set_state(Gst.State.PAUSED)
            self.save_position()

    def toggle(self):
        self.pause() if self.playing else self.play()

    def stop(self):
        self.save_position()
        self._bin.set_state(Gst.State.NULL)
        self._ready = False
        self._pending = None
        self.episode = None
        self.playing = False
        self.emit("episode-changed")

    def position(self) -> float:
        if self._pending is not None or not self._ready:
            return self._last
        ok, value = self._bin.query_position(Gst.Format.TIME)
        if ok:
            self._last = value / Gst.SECOND
        return self._last

    def duration(self) -> float:
        if self._ready:
            ok, value = self._bin.query_duration(Gst.Format.TIME)
            if ok and value > 0:
                return value / Gst.SECOND
        return self.episode.duration if self.episode else 0.0

    def seek(self, seconds: float):
        if not self.episode:
            return
        limit = self.duration()
        seconds = max(0.0, min(seconds, limit - 0.5) if limit else seconds)
        if self._ready:
            self._seek(seconds)
        else:
            self._pending = seconds
        self._last = seconds
        self.emit("seeked", seconds)
        self.emit("tick", seconds, limit)

    def skip(self, seconds: float):
        self.seek(self.position() + seconds)

    def _seek(self, seconds: float):
        # Exact seeking matters for the transcript: the quick kind lands up to
        # seconds away in MP3s with a varying bitrate. Over the network it is
        # too slow, but there is no transcript to follow then either.
        precision = Gst.SeekFlags.ACCURATE if self._local else Gst.SeekFlags.KEY_UNIT
        self._bin.seek(self.speed, Gst.Format.TIME, Gst.SeekFlags.FLUSH | precision,
                       Gst.SeekType.SET, int(seconds * Gst.SECOND),
                       Gst.SeekType.NONE, 0)

    # Housekeeping

    def _on_message(self, _bus, message):
        kind = message.type
        if kind == Gst.MessageType.ASYNC_DONE:
            if not self._ready:
                self._ready = True
                pending, self._pending = self._pending, None
                if pending or self.speed != 1.0:
                    self._seek(pending or 0.0)
        elif kind == Gst.MessageType.BUFFERING:
            percent = message.parse_buffering()
            if not self._local:
                self.buffering = percent < 100
                if self.playing:
                    self._bin.set_state(Gst.State.PAUSED if percent < 100 else Gst.State.PLAYING)
        elif kind == Gst.MessageType.EOS:
            episode, self.playing = self.episode, False
            self._bin.set_state(Gst.State.NULL)
            self._ready = False
            self._pending = None
            self._last = 0.0
            if episode:
                self._db.set_position(episode.id, 0.0, finished=True)
                self.emit("finished", episode.id)
        elif kind == Gst.MessageType.ERROR:
            error, _details = message.parse_error()
            self._bin.set_state(Gst.State.NULL)
            self._ready = False
            self._pending = None
            self.playing = self.buffering = False
            self.emit("failed", error.message)

    def _tick(self):
        if self.episode and self.playing and self._ready:
            position = self.position()
            self.emit("tick", position, self.duration())
            if abs(position - self._saved_at) >= 5:
                self.save_position()
        return GLib.SOURCE_CONTINUE

    def save_position(self):
        if self.episode and self._last > 0:
            self._saved_at = self._last
            self._db.set_position(self.episode.id, self._last)
