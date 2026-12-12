from __future__ import annotations

import json
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest

from src.desk import index_document, matching, printable_document, rename_voice, same_voice
from src.diarizer import Diarizer
from src.gui import TranscriberApp
from src.hardware import HardwareProfile
from src.history import search_sessions
from src.session import SessionController, identified
from src.settings import SettingsStore


def test_review_across_scripts_and_flags():
    turns = identified([
        dict(source_text="J’ai 12 billets", text="عندي ١٢ تذكرة", third_text="Twelve", speaker="André"),
        dict(source_text="Demain à 8 h", text="Tomorrow at 9", speaker="Marc", bookmark=True),
        dict(text="Check this", speaker_warning="diarization_partial"),
        dict(text="Low score", recognition_index=29),
    ])
    rows = index_document(turns)
    assert matching(rows, "ANDRE تذكرة twelve") == rows[:1]
    assert matching(rows, "demain", "marked") == [rows[1]]
    assert matching(rows, mode="flags") == rows[1:]
    assert [row.flags for row in rows] == [(), ("numbers",), ("speaker",), ("recognition",)]


def test_print_export_escapes_content_omits_private_metadata_and_pending_text():
    page = printable_document([
        dict(speaker="<Name>", source_text="مرحبا", source_language="ar", target_language="en",
             text="<script>test</script>", third_language="fr", third_text="Bonjour",
             revisions=[{"text": "old-draft"}], audio_path="secret-path.wav", bookmark=True),
        dict(source_text="new", target_language="en", text="stale-translation", translation_pending=True),
    ], title="Test & review")
    assert "Test &amp; review" in page and "&lt;Name&gt;" in page and "★" in page
    assert 'dir="auto" lang="ar"' in page and "مرحبا" in page and "Bonjour" in page
    assert "&lt;script&gt;" in page and "default-src 'none'" in page
    for value in ("<script>", "old-draft", "secret-path", "stale-translation"):
        assert value not in page


def test_bookmarks_do_not_freeze_pending_translation_or_reorder_incoming_turns():
    controller = SessionController()
    pending, later = identified([dict(start=0, text="", translation_pending=True),
                                 dict(start=1, text="Next", words=[{"word": "Next"}])])
    controller.bookmark(pending["segment_id"], True)
    first = controller.snapshot([pending])
    done = dict(pending, text="Hello", translation_pending=False)
    assert controller.append_delta(first, [done, later]) is None
    updated = controller.snapshot([done])
    assert updated[0]["bookmark"] and updated[0]["text"] == "Hello"
    delta = controller.append_delta(updated, [done, later])
    delta[0]["words"].clear()
    assert later["words"]
    assert controller.append_delta(updated, [done, later, dict(start=0)]) is None
    controller.bookmark(pending["segment_id"], False)
    assert not controller.snapshot(updated)[0]["bookmark"]


def test_legacy_duplicate_identifiers_and_renaming_one_source():
    first, second, third = identified([dict(segment_id="a", audio_path="a.wav", speaker="Speaker 1", text="Hi"),
                                       dict(segment_id="a", audio_path="b.wav", speaker="Speaker 1"),
                                       dict(segment_id=[], audio_path="a.wav", speaker="Speaker 1")])
    assert len({row["segment_id"] for row in (first, second, third)}) == 3
    assert same_voice(first, third) and not same_voice(first, second)
    updated = rename_voice(first, "  Guest  ")
    assert updated["speaker"] == "Guest" and updated["text"] == "Hi"
    assert updated["revisions"][0]["before"]["speaker"] == first["speaker"] == "Speaker 1"


def test_history_query_reads_beyond_preview_and_across_chunks(tmp_path):
    path = tmp_path / "session.txt"
    path.write_text("a" * 32766 + "réunion\nالسلام", encoding="utf-8")
    record = SimpleNamespace(title="Conference", created_at="2025", model="tiny",
                             task="conference", preview="a", text_path=str(path))
    cancel = Event()
    assert search_sessions([record], "2025 REUNION السلام", cancel) == [record]
    cancel.set()
    assert not search_sessions([record], "conference", cancel)
    path.unlink()
    assert not search_sessions([record], "reunion", Event())
    assert search_sessions([record], "conference", Event()) == [record]


@pytest.mark.parametrize(("free", "support", "expected"), [
    (7.0, True, "float16"), (6.1, True, "int8_float16"), (5.25, True, "int8_float16"),
    (5.24, True, None), (None, True, None), (6.8, False, None),
])
def test_compact_preload_requires_runtime_and_measured_memory(free, support, expected):
    profile = HardwareProfile("Test", "", "AMD64", "CPU", 8, 32, available_ram_gb=16,
                              nvidia_detected=True, ctranslate_cuda=True, cuda_int8_float16=support,
                              gpu_vram_gb=12, gpu_vram_free_gb=free)
    choice = profile.cuda_preload_selection("auto-best", "auto", ["large-v3"])
    if expected:
        assert choice and choice.model_id == "large-v3"
        assert profile.compute_type(choice.device, choice.model_id) == expected
    else:
        assert choice is None
    profile.commit_free_gb = 3
    assert profile.cuda_preload_selection("auto-best", "auto", ["large-v3"]) is None


def test_known_speaker_count_settings_do_not_allow_out_of_range_indices(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"speaker_count": 43}), "utf-8")
    assert SettingsStore(path).get("speaker_count") == 12
    path.write_text(json.dumps({"speaker_count": "bad"}), "utf-8")
    assert SettingsStore(path).get("speaker_count") == 0


def test_scoring_crosses_chunks_and_ignores_mixed_votes():
    pytest.importorskip("sklearn")
    vectors = np.eye(3, dtype=np.float32)
    samples = [(i, 32000, vectors[i % 3]) for i in range(260)]
    samples.append((0, 32000, vectors[1]))
    labels = Diarizer._group(samples, 3, None)
    assert len(set(labels.values())) == 3 and 0 not in labels
    assert labels[1] == labels[259] and labels[2] == labels[128]


def test_multi_file_edits_never_replace_last_input_export(tmp_path):
    app = object.__new__(TranscriberApp)
    app.transcript_data = identified([dict(text="first", start=0, end=1), dict(text="second", start=2, end=3)])
    app.session_controller = SessionController()
    app._session_export_ids = (app.transcript_data[-1]["segment_id"],)
    app.current_session_base = tmp_path / "second"
    original = tmp_path / "second.json"
    original.write_text("original", encoding="utf-8")
    app._new_output_base = lambda _: tmp_path / "Review"
    app._save_backup = lambda: None
    app.render_transcript = lambda: None
    app.private_mode = app.busy = False
    app.recorder = SimpleNamespace(recording=False)
    app.transcript_layout, app.show_timestamps, app.show_duration = "blocks", True, False
    app._apply_review(dict(app.transcript_data[0], text="edited"))
    assert original.read_text("utf-8") == "original"
    assert json.loads((tmp_path / "Review.json").read_text("utf-8"))[0]["text"] == "edited"
