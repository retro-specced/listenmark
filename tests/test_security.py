"""Feeds, pictures and audio come from strangers. These try to misuse them."""

import http.server
import struct
import subprocess
import threading
import zlib

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Soup", "3.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gio, GLib

from listenmark.core import feeds, text
from listenmark.core.artwork import ArtworkCache
from listenmark.core.library import _probe_duration
from listenmark.core.net import Http, HttpError

URL = "https://example.com/feed"


def hostile_feed(secret, encoding):
    return f"""<?xml version="1.0" encoding="{encoding}"?><!DOCTYPE rss [<!ENTITY x SYSTEM "file://{secret}">]>
<rss version="2.0"><channel><title>Show &x;</title>
<image><url>https://example.com/?leak=&x;</url></image>
<item><title>E</title><description>&x;</description>
<enclosure url="https://example.com/a.mp3" type="audio/mpeg"/></item></channel></rss>""".encode(encoding)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "utf-32"])
def test_feed_cannot_read_local_files(tmp_path, encoding, monkeypatch):
    secret = tmp_path / "secret"
    secret.write_text("PRIVATE")
    data = hostile_feed(secret, encoding)
    with pytest.raises(feeds.FeedError, match="unsafe"):
        feeds.parse_feed(data, URL)
    with pytest.raises(feeds.FeedError, match="unsafe"):
        feeds.parse_apart(data, URL)
    parsed = feeds.feedparser.parse(feeds.io.BytesIO(data))
    assert "PRIVATE" not in str(parsed)


def test_feed_address_stays_out_of_the_process_list(monkeypatch):
    seen, run = [], subprocess.run
    monkeypatch.setattr(feeds.subprocess, "run", lambda command, **o: seen.append(command) or run(command, **o))
    with pytest.raises(feeds.FeedError):
        feeds.parse_apart(b"not xml", "https://example.com/feed?token=PRIVATE")
    assert seen and "PRIVATE" not in str(seen)


def test_opml_cannot_read_local_files(tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("https://example.com/PRIVATE")
    data = f'<!DOCTYPE o [<!ENTITY x SYSTEM "file://{secret}">]><opml><outline xmlUrl="a.com/f">&x;</outline></opml>'
    with pytest.raises(feeds.FeedError):
        feeds.read_opml(data.encode())


def test_show_notes_keep_only_web_links():
    markup = text.show_notes_markup(
        '<a href="javascript:x()">a</a><a href="file:///etc/passwd">b</a>'
        '<span size="999999">c</span><script>d</script><a href="https://e.com/?a&quot;>">e</a>')
    assert markup.count("<a ") == 1 and "file:" not in markup and "script" not in markup
    assert "<span" not in markup and "d" not in markup.replace("https://e.com", "")


def test_playlists_are_not_audio(tmp_path):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
                    str(tmp_path / "other.wav")], check=True)
    disguised = tmp_path / "episode.mp3"
    disguised.write_text("ffconcat version 1.0\nfile other.wav\n")
    with pytest.raises(HttpError):
        _probe_duration(str(disguised))
    assert _probe_duration(str(tmp_path / "other.wav")) == pytest.approx(1, abs=0.1)


def test_huge_picture_is_refused(tmp_path):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    packer = zlib.compressobj(9)
    row = bytes(20000 * 3 + 1)
    pixels = b"".join(packer.compress(row) for _ in range(2000)) + packer.flush()
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 20000, 20000, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", pixels) + chunk(b"IEND", b""))
    with pytest.raises(ValueError, match="too large"):
        ArtworkCache._scale(png, tmp_path / "a.png")


def test_endless_answer_is_cut_off():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            try:
                while True:
                    self.wfile.write(bytes(65536))
            except OSError:
                pass

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    loop, answers = GLib.MainLoop(), []

    def done(status, body, _headers, error):
        answers.append((body, str(error)))
        loop.quit()

    Http().get(f"http://127.0.0.1:{server.server_port}", done, limit=1 << 20)
    GLib.timeout_add_seconds(10, loop.quit)
    loop.run()
    server.shutdown()
    assert answers == [(b"", "The server sent far too much data.")]


def test_cancelled_request_stays_silent():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)
    loop, answers, cancellable = GLib.MainLoop(), [], Gio.Cancellable()
    # Nobody serves this port yet, so the request waits until it is cancelled.
    Http().get(f"http://127.0.0.1:{server.server_port}", lambda *a: answers.append(a), cancellable=cancellable)
    GLib.timeout_add(100, lambda: cancellable.cancel() or False)
    GLib.timeout_add(400, loop.quit)
    loop.run()
    server.server_close()
    assert answers == []
