"""SQLite storage. Used from the main thread only."""

import json
import re
import sqlite3
import time
from pathlib import Path

from ..notes.document import plain_text
from .models import Episode, Job, Note, Podcast, Quote, Sentence, Transcript, Word

# Each entry upgrades the database by one version. Never edit an entry that
# has shipped; append a new one.
MIGRATIONS = [
    """
    CREATE TABLE podcasts (
        id INTEGER PRIMARY KEY,
        feed_url TEXT NOT NULL UNIQUE,
        title TEXT NOT NULL,
        author TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '',
        artwork_url TEXT NOT NULL DEFAULT '',
        site_url TEXT NOT NULL DEFAULT '',
        language TEXT NOT NULL DEFAULT '',
        etag TEXT NOT NULL DEFAULT '',
        last_modified TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE episodes (
        id INTEGER PRIMARY KEY,
        podcast_id INTEGER NOT NULL REFERENCES podcasts(id) ON DELETE CASCADE,
        guid TEXT NOT NULL,
        title TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        audio_url TEXT NOT NULL,
        artwork_url TEXT NOT NULL DEFAULT '',
        published INTEGER NOT NULL DEFAULT 0,
        feed_duration REAL NOT NULL DEFAULT 0,
        file_path TEXT NOT NULL DEFAULT '',
        file_duration REAL NOT NULL DEFAULT 0,
        position REAL NOT NULL DEFAULT 0,
        finished INTEGER NOT NULL DEFAULT 0,
        UNIQUE (podcast_id, guid)
    );
    CREATE INDEX episodes_published ON episodes(published DESC);
    CREATE TABLE transcripts (
        id INTEGER PRIMARY KEY,
        episode_id INTEGER NOT NULL UNIQUE REFERENCES episodes(id) ON DELETE CASCADE,
        status TEXT NOT NULL,
        model TEXT NOT NULL DEFAULT '',
        device TEXT NOT NULL DEFAULT '',
        pieces_done INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE sentences (
        id INTEGER PRIMARY KEY,
        transcript_id INTEGER NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
        piece INTEGER NOT NULL,
        paragraph INTEGER NOT NULL,
        repeats INTEGER NOT NULL DEFAULT 1,
        words TEXT NOT NULL
    );
    CREATE INDEX sentences_transcript ON sentences(transcript_id, id);
    CREATE TABLE jobs (
        episode_id INTEGER PRIMARY KEY REFERENCES episodes(id) ON DELETE CASCADE,
        state TEXT NOT NULL,
        error TEXT NOT NULL DEFAULT '',
        queued REAL NOT NULL
    );
    CREATE TABLE notes (
        id INTEGER PRIMARY KEY,
        episode_id INTEGER NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
        body TEXT NOT NULL,
        created INTEGER NOT NULL,
        updated INTEGER NOT NULL
    );
    CREATE TABLE quotes (
        id INTEGER PRIMARY KEY,
        note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
        start REAL NOT NULL,
        end REAL NOT NULL,
        text TEXT NOT NULL
    );
    CREATE INDEX quotes_note ON quotes(note_id);
    CREATE TABLE tags (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE
    );
    CREATE TABLE note_tags (
        note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
        tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
        PRIMARY KEY (note_id, tag_id)
    );
    CREATE VIRTUAL TABLE notes_fts USING fts5(
        body, quotes, tags, source, tokenize = 'unicode61 remove_diacritics 2'
    );
    CREATE TRIGGER notes_fts_delete AFTER DELETE ON notes BEGIN
        DELETE FROM notes_fts WHERE rowid = old.id;
    END;
    """,
]

_EPISODE_SELECT = """
    SELECT e.*, p.title AS podcast_title,
           COALESCE(NULLIF(e.artwork_url, ''), p.artwork_url) AS artwork,
           COALESCE((SELECT status FROM transcripts t WHERE t.episode_id = e.id), '')
               AS transcript_status,
           (SELECT COUNT(*) FROM notes n WHERE n.episode_id = e.id) AS note_count
    FROM episodes e JOIN podcasts p ON p.id = e.podcast_id
"""


def fts_query(text: str) -> str:
    """Turn what someone typed into a safe prefix query."""
    return " ".join(f'"{term}"*' for term in re.findall(r"\w+", text))


class Database:
    def __init__(self, path: Path | str):
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute("PRAGMA foreign_keys = ON")
        self._migrate()

    def _migrate(self):
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise RuntimeError("This library was made by a newer version of Marginalia.")
        for number in range(version, len(MIGRATIONS)):
            self._db.executescript(
                f"BEGIN; {MIGRATIONS[number]} PRAGMA user_version = {number + 1}; COMMIT;"
            )

    def close(self):
        self._db.close()

    # Podcasts

    @staticmethod
    def _podcast(row) -> Podcast:
        return Podcast(**dict(row))

    def podcasts(self) -> list[Podcast]:
        rows = self._db.execute("SELECT * FROM podcasts ORDER BY title COLLATE NOCASE")
        return [self._podcast(r) for r in rows]

    def podcast(self, podcast_id: int) -> Podcast | None:
        row = self._db.execute("SELECT * FROM podcasts WHERE id = ?", (podcast_id,)).fetchone()
        return self._podcast(row) if row else None

    def podcast_by_url(self, url: str) -> Podcast | None:
        row = self._db.execute("SELECT * FROM podcasts WHERE feed_url = ?", (url,)).fetchone()
        return self._podcast(row) if row else None

    def save_feed(self, feed_url: str, feed: dict) -> int:
        """Insert or update a podcast and its episodes. Keeps listening state."""
        values = {k: feed.get(k) or "" for k in (
            "title", "author", "description", "artwork_url", "site_url",
            "language", "etag", "last_modified")}
        values["feed_url"] = feed_url
        with self._db:
            self._db.execute("""
                INSERT INTO podcasts (feed_url, title, author, description, artwork_url,
                                      site_url, language, etag, last_modified)
                VALUES (:feed_url, :title, :author, :description, :artwork_url,
                        :site_url, :language, :etag, :last_modified)
                ON CONFLICT (feed_url) DO UPDATE SET
                    title = :title, author = :author, description = :description,
                    artwork_url = :artwork_url, site_url = :site_url, language = :language,
                    etag = :etag, last_modified = :last_modified
            """, values)
            podcast_id = self._db.execute(
                "SELECT id FROM podcasts WHERE feed_url = ?", (feed_url,)).fetchone()[0]
            self._db.executemany("""
                INSERT INTO episodes (podcast_id, guid, title, description, audio_url,
                                      artwork_url, published, feed_duration)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (podcast_id, guid) DO UPDATE SET
                    title = excluded.title, description = excluded.description,
                    audio_url = excluded.audio_url, artwork_url = excluded.artwork_url,
                    published = excluded.published, feed_duration = excluded.feed_duration
            """, [(podcast_id, e["guid"], e["title"], e["description"], e["audio_url"],
                   e["artwork_url"], e["published"], e["duration"]) for e in feed["episodes"]])
        return podcast_id

    def delete_podcast(self, podcast_id: int):
        with self._db:
            self._db.execute("DELETE FROM podcasts WHERE id = ?", (podcast_id,))

    # Episodes

    @staticmethod
    def _episode(row) -> Episode:
        values = dict(row)
        values["artwork_url"] = values.pop("artwork")
        values["finished"] = bool(values["finished"])
        return Episode(**values)

    def episode(self, episode_id: int) -> Episode | None:
        row = self._db.execute(_EPISODE_SELECT + "WHERE e.id = ?", (episode_id,)).fetchone()
        return self._episode(row) if row else None

    def episodes(self, podcast_id: int, limit: int = 50, offset: int = 0) -> list[Episode]:
        rows = self._db.execute(
            _EPISODE_SELECT + "WHERE e.podcast_id = ? ORDER BY e.published DESC, e.id LIMIT ? OFFSET ?",
            (podcast_id, limit, offset))
        return [self._episode(r) for r in rows]

    def recent_episodes(self, limit: int = 50, offset: int = 0) -> list[Episode]:
        rows = self._db.execute(
            _EPISODE_SELECT + "WHERE NOT e.finished ORDER BY e.published DESC, e.id LIMIT ? OFFSET ?",
            (limit, offset))
        return [self._episode(r) for r in rows]

    def downloaded_files(self, podcast_id: int) -> list[str]:
        rows = self._db.execute(
            "SELECT file_path FROM episodes WHERE podcast_id = ? AND file_path != ''", (podcast_id,))
        return [r[0] for r in rows]

    def set_position(self, episode_id: int, position: float, finished: bool | None = None):
        with self._db:
            self._db.execute("UPDATE episodes SET position = ? WHERE id = ?", (position, episode_id))
            if finished is not None:
                self._db.execute("UPDATE episodes SET finished = ? WHERE id = ?",
                                 (int(finished), episode_id))

    def set_file(self, episode_id: int, path: str, duration: float = 0.0):
        with self._db:
            self._db.execute("UPDATE episodes SET file_path = ?, file_duration = ? WHERE id = ?",
                             (path, duration, episode_id))

    # Transcripts

    def transcript(self, episode_id: int) -> Transcript | None:
        row = self._db.execute(
            "SELECT * FROM transcripts WHERE episode_id = ?", (episode_id,)).fetchone()
        return Transcript(**dict(row)) if row else None

    def begin_transcript(self, episode_id: int, model: str) -> Transcript:
        """Start a transcript, or carry on with a partial one from the same model."""
        existing = self.transcript(episode_id)
        if existing and existing.status == "partial" and existing.model == model:
            return existing
        with self._db:
            self._db.execute("DELETE FROM transcripts WHERE episode_id = ?", (episode_id,))
            self._db.execute(
                "INSERT INTO transcripts (episode_id, status, model) VALUES (?, 'partial', ?)",
                (episode_id, model))
        return self.transcript(episode_id)

    def add_piece(self, transcript_id: int, piece: int, sentences: list[Sentence]):
        last = self._db.execute(
            "SELECT COALESCE(MAX(paragraph), -1) FROM sentences WHERE transcript_id = ?",
            (transcript_id,)).fetchone()[0]
        with self._db:
            self._db.executemany(
                "INSERT INTO sentences (transcript_id, piece, paragraph, repeats, words) "
                "VALUES (?, ?, ?, ?, ?)",
                [(transcript_id, piece, last + 1 + s.paragraph, s.repeats,
                  json.dumps([[w.text, round(w.start, 3), round(w.end, 3)] for w in s.words],
                             ensure_ascii=False, separators=(",", ":")))
                 for s in sentences])
            self._db.execute("UPDATE transcripts SET pieces_done = ? WHERE id = ?",
                             (piece + 1, transcript_id))

    def finish_transcript(self, transcript_id: int, device: str):
        with self._db:
            self._db.execute("UPDATE transcripts SET status = 'done', device = ? WHERE id = ?",
                             (device, transcript_id))

    def delete_transcript(self, episode_id: int):
        with self._db:
            self._db.execute("DELETE FROM transcripts WHERE episode_id = ?", (episode_id,))

    def sentences(self, episode_id: int) -> list[Sentence]:
        rows = self._db.execute("""
            SELECT s.paragraph, s.repeats, s.words FROM sentences s
            JOIN transcripts t ON t.id = s.transcript_id
            WHERE t.episode_id = ? ORDER BY s.id""", (episode_id,))
        return [Sentence([Word(*w) for w in json.loads(r["words"])], r["paragraph"], r["repeats"])
                for r in rows]

    # Transcription jobs

    def jobs(self) -> list[Job]:
        rows = self._db.execute("""
            SELECT j.episode_id, j.state, j.error, e.title AS episode_title,
                   p.title AS podcast_title
            FROM jobs j JOIN episodes e ON e.id = j.episode_id
            JOIN podcasts p ON p.id = e.podcast_id ORDER BY j.queued""")
        return [Job(**dict(r)) for r in rows]

    def add_job(self, episode_id: int):
        with self._db:
            self._db.execute("""
                INSERT INTO jobs (episode_id, state, queued) VALUES (?, 'queued', ?)
                ON CONFLICT (episode_id) DO UPDATE SET state = 'queued', error = '',
                    queued = excluded.queued""", (episode_id, time.time()))

    def set_job(self, episode_id: int, state: str, error: str = ""):
        with self._db:
            self._db.execute("UPDATE jobs SET state = ?, error = ? WHERE episode_id = ?",
                             (state, error, episode_id))

    def remove_job(self, episode_id: int):
        with self._db:
            self._db.execute("DELETE FROM jobs WHERE episode_id = ?", (episode_id,))

    # Notes

    def create_note(self, episode_id: int, quotes: list[Quote], body: dict | None = None) -> Note:
        now = int(time.time())
        with self._db:
            note_id = self._db.execute(
                "INSERT INTO notes (episode_id, body, created, updated) VALUES (?, ?, ?, ?)",
                (episode_id, json.dumps(body or {"blocks": []}), now, now)).lastrowid
            self._write_quotes(note_id, quotes)
            self._index_note(note_id)
        return self.note(note_id)

    def update_note(self, note_id: int, *, body: dict | None = None,
                    quotes: list[Quote] | None = None, tags: list[str] | None = None):
        with self._db:
            if body is not None:
                self._db.execute("UPDATE notes SET body = ? WHERE id = ?",
                                 (json.dumps(body, ensure_ascii=False), note_id))
            if quotes is not None:
                self._write_quotes(note_id, quotes)
            if tags is not None:
                self._write_tags(note_id, tags)
            self._db.execute("UPDATE notes SET updated = ? WHERE id = ?",
                             (int(time.time()), note_id))
            self._index_note(note_id)

    def _write_quotes(self, note_id: int, quotes: list[Quote]):
        self._db.execute("DELETE FROM quotes WHERE note_id = ?", (note_id,))
        self._db.executemany(
            "INSERT INTO quotes (note_id, start, end, text) VALUES (?, ?, ?, ?)",
            [(note_id, q.start, q.end, q.text) for q in sorted(quotes, key=lambda q: q.start)])

    def _write_tags(self, note_id: int, tags: list[str]):
        self._db.execute("DELETE FROM note_tags WHERE note_id = ?", (note_id,))
        for tag in tags:
            self._db.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (tag,))
            self._db.execute(
                "INSERT OR IGNORE INTO note_tags SELECT ?, id FROM tags WHERE name = ?",
                (note_id, tag))
        self._drop_unused_tags()

    def _drop_unused_tags(self):
        self._db.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM note_tags)")

    def _index_note(self, note_id: int):
        note = self.note(note_id)
        self._db.execute("DELETE FROM notes_fts WHERE rowid = ?", (note_id,))
        self._db.execute(
            "INSERT INTO notes_fts (rowid, body, quotes, tags, source) VALUES (?, ?, ?, ?, ?)",
            (note_id, plain_text(note.body), "\n".join(q.text for q in note.quotes),
             " ".join(note.tags), f"{note.episode_title} {note.podcast_title}"))

    def delete_note(self, note_id: int):
        with self._db:
            self._db.execute("DELETE FROM notes WHERE id = ?", (note_id,))
            self._drop_unused_tags()

    def note(self, note_id: int) -> Note | None:
        found = self._notes("WHERE n.id = ?", (note_id,))
        return found[0] if found else None

    def episode_notes(self, episode_id: int) -> list[Note]:
        notes = self._notes("WHERE n.episode_id = ?", (episode_id,))
        return sorted(notes, key=lambda n: (n.quotes[0].start if n.quotes else 0, n.id))

    def search_notes(self, text: str = "", tags: list[str] = (), oldest_first: bool = False) -> list[Note]:
        where, values = [], []
        query = fts_query(text)
        if query:
            where.append("n.id IN (SELECT rowid FROM notes_fts WHERE notes_fts MATCH ?)")
            values.append(query)
        for tag in tags:
            where.append("n.id IN (SELECT nt.note_id FROM note_tags nt "
                         "JOIN tags t ON t.id = nt.tag_id WHERE t.name = ?)")
            values.append(tag)
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        return self._notes(
            f"{clause} ORDER BY n.created {'ASC' if oldest_first else 'DESC'}, n.id", values)

    def _notes(self, clause: str, values) -> list[Note]:
        rows = self._db.execute(f"""
            SELECT n.*, e.title AS episode_title, p.title AS podcast_title
            FROM notes n JOIN episodes e ON e.id = n.episode_id
            JOIN podcasts p ON p.id = e.podcast_id {clause}""", values).fetchall()
        notes = []
        for row in rows:
            fields = dict(row)
            fields["body"] = json.loads(fields["body"])
            note = Note(**fields)
            note.quotes = [Quote(*q) for q in self._db.execute(
                "SELECT start, end, text FROM quotes WHERE note_id = ? ORDER BY start", (note.id,))]
            note.tags = [t[0] for t in self._db.execute(
                "SELECT t.name FROM tags t JOIN note_tags nt ON nt.tag_id = t.id "
                "WHERE nt.note_id = ? ORDER BY t.name COLLATE NOCASE", (note.id,))]
            notes.append(note)
        return notes

    def tags(self) -> list[tuple[str, int]]:
        rows = self._db.execute("""
            SELECT t.name, COUNT(*) FROM tags t JOIN note_tags nt ON nt.tag_id = t.id
            GROUP BY t.id ORDER BY t.name COLLATE NOCASE""")
        return [(r[0], r[1]) for r in rows]
