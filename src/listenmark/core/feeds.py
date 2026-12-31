"""Reading podcast feeds, OPML files, and Apple's podcast directory."""

import calendar
import html
import io
import json
import subprocess
import sys
import threading
import urllib.parse
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

import feedparser
import feedparser.api

# Always use Python's own XML reader, whatever else is installed.
feedparser.api.PREFERRED_XML_PARSERS = []

# No real feed comes near these. They keep a hostile one from freezing the app.
MAX_FEED_BYTES = 64 << 20
_MAX_TITLE, _MAX_NOTES = 1000, 100_000

# Enough to refresh quickly without taking over the computer.
_helpers = threading.Semaphore(4)
_HELPER_SECONDS = 300
_HELPER = "import sys; sys.path[:] = sys.argv[1:]; from listenmark.core import feeds; feeds.help_parse()"


class FeedError(Exception):
    pass


def parse_duration(text: str | None) -> float:
    """Accepts 5400, 90:00 and 1:30:00."""
    try:
        seconds = 0.0
        for part in (text or "").strip().split(":"):
            seconds = seconds * 60 + float(part)
        return seconds if 0 <= seconds < 1e6 else 0.0
    except ValueError:
        return 0.0


def _plain(text: str | None) -> str:
    """Titles often arrive escaped twice."""
    return " ".join(html.unescape((text or "")[:_MAX_TITLE]).split())


def _image(entry) -> str:
    image = entry.get("image")
    return (image.get("href") or "") if image else ""


def parse_apart(data: bytes, url: str) -> dict:
    """parse_feed in a process of its own. Call it from a worker thread.

    Python runs one thread at a time, so parsing many feeds in threads alone
    leaves the interface waiting for its turn.
    """
    with _helpers:
        # Isolated, so nothing is loaded from the current folder. It gets the same
        # places to import from as this process, which differ between packages.
        # The address may hold a private key, and other users can see arguments.
        result = subprocess.run([sys.executable, "-I", "-c", _HELPER, *sys.path],
                                input=json.dumps(url).encode() + b"\n" + data,
                                capture_output=True, check=True, timeout=_HELPER_SECONDS)
    answer = json.loads(result.stdout)
    if "error" in answer:
        raise FeedError(answer["error"])
    return answer["feed"]


def help_parse():
    """The other end of parse_apart: an address and a feed come in, JSON goes out."""
    url = json.loads(sys.stdin.buffer.readline())
    try:
        answer = {"feed": parse_feed(sys.stdin.buffer.read(), url)}
    except FeedError as error:
        answer = {"error": str(error)}
    json.dump(answer, sys.stdout)


def parse_feed(data: bytes, url: str) -> dict:
    """Slow for big feeds, so the app goes through parse_apart."""
    # Feeds have no use for entities of their own. Without the zero bytes, this
    # also finds them in UTF-16 and UTF-32.
    if b"<!ENTITY" in data.replace(b"\0", b""):
        raise FeedError("This feed was blocked because it contains unsafe content.")
    parsed = feedparser.parse(io.BytesIO(data), response_headers={"content-location": url})
    feed = parsed.feed
    episodes, seen = [], set()
    for entry in parsed.entries:
        audio = next((link for link in entry.get("enclosures", [])
                      if link.get("href") and (link.get("type", "").startswith("audio")
                                               or not link.get("type"))), None)
        if audio is None or not audio["href"].startswith(("http://", "https://")):
            continue
        guid = entry.get("id") or audio["href"]
        if guid in seen:
            continue
        seen.add(guid)
        when = entry.get("published_parsed") or entry.get("updated_parsed")
        content = entry.get("content")
        episodes.append({
            "guid": guid,
            "title": _plain(entry.get("title")) or "Untitled episode",
            "description": ((content[0].get("value") if content else "") or entry.get("summary", ""))[:_MAX_NOTES],
            "audio_url": audio["href"],
            "artwork_url": _image(entry),
            "published": calendar.timegm(when) if when else 0,
            "duration": parse_duration(entry.get("itunes_duration")),
        })
    if not feed.get("title") and not episodes:
        raise FeedError("This address does not lead to a podcast feed.")
    if not episodes:
        raise FeedError("This feed has no audio episodes.")
    return {
        "title": _plain(feed.get("title")) or url,
        "author": _plain(feed.get("author")),
        "description": (feed.get("summary") or feed.get("subtitle", ""))[:_MAX_NOTES],
        "artwork_url": _image(feed),
        "site_url": feed.get("link", ""),
        "language": feed.get("language", ""),
        "episodes": episodes,
    }


def normalize_url(text: str) -> str:
    """Clean up a typed feed address. Returns "" if it is not one."""
    text = text.strip()
    for scheme in ("feed:", "itpc:", "podcast:", "pcast:"):
        if text.lower().startswith(scheme):
            rest = text[len(scheme):]
            text = "https:" + rest if rest.startswith("//") else rest
    if "://" not in text:
        if " " in text or "." not in text:
            return ""
        text = "https://" + text
    parts = urllib.parse.urlsplit(text)
    return text if parts.scheme in ("http", "https") and parts.netloc else ""


def search_url(term: str) -> str:
    return "https://itunes.apple.com/search?" + urllib.parse.urlencode(
        {"media": "podcast", "limit": 30, "term": term})


def parse_search(data: bytes) -> list[dict]:
    return [{"title": r.get("collectionName", ""), "author": r.get("artistName", ""),
             "feed_url": r["feedUrl"], "artwork_url": r.get("artworkUrl600", "")}
            for r in json.loads(data).get("results", []) if r.get("feedUrl")]


def read_opml(data: bytes) -> list[str]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as error:
        raise FeedError("This file is not a valid OPML file.") from error
    urls = []
    for node in root.iter("outline"):
        url = normalize_url(node.get("xmlUrl") or node.get("xmlurl") or "")
        if url and url not in urls:
            urls.append(url)
    return urls


def write_opml(podcasts) -> str:
    rows = "\n".join(
        f"    <outline type=\"rss\" text={quoteattr(p.title)} xmlUrl={quoteattr(p.feed_url)}/>"
        for p in podcasts)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<opml version="2.0">\n'
            f"  <head><title>Listenmark podcasts</title></head>\n  <body>\n{rows}\n  </body>\n</opml>\n")
