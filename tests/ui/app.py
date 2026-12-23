"""Drives the real app from start to finish. Run through run.sh.

Usage: app.py AUDIO_FILE SCREENSHOT_FOLDER
Needs ./run --build-only first, and a working whisper-cli with a model.
"""

import faulthandler
import functools
import http.server
import json
import os
import shutil
import sys
import threading
import time
import traceback
from pathlib import Path

faulthandler.enable()
ROOT = Path(__file__).parents[2]
# Set to an unpacked AppImage, and run with its own Python, to test that instead.
APPDIR = os.environ.get("LISTENMARK_APPDIR")
if APPDIR:
    sys.path.insert(0, f"{APPDIR}/usr/share/listenmark")
    import start
    start.prepare()
else:
    PREFIX = ROOT / "_install"
    os.environ["GSETTINGS_SCHEMA_DIR"] = str(PREFIX / "share/glib-2.0/schemas")
    sys.path.insert(0, str(PREFIX / "share/listenmark"))
    import gi
    for name, version in (("Gtk", "4.0"), ("Adw", "1"), ("Gst", "1.0"), ("Soup", "3.0")):
        gi.require_version(name, version)
from gi.repository import Adw, Gio, GLib, Graphene, Gtk

if not APPDIR:
    Gio.Resource.load(str(PREFIX / "share/listenmark/io.github.retro_specced.Listenmark.gresource"))._register()
from listenmark.application import Application
from listenmark.core import feeds
from listenmark.ui.episode import EpisodePage

AUDIO, SHOTS = Path(sys.argv[1]), Path(sys.argv[2])
SHOTS.mkdir(parents=True, exist_ok=True)


def serve():
    folder = Path(os.environ["XDG_CACHE_HOME"]) / "server"
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy(AUDIO, folder / "long.mp3")
    shutil.copy(AUDIO, folder / "second.mp3")
    (folder / "broken.mp3").write_bytes(b"this is not audio" * 1000)
    shutil.copy(ROOT / "data/icons/io.github.retro_specced.Listenmark.svg", folder / "art.svg")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(folder))
    handler.func.log_message = lambda *_: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    items = "".join(f"""<item><title>{title}</title><guid>{guid}</guid>
        <pubDate>{date}</pubDate><itunes:duration>700</itunes:duration>
        <description>&lt;p&gt;Show notes with a &lt;a href="https://example.com/?a=1&amp;amp;b=2"&gt;link&lt;/a&gt; &amp;amp; more.&lt;/p&gt;&lt;ul&gt;&lt;li&gt;One&lt;/li&gt;&lt;li&gt;Two&lt;/li&gt;&lt;/ul&gt;</description>
        <enclosure url="{base}/{guid}.mp3" type="audio/mpeg" length="1"/></item>"""
        for title, guid, date in (
            ("Racks, Rails and a Very Tiny Titan", "long", "Mon, 14 Dec 2026 10:00:00 GMT"),
            ("A Second Episode &amp;amp; Friends", "second", "Mon, 07 Dec 2026 10:00:00 GMT"),
            ("A Damaged File", "broken", "Mon, 30 Nov 2026 10:00:00 GMT")))
    extra = "".join(f"""<item><title>Older Episode {n}</title><guid>old{n}</guid>
        <pubDate>Mon, 0{1 + n % 9} Jun 2025 10:00:00 GMT</pubDate><itunes:duration>3600</itunes:duration>
        <enclosure url="{base}/old.mp3" type="audio/mpeg"/></item>""" for n in range(60))
    (folder / "feed.xml").write_text(f"""<?xml version="1.0"?><rss version="2.0"
        xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel><title>Homelab Test Show</title>
        <language>en-us</language><itunes:author>Test Network</itunes:author>
        <description>A show used for testing.</description><link>https://example.com</link>
        <itunes:image href="{base}/art.svg"/>{items}{extra}</channel></rss>""")
    (folder / "found.xml").write_text((folder / "feed.xml").read_text().replace("Homelab Test Show", "Found Show"))
    (folder / "search.json").write_text(json.dumps({"results": [
        {"collectionName": "Found & Added", "artistName": "One & Two", "feedUrl": f"{base}/found.xml",
         "artworkUrl600": f"{base}/art.svg"}]}))
    return f"{base}/feed.xml"


def wait(condition, seconds=30, what=""):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError(f"timed out waiting for {what or condition}")
        yield 0.03


def shot(app, name):
    print("   ", name, flush=True)
    yield 0.5
    window = app.window
    width, height = window.get_width(), window.get_height()
    for _ in range(20):
        snapshot = Gtk.Snapshot()
        Gtk.WidgetPaintable(widget=window).snapshot(snapshot, width, height)
        node = snapshot.to_node()
        if node:
            break
        window.queue_draw()
        yield 0.1
    else:
        raise AssertionError(f"nothing to picture: mapped {window.get_mapped()}, size {width}x{height}")
    bounds = Graphene.Rect().init(0, 0, width, height)
    window.get_native().get_renderer().render_texture(node, bounds).save_to_png(str(SHOTS / f"{name}.png"))


def story(app):
    url = serve()
    window, library, queue, player = app.window, app.library, app.queue, app.player
    theme = Gtk.IconTheme.get_for_display(window.get_display())
    missing = [i for i in ICONS if not theme.has_icon(i)]
    assert not missing, f"missing icons: {missing}"
    yield from shot(app, "01-empty")

    # Subscribe
    answer = []
    library.subscribe("http://127.0.0.1:1/none", lambda *a: answer.append(a))
    yield from wait(lambda: answer, what="a refused connection")
    assert answer[0][0] is None and answer[0][1]
    library.subscribe(url, lambda *a: answer.append(a))
    yield from wait(lambda: len(answer) == 2, what="subscribing")
    podcast_id = answer[1][0]
    assert podcast_id and not answer[1][1], answer
    episodes = library.db.episodes(podcast_id)
    first, second, broken = episodes[0], episodes[1], episodes[2]
    yield from shot(app, "02-podcasts")
    window.show_podcast(podcast_id)
    yield from shot(app, "03-podcast")

    # A damaged download is reported, not kept.
    failures = []
    handler = library.connect("download-finished", lambda _, i, e: failures.append((i, e)))
    library.download(broken.id)
    yield from wait(lambda: failures, what="the damaged download")
    assert failures[0][1] and not library.db.episode(broken.id).file_path
    library.disconnect(handler)

    # Stream, with no transcript
    app.play(second.id)
    yield from wait(lambda: player.position() > 1.0, what="streaming")
    player.pause()
    assert second.title == "A Second Episode & Friends"

    # Transcribe: download, then pieces
    page = window.show_episode(first.id)
    yield from shot(app, "04-no-transcript")
    app.transcribe(first.id)
    app.transcribe(second.id)
    assert [j.state for j in library.db.jobs()] == ["running", "queued"]
    yield from wait(lambda: queue.stage == "Transcribing", what="whisper to start")
    yield from shot(app, "05-transcribing")
    window.show_section(3)
    yield from shot(app, "06-queue")
    queue.cancel(second.id)
    page = window.show_episode(first.id)
    yield from wait(lambda: library.db.episode(first.id).transcript_status == "done", 120, "the transcript")
    yield 0.2
    transcript = library.db.transcript(first.id)
    print(f"    transcript: {len(page.pane.view.index.words)} words, model {transcript.model}, on {transcript.device}")
    assert "RTX" in transcript.device or "Vulkan" in transcript.device
    assert page._have_text and not library.db.jobs()
    lengths = [len(s.words) for s in library.db.sentences(first.id)]
    print(f"    {len(lengths)} sentences, {sum(lengths) / len(lengths):.1f} words each on average")
    assert sum(lengths) / len(lengths) < 20
    assert page.pane.view.index.words == [w for s in library.db.sentences(first.id) for w in s.words]

    # Follow the audio
    app.play(first.id, 60.0)
    yield from wait(lambda: player._ready and player.position() > 61, what="playback")
    drift = []
    for _ in range(60):
        yield 0.05
        index, now = page.pane.view.index, player.position()
        shown = index.words[page.pane.view.current_word]
        drift.append(now - shown.start if now < shown.end + 1.5 else 99)
    assert 0 <= min(drift) + 0.06 and max(drift) < 2.5, drift
    yield from shot(app, "07-karaoke")
    # Media keys arrive over D-Bus, from another program.
    def media(*arguments):
        process = Gio.Subprocess.new(
            ["gdbus", "call", "--session", "--dest", "org.mpris.MediaPlayer2.io.github.retro_specced.Listenmark",
             "--object-path", "/org/mpris/MediaPlayer2", "--method", *arguments],
            Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE)
        answer = []
        process.communicate_utf8_async(None, None, lambda p, r: answer.append(p.communicate_utf8_finish(r)[1]))
        yield from wait(lambda: answer, 10, "a D-Bus answer")
        return answer[0]
    yield from media("org.mpris.MediaPlayer2.Player.PlayPause")
    assert not player.playing
    properties = yield from media("org.freedesktop.DBus.Properties.GetAll", "org.mpris.MediaPlayer2.Player")
    assert "'PlaybackStatus': <'Paused'>" in properties and "Tiny Titan" in properties, properties
    yield from media("org.mpris.MediaPlayer2.Player.PlayPause")
    assert player.playing
    for speed in (1.5, 2.0, 1.0):
        player.set_speed(speed)
        yield 0.6
        began, clock = player.position(), time.monotonic()
        yield 1.5
        rate = (player.position() - began) / (time.monotonic() - clock)
        assert abs(rate - speed) < 0.15, (speed, rate)
    for target in (400.0, 33.0, 580.0):
        player.seek(target)
        yield from wait(lambda: player.position() >= target, 5, "seeking")
        assert player.position() - target < 1, (target, player.position())
    player.pause()
    yield 0.2

    # Select and annotate
    view = page.pane.view
    page.pane.pause_following()
    view.press_word("word", 40, 1_000_000)
    view.selection.begin_drag(add=True)
    view.selection.drag(70, 74)
    view._show_selection()
    yield from wait(lambda: True)
    page.pane._scroll_to(40)
    yield 0.6
    yield from shot(app, "08-selection")
    page.pane.note_button.emit("clicked")
    yield 0.3
    editor = page.editor
    assert editor.note and len(editor.note.quotes) == 2
    editor.text.buffer.insert_at_cursor("Why this matters")
    editor.text.toggle_kind("h1")
    editor.text.press_enter()
    editor.text.buffer.insert_at_cursor("A 48U rack is ")
    editor.text.toggle_style("bold")
    editor.text.buffer.insert_at_cursor("far too big")
    editor.text.toggle_style("bold")
    editor.text.buffer.insert_at_cursor(" for my flat.")
    for line in ("Measure the cupboard", "Compare prices"):
        editor.text.press_enter() or editor.text.buffer.insert_at_cursor("\n")
        if editor.text.active_kind() != "todo":
            editor.text.toggle_kind("todo")
        editor.text.buffer.insert_at_cursor(line)
    yield 0.1
    editor.text.toggle_done(2)
    editor._add_tag("#homelab")
    editor._add_tag("to do")
    yield 1.0
    yield from shot(app, "09-note")
    for tag, red in (("quoted", 0.96), ("word", None), ("sung", None)):
        name = "foreground" if tag == "sung" else "background"
        color = view._tags[tag].get_property(f"{name}-rgba")
        assert color.alpha > 0.2 and (red is None or abs(color.red - red) < 0.01), (tag, color.to_string())
    word = view._tags["word"].get_property("background-rgba")
    assert word.red + word.green + word.blue > 0.5, "the current word has no colour"
    saved = library.db.note(editor.note.id)
    assert [b["type"] for b in saved.body["blocks"]] == ["h1", "p", "todo", "todo"], saved.body
    assert saved.body["blocks"][1]["spans"][1] == {"text": "far too big", "bold": True}, saved.body
    assert saved.tags == ["homelab", "to do"]
    note_id = saved.id

    page._show_note_list()
    player.play()
    yield 0.4
    page.note_now()
    yield 0.2
    assert page.editor.note.id != note_id and page.editor.note.quotes[0].text
    player.pause()
    page.editor._add_tag("HOMELAB")
    assert page.editor.note.tags == ["homelab"]
    page._show_note_list()
    yield from shot(app, "10-note-list")
    page.pane.open_find()
    page.pane.find_entry.set_text("rack")
    yield 0.5
    assert page.pane._matches
    page.pane.find_bar.set_search_mode(False)

    # Notes page, search and jump back
    window.show_section(2)
    notes_page = window.navigation.get_visible_page()
    yield from shot(app, "11-notes")
    notes_page.search_entry.set_text("cupboard")
    yield 0.5
    found = notes_page.list.get_row_at_index(0)
    assert found.note.id == note_id and notes_page.list.get_row_at_index(1) is None
    window.show_note(found.note)
    yield 0.8
    page = window.navigation.get_visible_page()
    assert isinstance(page, EpisodePage) and page.editor.note.id == note_id
    page.stack.set_visible_child_name("about")
    yield from shot(app, "12-about")
    page.stack.set_visible_child_name("transcript")

    # Looks
    style = Adw.StyleManager.get_default()
    style.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    player.play()
    page.pane.follow()
    yield 1.5
    yield from shot(app, "13-dark")
    window.set_default_size(400, 780)
    yield 0.6
    page.split.set_show_sidebar(False)
    yield from shot(app, "14-narrow")
    view = page.pane.view
    place = view.get_iter_location(view.get_buffer().get_iter_at_offset(view._word_start[view.current_word]))
    _, y = view.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, place.x, place.y)
    assert 0 <= y < page.pane.scroller.get_height(), "the current word is out of sight after resizing"
    style.set_color_scheme(Adw.ColorScheme.DEFAULT)
    window.set_default_size(1180, 800)
    window.activate_action("win.preferences", None)
    yield from shot(app, "15-preferences")
    rows = {row.model.name: row for row in window.get_visible_dialog()._rows}
    assert rows["large-v3-turbo"]._done.get_visible() and rows["small"]._get.get_visible()
    window.get_visible_dialog().force_close()
    window.activate_action("win.add-podcast", None)
    yield from shot(app, "16-add")

    # Find a podcast by name and add it. Typing on replaces the first search.
    dialog = window.get_visible_dialog()
    asked = []
    search_url, feeds.search_url = feeds.search_url, lambda term: (
        asked.append(term), url.replace("feed.xml", "search.json"))[1]
    dialog.entry.set_text("foun")
    yield from wait(lambda: asked, 5, "the first search")
    dialog.entry.set_text("found")
    yield from wait(lambda: len(asked) == 2 and dialog._stack.get_visible_child() is dialog._results, 10,
                    "search results")
    feeds.search_url = search_url
    row = dialog._list.get_row_at_index(0)
    assert row.get_title() == "Found & Added" and dialog._list.get_row_at_index(1) is None
    buttons = []

    def collect(widget):
        if isinstance(widget, Gtk.Button):
            buttons.append(widget)
        child = widget.get_first_child()
        while child:
            collect(child)
            child = child.get_next_sibling()
    collect(row)
    buttons[0].emit("clicked")
    yield from wait(lambda: buttons[0].get_label() == "Added", 10, "adding the result")
    added = library.db.podcast_by_url(url.replace("feed.xml", "found.xml"))
    assert added and added.title == "Found Show"
    app.unsubscribe(added.id)
    dialog.force_close()
    app.activate_action("shortcuts", None)
    yield from shot(app, "17-shortcuts")
    if window.get_visible_dialog():
        window.get_visible_dialog().force_close()
    else:  # libadwaita before 1.8
        next(w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.ShortcutsWindow)).close()

    # Deleting a download drops the transcript but keeps notes.
    player.stop()
    yield 0.2
    library.delete_download(first.id)
    yield 0.3
    assert library.db.sentences(first.id) == [] and len(library.db.episode_notes(first.id)) == 2
    app.unsubscribe(podcast_id)
    yield 0.3
    assert library.db.podcasts() == [] and not list((Path(os.environ["XDG_DATA_HOME"]) / "listenmark/episodes").iterdir())


ICONS = set()
for path in list((ROOT / "src").rglob("*.py")) + list((ROOT / "src/ui").glob("*.blp")):
    import re
    ICONS |= set(re.findall(r'"([a-z0-9-]+-symbolic)"', path.read_text()))

problems = []


def main():
    app = Application()

    def begin(app):
        run = story(app)

        def step():
            try:
                delay = next(run)
            except StopIteration:
                print("ok   the whole story")
            except BaseException:
                problems.append(traceback.format_exc())
                print('FAIL', problems[-1], flush=True)
                try:
                    for _ in shot(app, "99-failure"):
                        pass
                except Exception:
                    pass
            else:
                GLib.timeout_add(int(delay * 1000), step)
                return GLib.SOURCE_REMOVE
            # Closing a window that shows a dialog only closes the dialog.
            while dialog := app.window.get_visible_dialog():
                dialog.force_close()
            app.window.close()
            GLib.timeout_add(3000, app.quit)
            return GLib.SOURCE_REMOVE
        GLib.timeout_add(300, step)

    hook = sys.excepthook
    sys.excepthook = lambda *a: (problems.append("".join(traceback.format_exception(*a))), hook(*a))
    app.connect_after("activate", begin)
    app.run([])
    sys.exit(bool(problems))


main()
