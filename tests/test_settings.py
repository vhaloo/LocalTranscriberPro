import json

from src.settings import SettingsStore, ensure_output_folder, speaker_detection_for


def test_output_folder_is_created_inside_user_owned_location(tmp_path):
    target = tmp_path / "Documents" / "Transcriptions"
    assert ensure_output_folder(target) == target
    assert target.is_dir()


def test_settings_migrate_old_window_and_keep_new_format_defaults(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({"schema_version": 3, "window_geometry": "1180x860"}),
        encoding="utf-8",
    )

    settings = SettingsStore(path)

    assert settings.get("schema_version") == 11
    assert settings.get("window_geometry") == "1220x940"
    assert settings.get("transcript_layout") == "blocks"


def test_speaker_defaults_and_existing_dictation_choice(tmp_path):
    path = tmp_path / "settings.json"
    settings = SettingsStore(path)
    assert settings.get("gpu_preload")
    assert all(speaker_detection_for(settings, mode) for mode in ("files", "link", "conference"))
    assert not speaker_detection_for(settings, "dictation")
    assert not speaker_detection_for(settings, "universal")

    path.write_text(json.dumps({"schema_version": 10, "preset": "dictation", "speaker_detection": True}), "utf-8")
    settings = SettingsStore(path)
    assert speaker_detection_for(settings, "dictation")
    settings.set("speaker_detection_by_preset", {"dictation": True, "conference": False}, save=True)
    reopened = SettingsStore(path)
    assert not speaker_detection_for(reopened, "conference")
    assert speaker_detection_for(reopened, "files")
    assert speaker_detection_for(reopened, "dictation")
