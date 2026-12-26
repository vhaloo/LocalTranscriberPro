"""Logical Unicode bilingual edits and selective retranslation, without UI."""
from __future__ import annotations

import copy
import re
from datetime import UTC, datetime


def audience_lines(segments, language="all"):
    result = []
    for item in segments:
        code = (item.get("source_language") if "source_text" in item else
                item.get("target_language") or item.get("source_language") or item.get("language"))
        lines = [(code, item.get("source_text", item.get("text", "")), "original")]
        if "source_text" in item and not item.get("translation_pending"):
            lines.append((item.get("target_language"), item.get("text", ""), "translated"))
        if item.get("third_text") and item.get("third_language") not in {item.get("source_language"), item.get("target_language")}:
            lines.append((item.get("third_language"), item["third_text"], "translated"))
        result.extend((code, text, tag) for code, text, tag in lines if text and (language == "all" or language == code))
    return result


def review_flags(item):
    flags = []
    if item.get("language_uncertain"):
        flags.append("language")
    if item.get("overlap_experimental"):
        flags.append("overlap")
    if item.get("translation_pending"):
        flags.append("pending")
    original = str(item.get("source_text", item.get("text", "")))
    translated = str(item.get("text", ""))
    # These are prompts for review, never semantic correctness estimates.
    def digits(text):
        import unicodedata
        normalized = "".join(str(unicodedata.digit(char)) if char.isdecimal() else char for char in text)
        return sorted(re.findall(r"\d+(?:[.,]\d+)?", normalized))
    if "source_text" in item and not item.get("translation_pending") and digits(original) != digits(translated):
        flags.append("numbers")
    return flags


def correct_segment(segment, source, translation=None, source_language=None, speaker=None, target_language=None, *, third_text=None):
    if any(len(text) > 20000 for text in (source, translation, third_text) if text is not None):
        raise ValueError("A reviewed turn must stay under 20,000 characters")
    result = copy.deepcopy(segment)
    before = {key: result.get(key) for key in ("source_text", "text", "language", "source_language",
                                              "target_language", "third_text", "speaker")}
    if "source_text" not in result and target_language:
        result.update(source_text=result.get("text", ""), source_language=result.get("language") or "und",
                      text="", source_words=result.get("words", []), words=[], translation_pending=True)
    bilingual = "source_text" in result
    previous = result.get("source_text" if bilingual else "text", "")
    result["source_text" if bilingual else "text"] = source.strip()
    language_changed = bool(source_language and source_language != result.get("source_language" if bilingual else "language"))
    target_changed = bool(bilingual and target_language and target_language != result.get("target_language"))
    if target_changed:
        result["target_language"] = target_language
    if source_language:
        result["source_language" if bilingual else "language"] = source_language
    if language_changed:
        result.update(language_probability=None, language_uncertain=False, language_detection="manual")
    if speaker is not None:
        result["speaker"] = speaker.strip()[:100]
    source_changed = source.strip() != previous or language_changed
    if source_changed:
        result.update(words=[], source_words=[], recognition_index=None, edited=True)
        if bilingual:
            result.update(third_translation_index=None, third_text="")
    if bilingual and (source_changed or target_changed):
        result.update(translation_pending=True, translation_index=None, text="")
    if translation is not None and bilingual:
        result.update(text=translation.strip(), translation_pending=not bool(translation.strip()), translation_index=None,
                      translation_edited=True)
    if third_text is not None and result.get("third_language"):
        result.update(third_text=third_text.strip(), third_translation_index=None, third_edited=True)
    after = {key: result.get(key) for key in before}
    if after != before:
        result.setdefault("revisions", []).append({"at": datetime.now(UTC).isoformat(),
                                                   "before": before, "after": after})
    result["review_flags"] = review_flags(result)
    return result


def review_values(segment, source, translation, source_language=None, speaker=None, target_language=None, retranslate=False, *, third_text=None):
    translation_changed = translation.strip() != (segment.get("text", "") if "source_text" in segment else "")
    # Invalidate an unchanged old translation after a source edit, while
    # preserving a new translation explicitly entered in the same operation.
    manual = translation if translation_changed and not retranslate else None
    if retranslate or third_text is None or third_text.strip() == segment.get("third_text", ""):
        third_text = None
    return correct_segment(segment, source, manual, source_language, speaker, target_language, third_text=third_text)


def retranslate_segment(segment, translator, cancel_event=None):
    result = copy.deepcopy(segment)
    if "source_text" not in result or not result.get("target_language"):
        raise ValueError("Choose the source and destination languages before retranslating")
    original = result["source_text"]
    source, target = result.get("source_language"), result["target_language"]
    result["text"] = original if source == target else translator.translate(original, target, cancel_event)
    result.update(translation_pending=False, translation_index=None if source == target else translator.last_index,
                  translation_edited=False)
    third = result.get("third_language")
    if third:
        result["third_text"] = original if third == source else (result["text"] if third == target
                                  else translator.translate(original, third, cancel_event))
        result["third_translation_index"] = None
    result["review_flags"] = review_flags(result)
    result["retranslated_from_revision"] = len(segment.get("revisions", []))
    result.setdefault("revisions", []).append({"at": datetime.now(UTC).isoformat(),
        "operation": "retranslate", "before": {"text": segment.get("text", "")}, "after": {"text": result["text"]}})
    return result
