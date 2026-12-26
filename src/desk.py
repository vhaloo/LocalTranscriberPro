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
    language: str = ""
    speaker: str = ""
    start: float = 0
    end: float = 0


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
        language = str(item.get("source_language") or item.get("language") or "")
        code = language.upper() if language else "—"
        summary = f"{'★' if marked else '  '}  {'!' if flags else ' '}   {stamp}   {code}    {speaker}   {excerpt}"
        result.append(Entry(index, item["segment_id"], summary, content, flags, marked, language, speaker,
                            float(item.get("start", 0)), float(item.get("end", 0))))
    return result


def matching(rows, query="", mode="all", *, language="", speaker=""):
    words = fold(query).split()
    return [row for row in rows if (mode == "all" or (mode == "flags" and row.flags)
                                    or (mode == "marked" and row.marked))
            and (not language or row.language == language)
            and (not speaker or row.speaker == speaker)
            and all(word in row.searchable for word in words)]


def speech_time(rows):
    """Count overlapping time intervals only once."""
    seconds = last = 0.0
    for row in sorted(rows, key=lambda row: row.start):
        seconds += max(0, row.end - max(last, row.start))
        last = max(last, row.end)
    return seconds


def numbered_speakers(items, label):
    """Replace labels in exported copies only, with separate identities per file."""
    speakers = {}
    result = []
    for item in items:
        speaker = item.get("speaker")
        value = dict(item)
        if speaker:
            key = str(item.get("source_id") or item.get("audio_path") or item.get("source") or ""), str(speaker)
            number = speakers.setdefault(key, len(speakers) + 1)
            value["speaker"] = label(number)
        result.append(value)
    return result


def review_content(items, track, *, title, language):
    """Only include visible text and display metadata. Never export review history or paths."""
    if track == "html":
        return printable_document(items, title=title, language=language)
    if track == "csv":
        import csv
        import io

        from src.exports import spreadsheet_cell

        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(("start", "end", "speaker", "language", "original", "target", "translation", "third", "third_text"))
        for item in items:
            translated = "source_text" in item and not item.get("translation_pending")
            data = (item.get("start", 0), item.get("end", 0), item.get("speaker", ""),
                    item.get("source_language") or item.get("language", ""),
                    item.get("source_text", item.get("text", "")),
                    item.get("target_language", "") if translated else "", item.get("text", "") if translated else "",
                    item.get("third_language", ""), item.get("third_text", ""))
            writer.writerow([spreadsheet_cell(value) for value in data])
        return buffer.getvalue()
    lines = []
    for item in items:
        if track == "original":
            text = item.get("source_text", item.get("text", ""))
        elif track == "translated":
            text = item.get("text") if "source_text" in item and not item.get("translation_pending") else ""
        elif track == "third":
            text = item.get("third_text")
        else:
            raise ValueError("Unknown export track")
        if text and text.strip():
            prefix = f"{item['speaker']} — " if item.get("speaker") else ""
            lines.append(prefix + text.strip())
    return "\n".join(lines) + "\n" if lines else ""


def printable_document(items, *, title="Local Transcriber Pro", language="en"):
    """A single self-contained document with no session paths, scores or revision metadata."""
    page = [f'<!doctype html><html lang="{escape(language)}"><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width,initial-scale=1">',
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">',
            f"<title>{escape(title)}</title>", """<style>
body{border-top:4px solid #14846f;margin:2rem auto;padding:1rem 5% 0;max-width:52rem;background:white;color:#132337;font:1.15rem/1.55 system-ui,sans-serif}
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
