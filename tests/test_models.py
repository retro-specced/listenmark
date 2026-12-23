"""Downloading Whisper models, from a server that sometimes misbehaves."""

import functools
import hashlib
import http.server
import threading
from types import SimpleNamespace

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Soup", "3.0")
from gi.repository import GLib

from listenmark.core import net
from listenmark.core.net import Http
from listenmark.transcription import engine, models

GOOD = b"a very small model" * 5000


@pytest.fixture
def served(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(net, "RETRY_SECONDS", 0)
    site = tmp_path / "site"
    site.mkdir()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site))
    monkeypatch.setattr(http.server.SimpleHTTPRequestHandler, "log_message", lambda *_: None)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield site, f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()


def model(size=len(GOOD)):
    return models.Model("base.en", "Basic", "", size, hashlib.sha256(GOOD).hexdigest())


def fetch(url, wanted, cancel=False):
    store, loop, answers = models.ModelStore(Http(), url), GLib.MainLoop(), []
    store.connect("finished", lambda _, *answer: (answers.append(answer), loop.quit()))
    timer = GLib.timeout_add_seconds(10, loop.quit)
    store.download(wanted)
    if cancel:
        store.cancel(wanted.name)
    if not answers:
        loop.run()
    GLib.source_remove(timer)
    assert store.progress == {}
    return store, answers[0]


def test_good_model_is_kept(served):
    site, url = served
    (site / "ggml-base.en.bin").write_bytes(GOOD)
    store, (name, path, error) = fetch(url, model())
    assert (name, error) == ("base.en", "") and open(path, "rb").read() == GOOD
    assert [p.name for p in store.folder.iterdir()] == ["ggml-base.en.bin"]


@pytest.mark.parametrize("sent, message", [
    (GOOD[:-1] + b"!", "damaged"), (GOOD[:100], "damaged"), (GOOD + b"more", "larger"), (None, "404")],
    ids=["changed", "cut short", "too long", "missing"])
def test_bad_download_is_thrown_away(served, sent, message):
    site, url = served
    if sent is not None:
        (site / "ggml-base.en.bin").write_bytes(sent)
    store, (_, path, error) = fetch(url, model())
    assert path == "" and message in error and list(store.folder.iterdir()) == []


@pytest.mark.parametrize("ranges", [True, False], ids=["resumes", "starts over"])
def test_lost_connection_is_picked_up(tmp_path, monkeypatch, ranges):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(net, "RETRY_SECONDS", 0)
    asked = []

    class Flaky(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.headers.get("Range"))
            start = int(asked[-1][6:-1]) if asked[-1] and ranges else 0
            self.send_response(206 if start else 200)
            if start:
                self.send_header("Content-Range", f"bytes {start}-{len(GOOD) - 1}/{len(GOOD)}")
            self.send_header("Content-Length", str(len(GOOD) - start))
            self.end_headers()
            # The first two answers break off.
            self.wfile.write(GOOD[start:] if len(asked) > 2 else GOOD[start:start + 30000])

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Flaky)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    store, (_, path, error) = fetch(f"http://127.0.0.1:{server.server_port}/", model())
    server.shutdown()
    assert error == "" and open(path, "rb").read() == GOOD
    assert asked[:2] == [None, "bytes=30000-"] and len(asked) == 3


def test_cancelling_leaves_nothing(served):
    site, url = served
    (site / "ggml-base.en.bin").write_bytes(GOOD)
    store, (_, path, error) = fetch(url, model(), cancel=True)
    assert (path, error) == ("", "") and list(store.folder.iterdir()) == []


def test_needs_enough_space(served, monkeypatch):
    monkeypatch.setattr(models.shutil, "disk_usage", lambda _: SimpleNamespace(free=1000))
    _, (_, path, error) = fetch(served[1], model())
    assert path == "" and "free space" in error


def test_unfinished_files_are_cleared(served):
    folder = models.ModelStore(Http()).folder
    folder.mkdir(parents=True)
    for name in ("ggml-small.bin.new", "ggml-small.bin.new.part", "ggml-small.bin"):
        (folder / name).write_bytes(b"x")
    models.ModelStore(Http())
    assert [p.name for p in folder.iterdir()] == ["ggml-small.bin"]


def test_list_is_sound():
    for entry in models.MODELS:
        assert engine.model_name(entry.file_name) == entry.name and len(entry.sha256) == 64
    assert {models.recommended("A card"), models.recommended("")} <= {m.name for m in models.MODELS}


@pytest.mark.parametrize("line, found", [
    ("ggml_vulkan: 0 = NVIDIA GeForce RTX 3060 (NVIDIA) | uma: 0", "NVIDIA GeForce RTX 3060"),
    ("ggml_vulkan: 0 = llvmpipe (LLVM 19.1.7, 256 bits) (llvmpipe) | uma: 1", ""), ("usage:", "")],
    ids=["card", "software", "none"])
def test_finding_the_graphics_card(tmp_path, line, found):
    whisper = tmp_path / "whisper-cli"
    whisper.write_text(f"#!/bin/sh\necho '{line}' >&2\n")
    whisper.chmod(0o755)
    assert engine.find_gpu(str(whisper)) == found


def test_own_whisper_comes_before_the_bundled_one(tmp_path, monkeypatch):
    monkeypatch.setenv("LISTENMARK_BUNDLED_WHISPER", "/bundle/whisper-cli")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    assert engine.find_whisper() == "/bundle/whisper-cli"
    own = tmp_path / "whisper-cli"
    own.write_text("")
    own.chmod(0o755)
    assert engine.find_whisper() == str(own)
