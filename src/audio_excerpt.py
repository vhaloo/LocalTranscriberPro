"""Accurate replay and local re-decoding of a single saved passage."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from src.jobs import check_cancelled
from src.media import SAMPLE_RATE as RATE
from src.media import iter_audio_chunks


def _seek(path, left, right, event):
    import av

    with av.open(path) as container:
        stream = next(iter(container.streams.audio), None)
        if not stream or not stream.time_base:
            return None
        # Allow preroll for compressed formats. PyAV reports sample positions
        # in stream time, which may start after the video or before zero.
        origin = stream.start_time or 0
        stamp = origin + int(max(0, left / RATE - 1.5) / stream.time_base)
        container.seek(stamp, stream=stream, backward=True)
        resampler = av.AudioResampler(format="fltp", layout="mono", rate=RATE)
        parts = []
        cursor = left
        frames = iter(container.decode(stream))
        while cursor < right:
            check_cancelled(event)
            frame = next(frames, None)
            for converted in resampler.resample(frame):
                if converted.pts is None or not converted.time_base:
                    return None
                pos = round((converted.pts * converted.time_base - origin * stream.time_base) * RATE)
                if pos > cursor + 1:
                    return None  # A late seek or discontinuous packet clock.
                data = converted.to_ndarray().reshape(-1)
                start = max(0, cursor - pos)
                portion = data[start:start + (right - cursor)]
                if len(portion):
                    parts.append(portion)
                    cursor += len(portion)
            if frame is None:
                break
        return np.concatenate(parts) if parts else None


def read_excerpt(path, start, end, cancel_event=None):
    """Return mono float32 samples, falling back to sequential decoding when needed."""
    check_cancelled(cancel_event)
    if not math.isfinite(start) or not math.isfinite(end) or end <= start:
        raise ValueError("Invalid playback interval")
    if not Path(path).is_file():
        raise FileNotFoundError(path)
    left, right = max(0, round(start * RATE)), max(0, round(end * RATE))
    if left >= 3 * RATE:
        try:
            result = _seek(str(path), left, right, cancel_event)
            if result is not None:
                return result
        except (OSError, ValueError, OverflowError, NotImplementedError):
            check_cancelled(cancel_event)
    chunks = []
    for offset, chunk in iter_audio_chunks(str(path), 10, cancel_event=cancel_event):
        pos = round(offset * RATE)
        if pos + len(chunk) > left and pos < right:
            chunks.append(chunk[max(0, left - pos):right - pos])
        if pos + len(chunk) >= right:
            break
    return np.concatenate(chunks) if chunks else np.empty(0, dtype=np.float32)


def retry_turn(engine, item, language, cancel_event):
    """Re-use the loaded recognizer offline. Return a suggestion, never mutate a session."""
    from src.models import get_model
    from src.transcriber import TranscriptionOptions

    start = float(item.get("audio_start", item["start"]))
    end = float(item.get("audio_end", item["end"]))
    if end - start > 90 or end <= start:
        return "retry_too_long", ""
    code = None if language in ("", "und", "auto") else language
    with engine._load_lock:
        check_cancelled(cancel_event)
        if engine.model is None or not engine.model_name:
            return "retry_no_model", ""
        if not get_model(engine.model_name).supports(code, "transcribe"):
            return "retry_unsupported", ""
        audio = read_excerpt(item["audio_path"], max(0, start - .14), end + .14, cancel_event)
        if not len(audio):
            return "retry_empty", ""
        options = TranscriptionOptions(language=code, offline=True, cancel_event=cancel_event,
                                       beam_size=8, word_timestamps=False, vad_filter=False)
        result = engine.transcribe_audio(audio, options)
        text = str(result.get("text") or "").strip()
        return ("", text) if text else ("retry_empty", "")
