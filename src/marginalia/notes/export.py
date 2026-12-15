"""Notes as Markdown files."""

from ..core import text
from ..core.models import Note
from .document import to_markdown


def note_markdown(note: Note) -> str:
    parts = []
    for quote in note.quotes:
        if quote.text:
            parts.append(f"> {quote.text}\n>\n> — {text.clock(quote.start)}")
        else:
            parts.append(f"*At {text.clock(quote.start)}*")
    body = to_markdown(note.body)
    if body:
        parts.append(body)
    if note.tags:
        parts.append(" ".join("#" + tag.replace(" ", "-") for tag in note.tags))
    return "\n\n".join(parts)


def export(notes: list[Note]) -> str:
    """Group notes by episode, in the order episodes first appear."""
    groups: dict[int, list[Note]] = {}
    for note in notes:
        groups.setdefault(note.episode_id, []).append(note)
    sections = []
    for group in groups.values():
        group.sort(key=lambda n: (n.quotes[0].start if n.quotes else 0, n.id))
        sections.append(f"# {group[0].episode_title}\n\n{group[0].podcast_title}\n\n"
                        + "\n\n---\n\n".join(note_markdown(n) for n in group))
    return "\n\n".join(sections) + "\n"
