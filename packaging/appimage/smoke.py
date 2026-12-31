"""Checks an unpacked AppImage on another system. test.sh runs it with the bundled Python.

Usage: smoke.py APPDIR FOLDER, where the folder has a small model and a speech recording.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

APPDIR, FILES = Path(sys.argv[1]), Path(sys.argv[2])
before = dict(os.environ)
sys.path.insert(0, str(APPDIR / "usr/share/listenmark"))
import start

start.prepare()
from gi.repository import Adw, GdkPixbuf, Gio, GLib, Gst, Gtk
from listenmark.application import Application
from listenmark.core import feeds
from listenmark.core.library import _probe_duration
from listenmark.core.net import Http
from listenmark.transcription import engine

problems = []


def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {name} {detail}", flush=True)
    if not ok:
        problems.append(name)


changed = {k for k in {*before, *os.environ} if before.get(k) != os.environ.get(k)}
check("nothing leaks to other programs", changed <= {"PATH", "LISTENMARK_BUNDLED_WHISPER", "LISTENMARK_SETTINGS_FILE"}, changed or "")
mapped = {line.split()[-1] for line in Path("/proc/self/maps").read_text().splitlines() if ".so" in line}
outside = sorted({Path(p).name.split(".so")[0] for p in mapped if not p.startswith(str(APPDIR))})
check("own Python, GTK and GStreamer", not any(n.startswith(("libgtk", "libgst", "libglib", "libpython")) for n in outside))

formats = [("mp3", "libmp3lame"), ("m4a", "aac"), ("ogg", "libvorbis"), ("opus", "libopus"), ("flac", "flac")]
for kind, _codec in formats:
    path = FILES / f"speech.{kind}"
    player = Gst.ElementFactory.make("playbin3")
    player.set_property("uri", path.as_uri())
    player.set_property("audio-filter", Gst.ElementFactory.make("scaletempo"))
    player.set_property("audio-sink", Gst.ElementFactory.make("fakesink"))
    player.set_state(Gst.State.PLAYING)
    end = player.get_bus().timed_pop_filtered(20 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
    player.set_state(Gst.State.NULL)
    check(f"plays {kind}", end and end.type == Gst.MessageType.EOS and abs(_probe_duration(str(path)) - 11) < 0.5)
check("sound outputs", all(Gst.ElementFactory.find(n) for n in ("pulsesink", "souphttpsrc")))


def fetch(url):
    loop, answers = GLib.MainLoop(), []
    Http().get(url, lambda *a: (answers.append(a), loop.quit()))
    timer = GLib.timeout_add_seconds(20, loop.quit)
    loop.run()
    if answers:
        GLib.source_remove(timer)
    return answers[0] if answers else (0, b"", {}, "no answer")


check("secure connection", fetch("https://github.com/")[0] == 200)
refused = fetch("https://self-signed.badssl.com/")
check("fake certificate refused", refused[0] == 0 and "certificate" in str(refused[3]), refused[3])

feed = b"""<rss version="2.0"><channel><title>Show</title><item><title>One</title>
<enclosure url="https://example.com/a.mp3" type="audio/mpeg"/></item></channel></rss>"""
try:
    check("reads a feed", feeds.parse_apart(feed, "https://example.com/feed")["episodes"][0]["title"] == "One")
except Exception as error:
    check("reads a feed", False, error)

whisper, model = engine.find_whisper(), str(FILES / "ggml-base.en.bin")
check("bundled whisper is found", whisper == engine.bundled_whisper())
gpu, found = engine.find_gpu(whisper), []
device = engine.Transcription(whisper, model, "en", str(FILES / "speech.mp3"), Path(GLib.get_user_cache_dir()) / "work",
                              0, lambda *_: None, lambda _, s: found.extend(s)).run()
check("transcribes", "ask not what your country" in " ".join(s.text for s in found).lower(), f"on {device.name}")
check("graphics card is reported truthfully", bool(gpu) == device.gpu, gpu or "none")

app = Application()


def look():
    window = app.window
    check("window opens", window.get_mapped() and window.get_width() > 300,
          f"{window.get_width()}x{window.get_height()}, {type(window.get_renderer()).__name__}")
    theme = Gtk.IconTheme.get_for_display(window.get_display())
    names = ("list-add-symbolic", "document-edit-symbolic", start.APP_ID)
    files = [theme.lookup_icon(n, None, 32, 1, Gtk.TextDirection.LTR, 0).get_file() for n in names]
    loaded = [f and f.get_path() and GdkPixbuf.Pixbuf.new_from_file(f.get_path()) for f in files]
    check("icons", all(loaded))
    app.settings.set_int("skip-back", 17)
    Gio.Settings.sync()
    app.quit()



def look_safely():
    try:
        look()
    except Exception as error:
        check("window", False, error)
        app.quit()


app.connect_after("activate", lambda _: GLib.timeout_add(1500, look_safely))
app.run([])
kept = Path(os.environ["LISTENMARK_SETTINGS_FILE"])
check("preferences are saved", kept.exists() and "skip-back=17" in kept.read_text())
print("ALL GOOD" if not problems else f"PROBLEMS: {problems}")
sys.exit(bool(problems))
