"""Runs ffmpeg and whisper-cli for one episode, in a worker thread."""

import os
import re
import shutil
import subprocess
import tempfile
import threading
import wave
from dataclasses import dataclass
from pathlib import Path

from ..core.models import SAFE_INPUT, Sentence
from .loudness import FFMPEG_FILTER, Loudness
from .parser import parse_piece

_MODEL_NAME = re.compile(r"^ggml-(?P<name>.+?)(?:-q\d\w*)?\.bin$")
_DTW_PRESETS = {
    "tiny", "tiny.en", "base", "base.en", "small", "small.en", "medium", "medium.en",
    "large-v1", "large-v2", "large-v3", "large-v3-turbo",
}
_PREFERENCE = ["large-v3-turbo", "large-v3", "medium", "medium.en", "small", "small.en",
               "base", "base.en", "tiny", "tiny.en"]
LANGUAGES = {
    "en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
    "pt": "Portuguese", "nl": "Dutch", "pl": "Polish", "ru": "Russian", "uk": "Ukrainian",
    "tr": "Turkish", "ar": "Arabic", "hi": "Hindi", "id": "Indonesian", "ms": "Malay",
    "tl": "Tagalog", "vi": "Vietnamese", "th": "Thai", "zh": "Chinese", "ja": "Japanese",
    "ko": "Korean", "sv": "Swedish", "da": "Danish", "no": "Norwegian", "fi": "Finnish",
    "cs": "Czech", "ro": "Romanian", "hu": "Hungarian", "el": "Greek", "he": "Hebrew",
}


# Whisper copies the style of what came before. Started cold, it sometimes
# settles into text without capitals or punctuation and never recovers, which
# also means no sentences. One well-written line at the start prevents that.
# It must be in the right language, so there is none when detecting.
_OPENERS = {
    "en": "Hello, and welcome to the show. Today, we have a lot to talk about.",
    "es": "Hola, y bienvenidos al programa. Hoy tenemos mucho de qué hablar.",
    "fr": "Bonjour, et bienvenue dans l'émission. Aujourd'hui, nous avons beaucoup de choses à dire.",
    "de": "Hallo, und willkommen zur Sendung. Heute haben wir viel zu besprechen.",
    "it": "Ciao, e benvenuti al programma. Oggi abbiamo molto di cui parlare.",
    "pt": "Olá, e bem-vindos ao programa. Hoje, temos muito para conversar.",
    "nl": "Hallo, en welkom bij de show. Vandaag hebben we veel te bespreken.",
    "tl": "Magandang araw, at maligayang pagdating sa programa. Ngayon, marami tayong pag-uusapan.",
}


class TranscriptionError(Exception):
    pass


class Cancelled(Exception):
    pass


def find_whisper(configured: str = "") -> str:
    """The whisper-cli to use, or "" if there is none."""
    if configured:
        return configured if os.access(configured, os.X_OK) else ""
    return (shutil.which("whisper-cli")
            or shutil.which("whisper-cli", path=str(Path.home() / ".local/bin"))
            or bundled_whisper())


def bundled_whisper() -> str:
    """The whisper-cli inside the AppImage, or "" in other packages."""
    return os.environ.get("LISTENMARK_BUNDLED_WHISPER", "")


def find_gpu(whisper: str) -> str:
    """The graphics card this whisper-cli can use, or "". Needs no model."""
    # It names the graphics card first, then stops because the model is empty.
    result = subprocess.run([whisper, "-m", os.devnull, "-f", os.devnull], capture_output=True, text=True,
                            errors="replace", timeout=30)
    for name in re.findall(r"^ggml_vulkan: \d+ = (.+?) \(", result.stderr + result.stdout, re.M):
        if "llvmpipe" not in name:  # the processor, posing as a graphics card
            return name
    return ""


def model_name(path: str) -> str:
    match = _MODEL_NAME.match(os.path.basename(path))
    return match["name"] if match else ""


def find_models(whisper: str, extra: Path | None = None) -> list[str]:
    """Usable models near the whisper build, best first."""
    folders = [extra] if extra else []
    if whisper:
        real = Path(whisper).resolve()
        folders += [parent / "models" for parent in list(real.parents)[:4]]
    found = {}
    for folder in folders:
        if folder.is_dir():
            for path in folder.glob("ggml-*.bin"):
                # The whisper.cpp repository ships tiny placeholder models.
                if model_name(path.name) and path.stat().st_size > 10_000_000:
                    if "silero" not in path.name:
                        found.setdefault(path.name, str(path))

    def rank(path):
        name = model_name(path)
        return (_PREFERENCE.index(name) if name in _PREFERENCE else len(_PREFERENCE), path)
    return sorted(found.values(), key=rank)


def resolve_language(setting: str, feed_language: str, model: str) -> str:
    if model_name(model).endswith(".en"):
        return "en"
    if setting == "feed":
        code = re.split(r"[-_]", feed_language.strip().lower())[0]
        code = {"nb": "no", "nn": "no", "fil": "tl", "iw": "he", "in": "id"}.get(code, code)
        return code if code in LANGUAGES else "auto"
    return setting or "auto"


@dataclass
class Device:
    gpu: bool
    name: str


def parse_device(log: str) -> Device:
    backend = re.search(r"whisper_backend_init_gpu: using (\S+) backend", log)
    if not backend:
        return Device(False, "CPU")
    index = re.search(r"(\d+)$", backend[1])
    name = re.search(rf"ggml_vulkan: {index[1] if index else 0} = (.+?) \(", log)
    return Device(True, name[1] if name else backend[1])


def test_device(whisper: str, model: str) -> Device:
    """Transcribe a second of silence and see which device did the work."""
    with tempfile.TemporaryDirectory(prefix="listenmark-") as folder:
        clip = os.path.join(folder, "silence.wav")
        with wave.open(clip, "wb") as out:
            out.setparams((1, 2, 16000, 0, "NONE", ""))
            out.writeframes(bytes(2 * 16000 * 2))
        result = subprocess.run([whisper, "-m", model, "-f", clip], capture_output=True,
                                text=True, errors="replace", timeout=120)
    if result.returncode:
        raise TranscriptionError(_last_lines(result.stderr) or "whisper-cli failed.")
    return parse_device(result.stderr)


def _last_lines(log: str, count: int = 4) -> str:
    lines = [line.strip() for line in log.splitlines()
             if line.strip() and "whisper_print_timings" not in line]
    errors = [line for line in lines if re.search(r"error|fail|unable|not found", line, re.I)]
    return "\n".join((errors or lines)[-count:])


class Transcription:
    """One run over one episode.

    The callbacks are called from the worker thread:
      on_progress(fraction, stage)
      on_piece(index, sentences)
    """

    def __init__(self, whisper: str, model: str, language: str, audio: str, work_dir: Path,
                 pieces_done: int, on_progress, on_piece):
        self._whisper = whisper
        self._model = model
        self._language = language
        self._audio = audio
        self._dir = work_dir
        self._skip = pieces_done
        self._on_progress = on_progress
        self._on_piece = on_piece
        self._cancelled = threading.Event()
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def cancel(self):
        self._cancelled.set()
        with self._lock:
            if self._process and self._process.poll() is None:
                self._process.terminate()

    def run(self) -> Device:
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            self._on_progress(0.0, "Preparing audio")
            loudness = self._prepare()
            starts = [0.0] + loudness.cuts()
            if self._skip >= len(starts):
                return Device(True, "")
            self._split(starts)
            return self._transcribe(starts, loudness)
        finally:
            shutil.rmtree(self._dir, ignore_errors=True)

    def _start(self, command: list[str], **options) -> subprocess.Popen:
        with self._lock:
            if self._cancelled.is_set():
                raise Cancelled
            self._process = subprocess.Popen(command, **options)
            return self._process

    def _prepare(self) -> Loudness:
        process = self._start([
            "ffmpeg", "-nostdin", "-v", "error", "-y", *SAFE_INPUT, "-i", self._audio, "-filter_complex",
            f"[0:a:0]aresample=16000,aformat=channel_layouts=mono,asplit[a][b];[b]{FFMPEG_FILTER}[c]",
            "-map", "[a]", "-c:a", "pcm_s16le", "-f", "wav", str(self._dir / "full.wav"),
            "-map", "[c]", "-c:a", "pcm_s16le", "-f", "s16le", str(self._dir / "loudness.raw"),
        ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace")
        _, errors = process.communicate()
        if self._cancelled.is_set():
            raise Cancelled
        if process.returncode:
            raise TranscriptionError(f"The audio could not be read.\n{_last_lines(errors)}")
        loudness = Loudness.from_bytes((self._dir / "loudness.raw").read_bytes())
        if loudness.duration < 0.5:
            raise TranscriptionError("The episode has no audio in it.")
        return loudness

    def _piece(self, index: int, suffix: str = "") -> Path:
        return self._dir / f"piece-{index:03d}{suffix}"

    def _split(self, starts: list[float]):
        full = self._dir / "full.wav"
        with wave.open(str(full), "rb") as source:
            rate, total = source.getframerate(), source.getnframes()
            edges = [int(s * rate) for s in starts] + [total]
            for index in range(self._skip, len(starts)):
                source.setpos(min(edges[index], total))
                with wave.open(str(self._piece(index, ".wav")), "wb") as out:
                    out.setparams((1, 2, rate, 0, "NONE", ""))
                    out.writeframes(source.readframes(edges[index + 1] - edges[index]))
                if self._cancelled.is_set():
                    raise Cancelled
        full.unlink()

    def _transcribe(self, starts: list[float], loudness: Loudness) -> Device:
        command = [self._whisper, "-m", self._model, "-l", self._language, "-ojf", "-pp"]
        name = model_name(self._model)
        if name in _DTW_PRESETS:
            # DTW timing is silently ignored unless flash attention is off.
            command += ["-dtw", name.replace("-", "."), "-nfa"]
        if self._language in _OPENERS:
            command += ["--prompt", _OPENERS[self._language]]
        pieces = list(range(self._skip, len(starts)))
        for index in pieces:
            command += ["-f", str(self._piece(index, ".wav")), "-of", str(self._piece(index))]

        self._on_progress(self._skip / len(starts), "Loading model")
        process = self._start(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              text=True, errors="replace", bufsize=1)
        log, delivered, current = [], 0, -1
        ends = starts[1:] + [loudness.duration]

        def deliver(upto: int):
            nonlocal delivered
            while delivered < upto:
                index = pieces[delivered]
                path = self._piece(index, ".json")
                if not path.exists():
                    raise TranscriptionError(_last_lines("\n".join(log))
                                             or "whisper-cli produced no transcript.")
                self._on_piece(index, parse_piece(
                    path.read_bytes(), loudness, starts[index], ends[index]))
                delivered += 1

        try:
            for line in process.stderr:
                progress = re.search(r"progress\s*=\s*(\d+)%", line)
                if progress:
                    done = self._skip + max(current, 0) + int(progress[1]) / 100
                    self._on_progress(min(done / len(starts), 1.0), "Transcribing")
                    continue
                log.append(line)
                if "processing '" in line and "samples" in line:
                    # whisper-cli has moved on, so earlier files are complete.
                    current += 1
                    deliver(current)
                    self._on_progress((self._skip + current) / len(starts), "Transcribing")
            process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise
        if self._cancelled.is_set():
            raise Cancelled
        # NVIDIA's Vulkan driver can crash while whisper-cli is exiting, after
        # all the work is done and saved. Only the results matter.
        complete = (any("total time" in line for line in log)
                    and all(self._piece(i, ".json").exists() for i in pieces))
        if process.returncode and not complete:
            raise TranscriptionError(_last_lines("\n".join(log))
                                     or f"whisper-cli stopped with code {process.returncode}.")
        deliver(len(pieces))
        return parse_device("\n".join(log))
