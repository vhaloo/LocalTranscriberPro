import json

from src.gui import TranscriberApp


def test_live_recording_writes_progressive_user_visible_files(tmp_path):
    app = object.__new__(TranscriberApp)
    app.transcript_data = [{"start": 0.0, "end": 2.0, "text": "Saved before Stop."}]
    app.backup_file = tmp_path / "recovery.json"
    app.active_recording_base = tmp_path / "Dictation_live"
    app.transcript_layout = "blocks"
    app.show_timestamps = True
    app.show_duration = False

    app._write_recording_checkpoint(app.active_recording_base, app.transcript_data)
    app._save_backup()

    assert "Saved before Stop." in (tmp_path / "Dictation_live.txt").read_text(encoding="utf-8")
    assert json.loads((tmp_path / "Dictation_live.json").read_text(encoding="utf-8")) == app.transcript_data
    assert app.backup_file.exists()


def test_ui_recovery_writes_only_changed_text_and_leaves_active_export_to_worker(tmp_path, monkeypatch):
    app = object.__new__(TranscriberApp)
    app.transcript_data = [{"start": 0.0, "end": 2.0, "text": "An unsaved correction."}]
    app.backup_file = tmp_path / "recovery.json"
    app.active_recording_base = tmp_path / "Recording"
    writes = []
    monkeypatch.setattr("src.gui.atomic_write_text", lambda path, value: writes.append((path, value)))

    app._save_backup()
    app._save_backup()
    assert [(path, json.loads(value)) for path, value in writes] == [(app.backup_file, app.transcript_data)]

    app._recovery_dirty = True
    app._save_backup()
    assert [path for path, _ in writes] == [app.backup_file, app.backup_file]


def test_speaker_postprocessing_keeps_user_corrections_and_ids():
    app = object.__new__(TranscriberApp)
    app._commit_editor_changes = lambda: None
    app.render_transcript = lambda: None
    app.transcript_data = [{"segment_id": "one", "text": "User correction.", "start": 1, "end": 3}]
    app._apply_speaker_labels([{"segment_id": "one", "text": "Original recognition.", "speaker": "Speaker 1"}])
    assert app.transcript_data == [
        {"segment_id": "one", "text": "User correction.", "start": 1, "end": 3, "speaker": "Speaker 1"}
    ]
