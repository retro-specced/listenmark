"""Transcribes queued episodes one at a time."""

import os
import threading

from gi.repository import GLib, GObject

from ..core import paths
from . import engine


class TranscriptionQueue(GObject.Object):
    __gsignals__ = {
        "changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "progress": (GObject.SignalFlags.RUN_FIRST, None, (int, float, str)),
        # Episode id, list of new sentences.
        "piece-ready": (GObject.SignalFlags.RUN_FIRST, None, (int, object)),
        # Episode id, error text (empty if it worked).
        "finished": (GObject.SignalFlags.RUN_FIRST, None, (int, str)),
        "cpu-fallback": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, library, settings):
        super().__init__()
        self._library = library
        self._db = library.db
        self._settings = settings
        self.current: int | None = None
        self.fraction = 0.0
        self.stage = ""
        self._run: engine.Transcription | None = None
        self._thread: threading.Thread | None = None
        self._stopping = False
        library.connect("download-finished", self._on_download_finished)
        library.connect("download-progress", self._on_download_progress)

    def whisper(self) -> str:
        return engine.find_whisper(self._settings.get_string("whisper-path"))

    def models(self) -> list[str]:
        return engine.find_models(self.whisper(), paths.data_dir() / "models")

    def model(self) -> str:
        chosen = self._settings.get_string("whisper-model")
        if chosen and os.path.exists(chosen):
            return chosen
        models = self.models()
        return models[0] if models else ""

    def problem(self) -> str:
        """Why transcription cannot run, or "" if it can."""
        if not self.whisper():
            return "whisper-cli was not found. Install whisper.cpp, or set its location in Preferences."
        if not self.model():
            folder = str(paths.data_dir() / "models").replace(os.path.expanduser("~"), "~", 1)
            return f"No Whisper model was found. Put a ggml model file in {folder}"
        return ""

    def job(self, episode_id: int):
        return next((j for j in self._db.jobs() if j.episode_id == episode_id), None)

    def add(self, episode_id: int):
        job = self.job(episode_id)
        if job is None or job.state == "failed":
            self._db.add_job(episode_id)
            self.emit("changed")
            self.start_next()

    def cancel(self, episode_id: int):
        if episode_id == self.current:
            if self._run:
                self._run.cancel()
                return  # _finished cleans up
            self.current = None
            self._library.cancel_download(episode_id)
        self._db.remove_job(episode_id)
        transcript = self._db.transcript(episode_id)
        if transcript and transcript.status == "partial":
            self._db.delete_transcript(episode_id)
        self._library.emit("episode-changed", episode_id)
        self.emit("changed")
        self.start_next()

    def resume(self):
        """Pick up what was unfinished when the app was last closed."""
        for job in self._db.jobs():
            if job.state == "running":
                self._db.set_job(job.episode_id, "queued")
        self.start_next()

    def shut_down(self):
        self._stopping = True
        if self._run:
            self._run.cancel()
        if self._thread:
            self._thread.join(timeout=5)

    def start_next(self):
        if self.current is not None or self._stopping:
            return
        job = next((j for j in self._db.jobs() if j.state == "queued"), None)
        if job is None:
            return
        self.current = job.episode_id
        self.fraction = 0.0
        self._db.set_job(job.episode_id, "running")
        self.emit("changed")
        if self._library.is_downloaded(self._db.episode(job.episode_id)):
            self._transcribe(job.episode_id)
        else:
            self._set_progress(job.episode_id, 0.0, "Downloading")
            self._library.download(job.episode_id)

    def _on_download_progress(self, _library, episode_id, fraction):
        if episode_id == self.current and self._run is None:
            self._set_progress(episode_id, fraction, "Downloading")

    def _on_download_finished(self, _library, episode_id, error):
        if episode_id != self.current or self._run is not None:
            return
        if error == "cancelled":
            self.cancel(episode_id)
        elif error:
            self._finished(episode_id, None, error)
        else:
            self._transcribe(episode_id)

    def _set_progress(self, episode_id, fraction, stage):
        self.fraction, self.stage = fraction, stage
        self.emit("progress", episode_id, fraction, stage)
        return GLib.SOURCE_REMOVE

    def _transcribe(self, episode_id: int):
        problem = self.problem()
        if problem:
            return self._finished(episode_id, None, problem)
        episode = self._db.episode(episode_id)
        podcast = self._db.podcast(episode.podcast_id)
        model = self.model()
        transcript = self._db.begin_transcript(episode_id, engine.model_name(model) or model)
        self._library.emit("episode-changed", episode_id)

        def store(index, sentences):
            self._db.add_piece(transcript.id, index, sentences)
            self.emit("piece-ready", episode_id, sentences)
            return GLib.SOURCE_REMOVE

        run = engine.Transcription(
            self.whisper(), model,
            engine.resolve_language(self._settings.get_string("whisper-language"),
                                    podcast.language, model),
            episode.file_path, paths.cache_dir() / "transcription" / str(episode_id),
            transcript.pieces_done,
            lambda fraction, stage: GLib.idle_add(self._set_progress, episode_id, fraction, stage),
            lambda index, sentences: GLib.idle_add(store, index, sentences))
        self._run = run

        def work():
            device, error = None, ""
            try:
                device = run.run()
            except engine.Cancelled:
                error = "cancelled"
            except Exception as caught:
                error = str(caught) or type(caught).__name__
            GLib.idle_add(self._finished, episode_id, device, error, transcript.id)

        self._thread = threading.Thread(target=work, daemon=True)
        self._thread.start()

    def _finished(self, episode_id, device, error, transcript_id=None):
        self._run = self._thread = None
        self.current = None
        if self._stopping:
            return GLib.SOURCE_REMOVE
        if error == "cancelled":
            self.cancel(episode_id)
            return GLib.SOURCE_REMOVE
        if error:
            self._db.set_job(episode_id, "failed", error)
        else:
            self._db.finish_transcript(transcript_id, device.name)
            self._db.remove_job(episode_id)
        self._library.emit("episode-changed", episode_id)
        self.emit("finished", episode_id, error)
        self.emit("changed")
        if device and not device.gpu:
            self.emit("cpu-fallback")
        self.start_next()
        return GLib.SOURCE_REMOVE
