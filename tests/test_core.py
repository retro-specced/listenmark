import sqlite3

import pytest

from listenmark.core import feeds, text
from listenmark.core.db import Database
from listenmark.core.models import Quote, Sentence, Word
from listenmark.notes import document

FEED = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>
<title>Test Show</title><language>en-us</language><link>https://example.com</link>
<description>About &amp; more</description><itunes:author>Someone</itunes:author>
<itunes:image href="https://example.com/art.jpg"/>
<item><title>Second</title><guid>b</guid><pubDate>Tue, 02 Jan 2024 10:00:00 GMT</pubDate>
<itunes:duration>1:02:03</itunes:duration><description>&lt;p&gt;Notes&lt;/p&gt;</description>
<enclosure url="https://example.com/b.mp3" type="audio/mpeg" length="1"/></item>
<item><title>First</title><guid>a</guid><pubDate>Mon, 01 Jan 2024 10:00:00 GMT</pubDate>
<enclosure url="https://example.com/a.mp3" type="audio/mpeg" length="1"/></item>
<item><title>Video</title><guid>v</guid>
<enclosure url="https://example.com/v.mp4" type="video/mp4" length="1"/></item>
<item><title>Bad scheme</title><guid>f</guid>
<enclosure url="file:///etc/passwd" type="audio/mpeg" length="1"/></item>
</channel></rss>"""
URL = "https://example.com/feed"


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "library.db")
    yield database
    database.close()


@pytest.fixture
def show(db):
    return db.save_feed(URL, feeds.parse_feed(FEED, URL))


def test_feed_parsing():
    feed = feeds.parse_feed(FEED, URL)
    assert (feed["title"], feed["author"], feed["language"]) == ("Test Show", "Someone", "en-us")
    assert feed["artwork_url"] == "https://example.com/art.jpg"
    assert [e["title"] for e in feed["episodes"]] == ["Second", "First"]
    assert feed["episodes"][0]["duration"] == 3723


def test_parsing_apart_gives_the_same_answer(tmp_path, monkeypatch):
    # A file here must not be picked up instead of Python's own.
    (tmp_path / "json.py").write_text("raise SystemExit(1)")
    monkeypatch.chdir(tmp_path)
    assert feeds.parse_apart(FEED, URL) == feeds.parse_feed(FEED, URL)
    with pytest.raises(feeds.FeedError, match="does not lead to a podcast"):
        feeds.parse_apart(b"not xml", URL)


@pytest.mark.parametrize("data", [b"", b"<html><body>Hi</body></html>", b"not xml"])
def test_not_a_feed(data):
    with pytest.raises(feeds.FeedError):
        feeds.parse_feed(data, URL)


@pytest.mark.parametrize("typed,expected", [
    ("example.com/feed", "https://example.com/feed"),
    (" feed://example.com/x ", "https://example.com/x"),
    ("feed:https://example.com/x", "https://example.com/x"),
    ("linux podcasts", ""), ("hello", ""), ("file:///etc/passwd", ""),
])
def test_normalize_url(typed, expected):
    assert feeds.normalize_url(typed) == expected


def test_opml_round_trip(db, show):
    written = feeds.write_opml(db.podcasts())
    assert feeds.read_opml(written.encode()) == [URL]
    with pytest.raises(feeds.FeedError):
        feeds.read_opml(b"nope")


def test_refresh_keeps_listening_state(db, show):
    episode = db.episodes(show)[0]
    db.set_position(episode.id, 120, finished=True)
    db.set_file(episode.id, "/tmp/x.mp3", 3600)
    db.save_feed(URL, feeds.parse_feed(FEED, URL))
    again = db.episode(episode.id)
    assert (again.position, again.finished, again.duration) == (120, True, 3600)
    assert len(db.episodes(show)) == 2
    assert [e.title for e in db.recent_episodes()] == ["First"]


def test_episode_artwork_falls_back_to_podcast(db, show):
    assert db.episodes(show)[0].artwork_url == "https://example.com/art.jpg"


def test_migrations_are_recorded_and_newer_files_refused(tmp_path):
    path = tmp_path / "x.db"
    Database(path).close()
    Database(path).close()
    raw = sqlite3.connect(path)
    raw.execute("PRAGMA user_version = 999")
    raw.close()
    with pytest.raises(RuntimeError):
        Database(path)


def test_transcript_pieces_resume_and_paragraphs_continue(db, show):
    episode = db.episodes(show)[0].id
    t = db.begin_transcript(episode, "turbo")
    db.add_piece(t.id, 0, [Sentence([Word("Hi", 0, 1)], 0), Sentence([Word("there.", 1, 2)], 1)])
    resumed = db.begin_transcript(episode, "turbo")
    assert (resumed.id, resumed.pieces_done) == (t.id, 1)
    db.add_piece(t.id, 1, [Sentence([Word("Bye.", 5, 6)], 0)])
    db.finish_transcript(t.id, "GPU")
    assert [(s.text, s.paragraph) for s in db.sentences(episode)] == [
        ("Hi", 0), ("there.", 1), ("Bye.", 2)]
    assert db.episode(episode).transcript_status == "done"
    assert db.begin_transcript(episode, "base").pieces_done == 0
    assert db.sentences(episode) == []


def test_jobs_keep_their_order_and_retry(db, show):
    a, b = (e.id for e in db.episodes(show))
    db.add_job(a)
    db.add_job(b)
    db.set_job(a, "failed", "boom")
    assert [(j.episode_id, j.state, j.error) for j in db.jobs()] == [(a, "failed", "boom"), (b, "queued", "")]
    db.add_job(a)
    assert [j.episode_id for j in db.jobs()] == [b, a]


def doc(*lines):
    return {"blocks": [{"type": "p", "spans": [{"text": t}]} for t in lines]}


def test_note_search_tags_and_cleanup(db, show):
    episode = db.episodes(show)[0].id
    note = db.create_note(episode, [Quote(5, 9, "Café culture matters")])
    db.update_note(note.id, body=doc("Remember this"), tags=["Ideas", "ideas", "food"])
    saved = db.note(note.id)
    assert saved.tags == ["food", "Ideas"]
    assert saved.quotes == [Quote(5, 9, "Café culture matters")]
    for query in ("remem", "cafe", "food", "test show", 'say "café'):
        expected = 0 if query.startswith("say") else 1
        assert len(db.search_notes(query)) == expected, query
    assert len(db.search_notes(tags=["IDEAS", "food"])) == 1
    assert db.search_notes(tags=["other"]) == []
    db.delete_note(note.id)
    assert db.tags() == [] and db.search_notes("cafe") == []


def test_unsubscribing_removes_everything(db, show):
    episode = db.episodes(show)[0].id
    db.create_note(episode, [])
    db.add_job(episode)
    db.delete_podcast(show)
    assert (db.podcasts(), db.jobs(), db.search_notes()) == ([], [], [])


def test_markdown_export():
    rich = {"blocks": [
        {"type": "h1", "spans": [{"text": "Title"}]},
        {"type": "p", "spans": [{"text": "a "}, {"text": "bold ", "bold": True},
                                {"text": "x_y", "link": "https://e.com/a b"}]},
        {"type": "ol", "spans": [{"text": "one"}]}, {"type": "ol", "spans": [{"text": "two"}]},
        {"type": "todo", "done": True, "spans": [{"text": "done"}]}]}
    assert document.to_markdown(rich) == (
        "## Title\n\na **bold** [x\\_y](<https://e.com/a b>)\n\n1. one\n2. two\n\n- [x] done")


def test_show_notes_markup():
    markup = text.show_notes_markup(
        '<p>A &amp; <a href="https://e.com/?a=1&b=2">link</a></p><script>bad()</script>'
        '<a href="javascript:x">no</a><ul><li>one</li></ul>')
    assert markup == 'A &amp; <a href="https://e.com/?a=1&amp;b=2">link</a>\n\nno\n\n• one'


def test_clock():
    assert (text.clock(59), text.clock(3661), text.length(5400)) == ("0:59", "1:01:01", "1 h 30 min")
