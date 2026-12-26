"""Bounded, pause-aware recognition of multilingual files on the original clock."""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
from itertools import groupby

import numpy as np

from src.confidence import annotate_recognition
from src.jobs import check_cancelled
from src.media import SAMPLE_RATE, iter_audio_chunks
from src.segments import shift_segments

WINDOW = 56
MAX_TURN = 26


def combine_fragments(spans):
    """Keep brief lead-ins with the sentence without crossing long pauses."""
    result = []
    for span in spans:
        start, end = span["start"], span["end"]
        if end <= start:
            continue
        if result:
            left, right = result[-1]
            if (start - right < 0.65 * SAMPLE_RATE and min(right - left, end - start) < 1.65 * SAMPLE_RATE
                    and end - left <= MAX_TURN * SAMPLE_RATE):
                result[-1] = (left, end)
                continue
        result.append((start, end))
    return result


def speech_windows(source, cancel_event=None):
    """Run local Silero on bounded blocks. Revisit the unfinished tail once.

    Retain the original sample index even across silent minutes. If speech
    straddles the boundary, the next scan starts at that turn, never at the
    start of an already emitted turn.
    """
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    config = VadOptions(min_silence_duration_ms=420, speech_pad_ms=240,
                        max_speech_duration_s=MAX_TURN)
    carry = np.empty(0, dtype=np.float32)
    position = 0
    chunks = iter_audio_chunks(source, seconds=WINDOW, cancel_event=cancel_event)
    while True:
        check_cancelled(cancel_event)
        block = next(chunks, None)
        final = block is None
        if final and not len(carry):
            return
        samples = carry if final else (np.concatenate((carry, block[1])) if len(carry) else block[1])
        spans = combine_fragments(get_speech_timestamps(samples, config))
        check_cancelled(cancel_event)
        consumed = len(samples)
        if not final:
            # A final incomplete syllable may not yet have triggered the VAD.
            # Preserve up to 1 second of quiet context after the last span.
            if spans and spans[-1][1] > len(samples) - int(.55 * SAMPLE_RATE):
                consumed = spans.pop()[0]
            else:
                consumed = max(spans[-1][1] if spans else 0, len(samples) - SAMPLE_RATE)
        for left, right in spans:
            check_cancelled(cancel_event)
            yield (position + left) / SAMPLE_RATE, samples[left:right]
        position += consumed
        if final:
            return
        carry = samples[consumed:].copy()


def recognize_by_turn(source, options, duration, progress, decode):
    # The local detector already isolated speech. Repeating the filter on
    # individual turns can clip consonants and costs a second inference.
    local = replace(options, vad_filter=False)
    segments = []
    counts = Counter()
    for number, (offset, audio) in enumerate(speech_windows(source, options.cancel_event)):
        check_cancelled(options.cancel_event)
        length = len(audio) / SAMPLE_RATE
        result = decode(audio, local, length, None)
        annotate_recognition(result)
        if options.file_preview and result.get("text"):
            options.file_preview(result["text"][:240], result.get("language") or "", offset)
        if result.get("segments") and result.get("language"):
            counts[result["language"]] += 1
        for item in shift_segments(result.get("segments", []), offset):
            item["file_turn"] = number
            item["start"] = max(offset, min(item["start"], offset + length))
            item["end"] = max(item["start"], min(item["end"], offset + length))
            for word in item.get("words", []):
                word["start"] = max(item["start"], min(word["start"], item["end"]))
                word["end"] = max(word["start"], min(word["end"], item["end"]))
            segments.append(item)
        if progress and duration:
            progress(min(.99, (offset + length) / duration))
    check_cancelled(options.cancel_event)
    return {"text": " ".join(s["text"] for s in segments), "segments": segments, "by_turn": True,
            "language": counts.most_common(1)[0][0] if counts else None, "languages": list(counts)}


def translate_turns(translator, result, options, progress=None):
    """Keep recognition language, timing and context local to each acoustic turn."""
    translated = []
    segments = result["segments"]
    done = 0
    for _, group in groupby(segments, key=lambda s: s["file_turn"]):
        check_cancelled(options.cancel_event)
        items = list(group)
        original = {"text": " ".join(item["text"] for item in items), "segments": items,
                    "language": items[0].get("language"), "language_probability": items[0].get("language_probability")}
        value = translator.translate_result(original, options.target_language, options.conversation,
                                             options.third_language, options.cancel_event)
        translated.extend(value["segments"])
        done += len(items)
        if progress:
            progress(.75 + .24 * done / len(segments))
    if options.conversation:
        translated = translator.complete_conversation(translated, options.cancel_event)
    pair = list(translator.router.pair) if options.conversation and translator.router else []
    return dict(result, source_text=result["text"], text=" ".join(s["text"] for s in translated),
                segments=translated, target_language=options.target_language, conversation_pair=pair,
                translation_model=translator.model_id)
