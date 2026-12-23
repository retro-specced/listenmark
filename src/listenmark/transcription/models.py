"""Downloads Whisper models and checks that they arrived intact."""

import hashlib
import os
import shutil
from dataclasses import dataclass

from gi.repository import GObject

from ..core import background, paths
from ..core.net import Http

# A fixed revision, so the files always match the checksums below.
_SOURCE = ("https://huggingface.co/ggerganov/whisper.cpp/resolve/"
           "5359861c739e955e79d9a303bcbc70fb988958b1/")
_SPARE = 500_000_000  # room left on the disk afterwards


@dataclass(frozen=True)
class Model:
    name: str
    title: str
    about: str
    size: int
    sha256: str

    @property
    def file_name(self) -> str:
        return f"ggml-{self.name}.bin"


MODELS = (
    Model("large-v3-turbo", "Large", "Most accurate. Best with a graphics card.", 1624555275,
          "1fc70f774d38eb169993ac391eea357ef47c88757ef72ee5943879b7e8e2bc69"),
    Model("small", "Small", "Less accurate. For computers without a graphics card.", 487601967,
          "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b"),
    Model("base.en", "Basic", "English only, with more mistakes. For slower computers.", 147964211,
          "a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002"),
)


def recommended(gpu: str) -> str:
    return "large-v3-turbo" if gpu else "small"


def size_text(size: int) -> str:
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{round(size / 1e6, -1):.0f} MB"


def _check(path: str, model: Model):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while chunk := file.read(1 << 20):
            digest.update(chunk)
    if digest.hexdigest() != model.sha256:
        raise ValueError("The download was damaged. Please try again.")


class ModelStore(GObject.Object):
    __gsignals__ = {
        "changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "progress": (GObject.SignalFlags.RUN_FIRST, None, (str, float)),
        # Model name, path (empty if it failed), error text (empty if cancelled).
        "finished": (GObject.SignalFlags.RUN_FIRST, None, (str, str, str)),
    }

    def __init__(self, http: Http, source: str = _SOURCE):
        super().__init__()
        self._http = http
        self._source = source
        self._active: dict[str, object] = {}
        self.progress: dict[str, float] = {}
        # Left behind if the app was closed during a download.
        for pattern in ("ggml-*.bin.new", "ggml-*.bin.new.part"):
            for path in self.folder.glob(pattern):
                path.unlink(missing_ok=True)

    @property
    def folder(self):
        return paths.data_dir() / "models"

    def download(self, model: Model):
        if model.name in self.progress:
            return
        folder = paths.ensure(self.folder)
        if shutil.disk_usage(folder).free < model.size + _SPARE:
            self.emit("finished", model.name, "",
                      f"There is not enough free space. This model needs {size_text(model.size)}.")
            return
        final = str(folder / model.file_name)
        # Only a checked file gets the name that the app looks for.
        fresh = final + ".new"
        self.progress[model.name] = 0.0

        def progress(received, _total):
            fraction = min(received / model.size, 1.0)
            if fraction - self.progress[model.name] >= 0.005:
                self.progress[model.name] = fraction
                self.emit("progress", model.name, fraction)

        def downloaded(error):
            self._active.pop(model.name, None)
            if error:
                return self._over(model, "", str(error))
            background.run(lambda: _check(fresh, model), checked)

        def checked(_result, error):
            if error:
                if os.path.exists(fresh):
                    os.unlink(fresh)
                return self._over(model, "", str(error))
            os.replace(fresh, final)
            self._over(model, final, "")

        self._active[model.name] = self._http.download(
            self._source + model.file_name, fresh, progress, downloaded, limit=model.size, retries=20)
        self.emit("changed")

    def _over(self, model: Model, path: str, error: str):
        self.progress.pop(model.name, None)
        self.emit("changed")
        self.emit("finished", model.name, path, error)

    def cancel(self, name: str):
        if name in self._active:
            self._active[name].cancel()
