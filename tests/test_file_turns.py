import csv
import io
import threading
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from src import file_speech
from src.audio_excerpt import read_excerpt, retry_turn
from src.cpu_worker import options_payload
from src.desk import index_document, matching, numbered_speakers, review_content, speech_time
from src.jobs import JobCancelled, batch_ranges
from src.media import SAMPLE_RATE, iter_audio_chunks
from src.settings import SettingsStore
from src.transcriber import TranscriberEngine, TranscriptionOptions
from src.translation import TranslationEngine


def clips():
    return [(0., np.ones(16000, np.float32)), (7., np.ones(32000, np.float32))]


def test_per_turn_timing_confidence_and_preview(monkeypatch):
    monkeypatch.setattr(file_speech, "speech_windows", lambda *_: clips())
    calls, outputs, progress = [], [], []

    def decode(audio, opts, duration, callback):
        calls.append(duration)
        assert not opts.vad_filter and callback is None
        code, text, score = ("ar", "مرحبا", .54) if duration == 1 else ("fr", "bonjour", .99)
        segment = {"start": -.1, "end": duration + 1, "text": text,
                   "words": [{"start": 0., "end": .5, "word": text, "probability": .89}]}
        return dict(language=code, language_probability=score, text=text, segments=[segment])

    options = TranscriptionOptions(file_preview=lambda *args: outputs.append(args))
    assert "file_preview" not in options_payload(options)
    result = file_speech.recognize_by_turn("test", options, 9, progress.append, decode)
    one, two = result["segments"]
    assert (one["start"], one["end"], two["start"], two["end"]) == (0, 1, 7, 9)
    assert two["words"][0]["end"] == 7.5
    assert one["language_uncertain"] and not two["language_uncertain"]
    assert result["languages"] == ["ar", "fr"] and one["recognition_index"] == 89
    assert calls == [1, 2] and outputs == [("مرحبا", "ar", 0.), ("bonjour", "fr", 7.)]
    assert options.vad_filter and progress == sorted(progress) and progress[-1] < 1


@pytest.mark.parametrize(("language", "vad", "enabled", "expect"), [
    (None, True, True, True), ("auto", True, True, True), ("fr", True, True, False),
    (None, False, True, False), (None, True, False, False)])
def test_does_not_override_explicit_or_live_modes(language, vad, enabled, expect):
    engine = object.__new__(TranscriberEngine)
    engine.model_name = "large-v3"
    opts = TranscriptionOptions(language=language, vad_filter=vad, file_language_by_turn=enabled)
    assert engine._detect_file_turns("movie.mp4", opts) is expect
    assert not engine._detect_file_turns(np.ones(16000), opts)
    engine.model_name = "small.en"
    assert not engine._detect_file_turns("movie.mp4", opts)


def test_chunks_remain_independent_and_contiguous():
    data = np.random.default_rng(27).normal(size=500016).astype(np.float32)
    data[150000:161000] = 0
    chunks = list(iter_audio_chunks(data, 10))
    cursor = 0
    for at, wave in chunks:
        assert round(at * SAMPLE_RATE) == cursor
        np.testing.assert_array_equal(data[cursor:cursor + len(wave)], wave)
        cursor += len(wave)
    assert len(data) == cursor


def test_speech_crosses_decoder_window_once(monkeypatch):
    import faster_whisper.vad as vad

    def detect(data, _):
        shifts = np.diff(np.r_[0, data > 0, 0])
        return [{"start": a, "end": b} for a, b in zip(np.flatnonzero(shifts == 1),
                                                        np.flatnonzero(shifts == -1), strict=True)]

    monkeypatch.setattr(vad, "get_speech_timestamps", detect)
    data = np.zeros(126 * SAMPLE_RATE, dtype=np.float32)
    for start, end in [(0, 2), (54, 63), (121, 126)]:
        data[start * SAMPLE_RATE:end * SAMPLE_RATE] = .7
    monkeypatch.setattr(file_speech, "iter_audio_chunks", lambda *_, **kw: iter([
        (0, data[:56*SAMPLE_RATE]), (56, data[56*SAMPLE_RATE:112*SAMPLE_RATE]), (112, data[112*SAMPLE_RATE:])]))
    assert [(at, len(wave) / SAMPLE_RATE) for at, wave in file_speech.speech_windows("demo")] == [
        (0, 2), (54, 9), (121, 5)]


def test_cancel_before_scanning_and_during_decoding(monkeypatch):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(JobCancelled):
        list(file_speech.speech_windows("unused", cancel))
    cancel.clear()
    monkeypatch.setattr(file_speech, "speech_windows", lambda *_: clips())

    def stop(*_):
        cancel.set()
        return {"segments": [], "text": ""}

    with pytest.raises(JobCancelled):
        file_speech.recognize_by_turn("test", TranscriptionOptions(cancel_event=cancel), 10, None, stop)


def test_translate_multiple_languages_and_resolve_initial_pending_turn(tmp_path):
    mt = TranslationEngine(tmp_path)
    mt.translate = lambda text, target, event: f"{target}.{text}"
    mt.reset_conversation("fr")
    segments = [dict(file_turn=i, text=word, language=language, language_probability=.94, start=i*2, end=i*2+1)
                for i, (word, language) in enumerate([("salut", "fr"), ("مرحبا", "ar"), ("oui", "fr")])]
    original = {"text": "salut مرحبا oui", "segments": segments}
    options = TranscriptionOptions(target_language="fr", third_language="en", conversation=True)
    progress = []
    result = file_speech.translate_turns(mt, original, options, progress.append)
    assert [s["target_language"] for s in result["segments"]] == ["ar", "fr", "ar"]
    assert [s["third_text"] for s in result["segments"]] == ["en.salut", "en.مرحبا", "en.oui"]
    assert not any(s["translation_pending"] for s in result["segments"])
    assert result["conversation_pair"] == ["fr", "ar"] and "source_text" not in segments[0]
    assert .75 < progress[0] < progress[-1] < 1


@pytest.mark.parametrize("mode", ["seek", "fallback"])
def test_exact_replay_from_late_stereo_audio(mode, tmp_path, monkeypatch):
    file = tmp_path / "sample.wav"
    samples = np.random.default_rng(33).uniform(-.5, .5, (48000*12, 2)).astype("float32")
    sf.write(file, samples, 48000)
    reference = np.concatenate([data for _, data in iter_audio_chunks(str(file))])
    if mode == "fallback":
        monkeypatch.setattr("src.audio_excerpt._seek", lambda *_: None)
    audio = read_excerpt(file, 8.375, 10.25)
    np.testing.assert_allclose(audio, reference[134000:164000], atol=1e-5)
    event = threading.Event()
    event.set()
    with pytest.raises(JobCancelled):
        read_excerpt(file, 8, 10, event)


def test_local_retry_only_suggests_without_updating_text(tmp_path):
    engine = SimpleNamespace(model=None, model_name=None, _load_lock=threading.RLock())
    file = tmp_path / "clip.wav"
    sf.write(file, np.ones(10*16000)*.1, 16000)
    item = dict(start=200, end=202, audio_start=1, audio_end=3, audio_path=str(file), text="hello")
    assert retry_turn(engine, item, "fr", None)[0] == "retry_no_model"

    def recognize(wave, opts):
        assert len(wave) == 36480 and opts.offline and opts.language == "fr"
        return {"text": "bonjour"}

    engine.model, engine.model_name, engine.transcribe_audio = object(), "large-v3", recognize
    assert retry_turn(engine, item, "fr", None) == ("", "bonjour")
    assert item["text"] == "hello"
    assert retry_turn(engine, dict(item, audio_end=299), "fr", None)[0] == "retry_too_long"


def test_language_and_speaker_filters_overlap_and_private_export():
    items = [dict(segment_id="a", text="hello", source_text="bonjour", language="en", source_language="fr",
                  target_language="en", speaker="Claire", start=0, end=4, audio_path="folder1"),
             dict(segment_id="b", text="salut", speaker="Claire", language="fr", start=1, end=5, audio_path="folder2"),
             dict(segment_id="c", text=" \t=1", speaker="Lee", language="en", start=7, end=9, audio_path="folder2")]
    rows = index_document(items)
    assert matching(rows, "hello", language="fr", speaker="Claire") == [rows[0]]
    assert matching(rows, language="en", speaker="Claire") == []
    assert speech_time(rows) == 7
    masked = numbered_speakers(items, lambda n: f"Voice {n}")
    assert [row["speaker"] for row in masked] == ["Voice 1", "Voice 2", "Voice 3"]
    assert items[0]["speaker"] == "Claire"
    kwargs = {"title": "Review", "language": "fr"}
    assert review_content(masked, "translated", **kwargs).strip() == "Voice 1 — hello"
    assert review_content(masked, "third", **kwargs) == ""
    assert "hello" not in review_content(masked, "original", **kwargs)
    data = review_content(masked, "csv", **kwargs)
    assert "folder" not in data and "Claire" not in data
    assert list(csv.reader(io.StringIO(data)))[3][4].startswith("'")
    assert "Claire" not in review_content(masked, "html", **kwargs)


def test_batch_weights_and_option_upgrade(tmp_path):
    assert batch_ranges([10, 90]) == [(0, .1), (.1, .9)]
    assert batch_ranges([None, 0]) == [(0, .5), (.5, .5)]
    assert batch_ranges([]) == []
    settings = SettingsStore(tmp_path / "settings.json")
    assert settings.get("file_language_by_turn")
    settings.set("file_language_by_turn", False, save=True)
    assert SettingsStore(settings.path).get("file_language_by_turn") is False
