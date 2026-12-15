"""Podcast artwork, scaled once and cached on disk."""

import hashlib

from gi.repository import Gdk, GdkPixbuf, GLib

from . import background, paths

SIZE = 400
MAX_PIXELS = 64_000_000


class ArtworkCache:
    def __init__(self, http):
        self._http = http
        self._textures: dict[str, Gdk.Texture] = {}
        self._waiting: dict[str, list] = {}

    def load(self, url: str, done):
        """done(texture) now or later. Never called if there is no picture."""
        if not url.startswith(("http://", "https://")):
            return
        if url in self._textures:
            done(self._textures[url])
            return
        if url in self._waiting:
            self._waiting[url].append(done)
            return
        self._waiting[url] = [done]
        path = paths.cache_dir() / "artwork" / (hashlib.sha256(url.encode()).hexdigest() + ".png")

        def ready(texture, error):
            callbacks = self._waiting.pop(url, [])
            if error is None and texture is not None:
                self._textures[url] = texture
                for callback in callbacks:
                    callback(texture)

        def received(_status, body, _headers, error):
            if error or not body:
                self._waiting.pop(url, None)
                return
            background.run(lambda: self._scale(body, path), ready)

        if path.exists():
            background.run(lambda: Gdk.Texture.new_from_filename(str(path)), ready)
        else:
            self._http.get(url, received, limit=20 << 20)

    @staticmethod
    def _scale(body: bytes, path) -> Gdk.Texture:
        loader = GdkPixbuf.PixbufLoader()

        too_big = []

        def prepare(loader, width, height):
            if width * height > MAX_PIXELS:
                too_big.append(True)
            scale = SIZE / max(1, min(width, height))
            if scale < 1:
                loader.set_size(max(1, round(width * scale)), max(1, round(height * scale)))

        loader.connect("size-prepared", prepare)
        # In steps, to stop before a huge picture is unpacked.
        for start in range(0, len(body), 16384):
            loader.write(body[start:start + 16384])
            if too_big:
                break
        try:
            loader.close()
        except GLib.Error:
            if not too_big:
                raise
        if too_big:
            raise ValueError("picture too large")
        paths.ensure(path.parent)
        loader.get_pixbuf().savev(str(path), "png", [], [])
        return Gdk.Texture.new_from_filename(str(path))
