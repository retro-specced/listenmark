"""The stored form of a note's text, independent of any widget.

A document is {"blocks": [block, ...]}. A block is
    {"type": "p" | "h1" | "h2" | "ul" | "ol" | "todo", "done": bool, "spans": [span, ...]}
and a span is {"text": str} plus any of the INLINE flags and "link": url.
"""

import re

INLINE = ("bold", "italic", "underline", "strike", "mark")
BLOCKS = ("p", "h1", "h2", "ul", "ol", "todo")


def plain_text(doc: dict) -> str:
    return "\n".join("".join(s["text"] for s in b["spans"]) for b in doc.get("blocks", []))


def is_empty(doc: dict) -> bool:
    return not plain_text(doc).strip()


def _escape(text: str) -> str:
    return re.sub(r"([\\`*_\[\]<>~#])", r"\\\1", text)


def _span_markdown(span: dict) -> str:
    text = span["text"]
    core = text.strip()
    if not core:
        return text
    lead = text[: len(text) - len(text.lstrip())]
    tail = text[len(text.rstrip()):]
    out = _escape(core)
    if span.get("link"):
        out = f"[{out}](<{span['link']}>)"
    for flag, left, right in (("mark", "<mark>", "</mark>"), ("underline", "<u>", "</u>"),
                              ("strike", "~~", "~~"), ("italic", "*", "*"), ("bold", "**", "**")):
        if span.get(flag):
            out = left + out + right
    return lead + out + tail


def to_markdown(doc: dict) -> str:
    lines, number, previous = [], 0, None
    for block in doc.get("blocks", []):
        kind = block["type"]
        text = "".join(_span_markdown(s) for s in block["spans"])
        number = number + 1 if kind == "ol" else 0
        prefix = {"h1": "## ", "h2": "### ", "ul": "- ", "ol": f"{number}. ",
                  "todo": "- [x] " if block.get("done") else "- [ ] "}.get(kind, "")
        # Markdown needs a blank line between blocks, but not inside a list.
        if previous is not None and not (kind == previous and kind in ("ul", "ol", "todo")):
            lines.append("")
        lines.append(prefix + text)
        previous = kind
    return "\n".join(lines).strip()
