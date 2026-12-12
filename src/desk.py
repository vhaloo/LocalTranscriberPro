"""Document operations on logical (unshaped) transcript text."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from html import escape

from src.review import audience_lines, review_flags
from src.utils import format_timestamp


def fold(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold()) if not unicodedata.combining(c))


def same_voice(first, other):
    """A label belongs to its input. Two different files may each have a Speaker 1."""
    def origin(item):
        return item.get("source_id") or item.get("audio_path") or item.get("source")
    return bool(first.get("speaker") and first.get("speaker") == other.get("speaker")
                and origin(first) == origin(other))


def rename_voice(item, name):
    from datetime import UTC, datetime

    before = {"speaker": item["speaker"]}
    after = {"speaker": name.strip()[:100]}
    revision = {"at": datetime.now(UTC).isoformat(), "before": before, "after": after}
    return {**item, **after, "revisions": [*item.get("revisions", []), revision]}


def issues(item):
    flags = review_flags(item)
    if item.get("speaker_warning") and not item.get("speaker"):
        flags.append("speaker")
    if item.get("recognition_index") is not None and item["recognition_index"] < 60:
        flags.append("recognition")
    return flags


@dataclass(frozen=True)
class Entry:
    index: int
    key: str
    summary: str
    searchable: str
    flags: tuple
    marked: bool


def index_document(items):
    result = []
    for index, item in enumerate(items):
        original = item.get("source_text", item.get("text", ""))
        speaker = str(item.get("speaker") or "")
        fields = ("speaker", "source_language", "language", "target_language", "third_language",
                  "source_text", "text", "third_text")
        content = fold(" ".join(str(item.get(key) or "") for key in fields))
        flags = tuple(issues(item))
        marked = bool(item.get("bookmark"))
        stamp = format_timestamp(float(item.get("start", 0)), ".")[:8]
        excerpt = re.sub(r"\s+", " ", original[:150]).strip()
        summary = f"{'★' if marked else '  '}  {'!' if flags else ' '}   {stamp}    {speaker}   {excerpt}"
        result.append(Entry(index, item["segment_id"], summary, content, flags, marked))
    return result


def matching(rows, query="", mode="all"):
    words = fold(query).split()
    return [row for row in rows if (mode == "all" or (mode == "flags" and row.flags)
                                    or (mode == "marked" and row.marked))
            and all(word in row.searchable for word in words)]


def printable_document(items, *, title="Local Transcriber Pro", language="en"):
    """A single self-contained document with no session paths, scores or revision metadata."""
    page = [f'<!doctype html><html lang="{escape(language)}"><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width,initial-scale=1">',
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">',
            f"<title>{escape(title)}</title>", """<style>
body{margin:3rem auto;padding:0 5%;max-width:52rem;background:white;color:#132337;font:1.15rem/1.55 system-ui,sans-serif}
h1{font-size:1.55rem;letter-spacing:-.025em}section{break-inside:avoid;padding:1.2em 0;border-top:1px solid #d5e0e6}
header,small{font:600 .8rem/1.4 system-ui,sans-serif;color:#506070}
p{margin:.32em 0;white-space:pre-wrap;overflow-wrap:anywhere}.translated{color:#006654}
p.translated+p.translated{color:#164da0}small{margin-inline-end:1em;text-transform:uppercase}
@media print{body{margin:0;padding:0;font-size:11pt}h1{font-size:14pt}}
</style>""", f"<main><h1>{escape(title)}</h1>"]
    for item in items:
        stamp = format_timestamp(float(item.get("start", 0)), ".")[:8]
        speaker = escape(str(item.get("speaker") or ""))
        marker = "★ " if item.get("bookmark") else ""
        page.append(f"<section><header>{marker}{stamp}  <bdi>{speaker}</bdi></header>")
        for code, text, kind in audience_lines([item]):
            tag = escape(str(code or ""))
            label = f"<small>{tag}</small>" if tag else ""
            page.append(f'<p class="{kind}" dir="auto" lang="{tag}"><bdi>{label}</bdi>{escape(text)}</p>')
        page.append("</section>")
    page.append("</main></html>")
    return "\n".join(page)
