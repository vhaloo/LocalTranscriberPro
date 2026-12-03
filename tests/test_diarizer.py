from threading import Event

import numpy as np
import pytest

import src.diarizer as module
from src.jobs import JobCancelled


def with_samples(monkeypatch, samples):
    diarizer = module.Diarizer()
    monkeypatch.setattr(diarizer, "load_model", lambda **_: True)
    monkeypatch.setattr(diarizer, "_extract", lambda *_: samples)
    return diarizer


def test_fragmented_clustering_keeps_repeated_voices_and_original_text(monkeypatch):
    pytest.importorskip("sklearn")
    vectors = np.eye(24, dtype=np.float32)
    sample_voices = [0, 1, 0, 1, *range(2, 24)]
    samples = [(index, 2 * module.SAMPLE_RATE, vectors[voice]) for index, voice in enumerate(sample_voices)]
    diarizer = with_samples(monkeypatch, samples)
    segments = [{"start": index * 2, "end": index * 2 + 2, "text": "Original sentence",
                 "translation": "Texte original", "id": str(index)} for index in range(len(samples))]
    result = diarizer.process("test.wav", segments)
    assert diarizer.last_warning == "diarization_partial"
    assert [item["speaker"] for item in result[:4]] == ["Speaker 1", "Speaker 2", "Speaker 1", "Speaker 2"]
    assert all("speaker" not in item for item in result[4:])
    for original, labeled in zip(segments, result, strict=True):
        assert all(labeled[key] == value for key, value in original.items())


def test_short_turns_use_established_voices_and_mixed_turns_are_unlabeled(monkeypatch):
    pytest.importorskip("sklearn")
    first, second = np.eye(2, dtype=np.float32)
    diarizer = with_samples(monkeypatch, [(0, 48000, first), (1, 48000, second),
        (2, 16000, first), (3, 48000, second), (3, 48000, first)])
    segments = [{"start": index * 10, "end": index * 10 + 4, "text": "Bonjour"} for index in range(4)]
    result = diarizer.process("test.wav", segments)
    assert [item.get("speaker") for item in result] == ["Speaker 1", "Speaker 2", "Speaker 1", None]


def test_crop_crosses_audio_windows_without_losing_the_voice(monkeypatch):
    diarizer = module.Diarizer()
    monkeypatch.setattr(module, "iter_audio_chunks", lambda _: [(0, np.ones(32000, dtype=np.float32)),
                                                               (2, np.ones(32000, dtype=np.float32))])
    monkeypatch.setattr(diarizer, "_embedding", lambda wave: np.array([len(wave)]))
    samples = diarizer._extract("test.wav", [{"start": 1, "end": 3}], None)
    assert [(i, count, int(vector[0])) for i, count, vector in samples] == [(0, 32000, 32000)]


def test_existing_overlap_label_survives_and_a_failed_load_can_retry(monkeypatch):
    pytest.importorskip("sklearn")
    diarizer = module.Diarizer()
    outcomes = iter((False, True))
    monkeypatch.setattr(diarizer, "load_model", lambda **_: next(outcomes))
    monkeypatch.setattr(diarizer, "_extract", lambda *_: [(1, 32000, np.array([1, 0]))])
    segments = [{"start": 0, "end": 2, "speaker": "Separated 1", "text": "Bonjour"},
                {"start": 3, "end": 5, "text": "Hi"}]
    assert diarizer.process("test.wav", segments) == segments
    assert diarizer.last_warning == "diarization_unavailable"
    assert [item["speaker"] for item in diarizer.process("test.wav", segments)] == ["Separated 1", "Speaker 1"]
    assert not diarizer.last_warning


def test_cancelled_grouping_does_not_load_the_model(monkeypatch):
    diarizer = module.Diarizer()
    monkeypatch.setattr(diarizer, "load_model", lambda **_: pytest.fail("cancelled load"))
    cancel = Event()
    cancel.set()
    with pytest.raises(JobCancelled):
        diarizer.process("test.wav", [{"start": 0, "end": 2}], cancel_event=cancel)
