"""Plain records passed between the database and the interface."""

from dataclasses import dataclass, field

# For ffmpeg and ffprobe: plain audio containers only. Others, such as playlists,
# can point to other files.
SAFE_INPUT = ["-protocol_whitelist", "file", "-format_whitelist",
              "mp3,aac,mov,ogg,flac,wav,w64,aiff,caf,matroska,mpegts,asf,amr,ac3,eac3"]


@dataclass
class Podcast:
    id: int
    feed_url: str
    title: str
    author: str = ""
    description: str = ""
    artwork_url: str = ""
    site_url: str = ""
    language: str = ""
    etag: str = ""
    last_modified: str = ""


@dataclass
class Episode:
    id: int
    podcast_id: int
    guid: str
    title: str
    description: str = ""
    audio_url: str = ""
    artwork_url: str = ""
    published: int = 0
    feed_duration: float = 0.0
    file_path: str = ""
    file_duration: float = 0.0
    position: float = 0.0
    finished: bool = False
    podcast_title: str = ""
    transcript_status: str = ""
    note_count: int = 0

    @property
    def duration(self) -> float:
        # The feed's figure is often wrong (ads are inserted per download),
        # so the downloaded file wins whenever there is one.
        return self.file_duration or self.feed_duration


@dataclass
class Word:
    text: str
    start: float
    end: float


@dataclass
class Sentence:
    words: list[Word]
    paragraph: int = 0
    repeats: int = 1

    @property
    def start(self) -> float:
        return self.words[0].start

    @property
    def end(self) -> float:
        return self.words[-1].end

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


@dataclass
class Transcript:
    id: int
    episode_id: int
    status: str  # "partial" or "done"
    model: str = ""
    device: str = ""
    pieces_done: int = 0


@dataclass
class Job:
    episode_id: int
    state: str  # "queued", "running" or "failed"
    error: str = ""
    episode_title: str = ""
    podcast_title: str = ""


@dataclass
class Quote:
    start: float
    end: float
    text: str


@dataclass
class Note:
    id: int
    episode_id: int
    body: dict
    quotes: list[Quote] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    created: int = 0
    updated: int = 0
    episode_title: str = ""
    podcast_title: str = ""
