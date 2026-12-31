"""Podcasts, episodes and downloads: everything that changes the collection."""

import os
import subprocess
import urllib.parse

from gi.repository import GObject

from . import background, feeds, paths
from .db import Database
from .models import Episode, SAFE_INPUT
from .net import Http, HttpError

MAX_DOWNLOADS = 2
_EXTENSIONS = {".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".wav", ".mp4"}


def _probe_duration(path: str) -> float:
    result = subprocess.run(
        ["ffprobe", "-v", "error", *SAFE_INPUT, "-select_streams", "a:0", "-show_entries",
         "format=duration", "-of", "default=nw=1:nk=1", path],
        capture_output=True, text=True, timeout=60)
    try:
        return float(result.stdout.strip())
    except ValueError:
        raise HttpError("The downloaded file is not playable audio.") from None


class Library(GObject.Object):
    __gsignals__ = {
        "podcasts-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # Episode id. Anything about the episode may have changed.
        "episode-changed": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        "download-progress": (GObject.SignalFlags.RUN_FIRST, None, (int, float)),
        "download-finished": (GObject.SignalFlags.RUN_FIRST, None, (int, str)),
        "notes-changed": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
    }

    def __init__(self, db: Database, http: Http):
        super().__init__()
        self.db = db
        self.http = http
        self._waiting: list[int] = []
        self._active: dict[int, object] = {}
        self.progress: dict[int, float] = {}

    # Feeds

    def subscribe(self, url: str, done):
        """done(podcast_id or None, error text or "")"""
        existing = self.db.podcast_by_url(url)
        if existing:
            done(existing.id, "")
            return
        self._fetch(url, {}, done)

    def refresh(self, podcast_id: int, done=lambda podcast_id, error: None):
        podcast = self.db.podcast(podcast_id)
        if not podcast:
            return
        headers = {}
        if podcast.etag:
            headers["If-None-Match"] = podcast.etag
        if podcast.last_modified:
            headers["If-Modified-Since"] = podcast.last_modified
        self._fetch(podcast.feed_url, headers, done)

    def refresh_all(self, done=lambda failures: None):
        podcasts = self.db.podcasts()
        left, failures = [len(podcasts)], []

        def one_done(_podcast_id, error, title=""):
            if error:
                failures.append(title)
            left[0] -= 1
            if left[0] == 0:
                done(failures)

        if not podcasts:
            done([])
        for podcast in podcasts:
            self.refresh(podcast.id, lambda i, e, t=podcast.title: one_done(i, e, t))

    def _fetch(self, url: str, headers: dict, done):
        def received(status, body, found, error):
            if error:
                return done(None, str(error))
            if status == 304:
                podcast = self.db.podcast_by_url(url)
                return done(podcast.id if podcast else None, "")
            background.run(lambda: feeds.parse_apart(body, url),
                           lambda feed, problem: parsed(feed, problem, found))

        def parsed(feed, error, found):
            if error:
                message = str(error) if isinstance(error, feeds.FeedError) else "The feed could not be read."
                return done(None, message)
            feed["etag"] = found.get("ETag", "")
            feed["last_modified"] = found.get("Last-Modified", "")
            podcast_id = self.db.save_feed(url, feed)
            self.emit("podcasts-changed")
            done(podcast_id, "")

        self.http.get(url, received, headers, feeds.MAX_FEED_BYTES)

    def unsubscribe(self, podcast_id: int):
        for episode_id in list(self.progress):
            episode = self.db.episode(episode_id)
            if episode and episode.podcast_id == podcast_id:
                self.cancel_download(episode_id)
        for path in self.db.downloaded_files(podcast_id):
            self._delete_file(path)
        self.db.delete_podcast(podcast_id)
        self.emit("podcasts-changed")
        self.emit("notes-changed", 0)

    # Downloads

    def is_downloaded(self, episode: Episode) -> bool:
        return bool(episode.file_path) and os.path.exists(episode.file_path)

    def download(self, episode_id: int):
        episode = self.db.episode(episode_id)
        if not episode or episode_id in self.progress:
            return
        if self.is_downloaded(episode):
            self.emit("download-finished", episode_id, "")
            return
        self.progress[episode_id] = 0.0
        self._waiting.append(episode_id)
        self.emit("episode-changed", episode_id)
        self._start_downloads()

    def _start_downloads(self):
        while self._waiting and len(self._active) < MAX_DOWNLOADS:
            episode_id = self._waiting.pop(0)
            episode = self.db.episode(episode_id)
            if not episode:
                self.progress.pop(episode_id, None)
                continue
            extension = os.path.splitext(urllib.parse.urlsplit(episode.audio_url).path)[1].lower()
            if extension not in _EXTENSIONS:
                extension = ".mp3"
            folder = paths.ensure(paths.data_dir() / "episodes")
            path = str(folder / f"{episode_id}{extension}")

            def progress(received, total, episode_id=episode_id):
                fraction = received / total if total else 0.0
                # Skip tiny steps so the interface is not flooded.
                if fraction - self.progress.get(episode_id, 0) >= 0.01:
                    self.progress[episode_id] = fraction
                    self.emit("download-progress", episode_id, fraction)

            def done(error, episode_id=episode_id, path=path):
                if error:
                    return self._download_over(episode_id, str(error))
                background.run(lambda: _probe_duration(path),
                               lambda seconds, problem: probed(episode_id, path, seconds, problem))

            def probed(episode_id, path, seconds, problem):
                if problem:
                    self._delete_file(path)
                    return self._download_over(episode_id, str(problem))
                self.db.set_file(episode_id, path, seconds)
                self._download_over(episode_id, None)

            self._active[episode_id] = self.http.download(episode.audio_url, path, progress, done)

    def _download_over(self, episode_id: int, error: str | None):
        self._active.pop(episode_id, None)
        self.progress.pop(episode_id, None)
        self.emit("episode-changed", episode_id)
        # An empty error text means the person cancelled it.
        self.emit("download-finished", episode_id,
                  "" if error is None else (error or "cancelled"))
        self._start_downloads()

    def cancel_download(self, episode_id: int):
        if episode_id in self._waiting:
            self._waiting.remove(episode_id)
            self._download_over(episode_id, "")
        elif episode_id in self._active:
            self._active[episode_id].cancel()

    def delete_download(self, episode_id: int):
        episode = self.db.episode(episode_id)
        if episode and episode.file_path:
            self._delete_file(episode.file_path)
            self.db.set_file(episode_id, "")
            # Another download may carry different ads, so its times would not match.
            self.db.delete_transcript(episode_id)
            self.emit("episode-changed", episode_id)

    @staticmethod
    def _delete_file(path: str):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass

    def set_finished(self, episode_id: int, finished: bool):
        self.db.set_position(episode_id, 0.0, finished)
        self.emit("episode-changed", episode_id)

    def notes_changed(self, episode_id: int):
        self.emit("notes-changed", episode_id)

