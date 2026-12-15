"""Small formatting helpers for the interface."""

import datetime
import html
import re
from html.parser import HTMLParser


def clock(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, minutes, secs = total // 3600, total // 60 % 60, total % 60
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def length(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{max(1, minutes)} min"
    return f"{minutes // 60} h {minutes % 60} min" if minutes % 60 else f"{minutes // 60} h"


def day(timestamp: int) -> str:
    if not timestamp:
        return ""
    date = datetime.datetime.fromtimestamp(timestamp).date()
    today = datetime.date.today()
    if date == today:
        return "Today"
    if date == today - datetime.timedelta(days=1):
        return "Yesterday"
    return f"{date.day} {date:%b}" if date.year == today.year else f"{date.day} {date:%b %Y}"


class _Markup(HTMLParser):
    """Reduces show-notes HTML to the few tags Pango understands."""

    _BREAKS = {"p", "div", "br", "ul", "ol", "h1", "h2", "h3", "h4", "tr", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0
        self.link = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "li":
            self.out.append("\n• ")
        elif tag in self._BREAKS:
            self.out.append("\n" if tag == "br" else "\n\n")
        elif tag == "a" and not self.link:
            href = dict(attrs).get("href") or ""
            if href.startswith(("http://", "https://", "mailto:")):
                self.out.append(f'<a href="{html.escape(href)}">')
                self.link = True

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag == "a" and self.link:
            self.out.append("</a>")
            self.link = False
        elif tag in self._BREAKS and tag != "br":
            self.out.append("\n\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(html.escape(re.sub(r"\s+", " ", data), quote=False))


def show_notes_markup(source: str) -> str:
    if not re.search(r"<[a-zA-Z][^<>]*>", source):
        linked = re.sub(r"(https?://[^\s<>\"]+)", r'<a href="\1">\1</a>', html.escape(source))
        return linked.strip()
    parser = _Markup()
    parser.feed(source)
    parser.close()
    if parser.link:
        parser.out.append("</a>")
    text = re.sub(r"[ \t]*\n[ \t]*", "\n", "".join(parser.out))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def strip_html(source: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", show_notes_markup(source))).strip()
