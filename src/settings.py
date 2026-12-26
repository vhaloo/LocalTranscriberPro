"""Persistent, migration-friendly application settings."""

from __future__ import annotations

import copy
import json
import re
import threading
from pathlib import Path
from typing import Any

from platformdirs import user_config_dir, user_data_dir, user_documents_dir

from src.i18n import detect_ui_language
from src.models import AUTO_FAST_MODEL_ID, AUTO_MODEL_ID, AUTO_MULTILINGUAL_MODEL_ID, MODEL_BY_ID
from src.translation_languages import LANGUAGE_BY_CODE
from src.utils import atomic_write_text

SPEAKER_DEFAULTS = {"files": True, "link": True, "conference": True, "dictation": False}


def speaker_detection_for(settings, preset: str) -> bool:
    if preset not in SPEAKER_DEFAULTS:
        return False
    return settings.get("speaker_detection_by_preset", {}).get(preset, SPEAKER_DEFAULTS[preset])


def default_output_folder() -> Path:
    return Path(user_documents_dir()) / "Transcriptions"


def ensure_output_folder(value: str | Path | None = None) -> Path:
    """Return a writable user-owned folder without requiring administrator rights."""
    preferred = Path(value).expanduser() if value else default_output_folder()
    for candidate in (preferred, Path(user_data_dir("LocalTranscriberPro", "Vhaloo")) / "Transcriptions"):
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            # mkdir(exist_ok=True) alone does not prove that a folder is writable.
            import tempfile

            with tempfile.TemporaryFile(dir=candidate):
                pass
            return candidate
        except OSError:
            continue
    raise OSError("No writable transcription output folder is available")


def bounded_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        return max(minimum, min(maximum, int(value)))
    except (TypeError, ValueError, OverflowError):
        return default


DEFAULTS: dict[str, Any] = {
    "schema_version": 11,
    "ui_language": "auto",
    "ui_mode": "simple",
    "simple_quality": "best",
    "microphone": "auto",
    "preset": "files",
    "model": AUTO_MODEL_ID,
    "device": "auto",
    "spoken_language": "auto",
    "translate": False,
    "translation_target": "fr" if detect_ui_language() == "fr" else "en",
    "conversation_partner": "auto",
    "translation_third": "none",
    "conversation_font_size": 22,
    "show_confidence": True,
    "speech_click": False,
    "speech_click_live": True,
    "overlap_separation": False,
    "speaker_count": 0,
    "file_language_by_turn": True,
    "speaker_detection": False,
    "speaker_detection_by_preset": {},
    "gpu_preload": True,
    "vad": True,
    "cleanup": True,
    "open_result": False,
    "smart_subtitles": True,
    "chunk_seconds": 30,
    "beam_size": 8,
    "transcript_layout": "blocks",
    "show_timestamps": True,
    "show_duration": False,
    "output_folder": str(default_output_folder()),
    "benchmarks": {},
    "window_geometry": "1220x940",
    "check_updates": True,
    "auto_install_updates": True,
    "video_max_mb": 2000,
    "keep_recording_audio": True,
    "vocabulary": "",
    "translation_model": "madlad400-3b",
    "translation_cache": "",
    "translation_context": False,
    "translation_glossary": "",
    "guided_setup_done": False,
    "tools_expanded": False,
    "voice_choice": "auto",
    "speech_slow": False,
}


class SettingsStore:
    def __init__(self, path: Path | None = None):
        self.path = path or Path(user_config_dir("LocalTranscriberPro", "Vhaloo")) / "settings.json"
        self.first_run = not self.path.exists()
        self._lock = threading.RLock()
        self.data = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self.data.update(loaded)
                schema = bounded_int(loaded.get("schema_version"), 0, 0, 100)
                if (schema < 8
                        and loaded.get("preset") == "universal"
                        and loaded.get("model") == AUTO_MULTILINGUAL_MODEL_ID):
                    self.data["model"] = AUTO_MODEL_ID
                if "translation_target" not in loaded and loaded.get("translate") is True:
                    self.data["translation_target"] = "en"
                if loaded.get("preset") == "universal" and "chunk_seconds" not in loaded:
                    self.data["chunk_seconds"] = 12
                if self.data.get("window_geometry") == "1180x860":
                    self.data["window_geometry"] = "1220x940"
                self.data["schema_version"] = DEFAULTS["schema_version"]
                for key, choices in {
                    "ui_language": {"auto", "en", "fr"}, "ui_mode": {"simple", "advanced"},
                    "simple_quality": {"best", "fast"}, "device": {"auto", "cpu", "cpu-virtual", "cuda", "metal"},
                    "transcript_layout": {"blocks", "lines"},
                    "model": {AUTO_MODEL_ID, AUTO_FAST_MODEL_ID, AUTO_MULTILINGUAL_MODEL_ID, *MODEL_BY_ID},
                    "preset": {"files", "conference", "dictation", "link", "universal"},
                    "translation_target": set(LANGUAGE_BY_CODE),
                    "conversation_partner": {"auto", *LANGUAGE_BY_CODE},
                    "translation_third": {"none", *LANGUAGE_BY_CODE},
                    "translation_model": {"madlad400-3b", "madlad400-7b"},
                }.items():
                    if not isinstance(self.data.get(key), str) or self.data[key] not in choices:
                        self.data[key] = DEFAULTS[key]
                for key, default in DEFAULTS.items():
                    if isinstance(default, bool) and not isinstance(self.data.get(key), bool):
                        self.data[key] = default
                speaker_modes = loaded.get("speaker_detection_by_preset")
                if not isinstance(speaker_modes, dict):
                    speaker_modes = {}
                speaker_modes = {key: value for key, value in speaker_modes.items()
                                 if key in SPEAKER_DEFAULTS and isinstance(value, bool)}
                # Earlier versions had a shared switch and reset it on mode
                # changes. Preserve an existing opt-in without copying it to
                # other modes or confusing the old off value with an override.
                if schema < 11 and self.data["preset"] in SPEAKER_DEFAULTS and loaded.get("speaker_detection") is True:
                    speaker_modes.setdefault(self.data["preset"], True)
                self.data["speaker_detection_by_preset"] = speaker_modes
                self.data["chunk_seconds"] = bounded_int(self.data.get("chunk_seconds"), 30, 5, 60)
                if not isinstance(self.data.get("file_language_by_turn"), bool):
                    self.data["file_language_by_turn"] = True
                self.data["speaker_count"] = bounded_int(self.data.get("speaker_count"), 0, 0, 12)
                self.data["beam_size"] = bounded_int(self.data.get("beam_size"), 8, 1, 10)
                self.data["conversation_font_size"] = bounded_int(self.data.get("conversation_font_size"), 22, 14, 48)
                if self.data.get("video_max_mb") not in (512, 1000, 2000, 4000):
                    self.data["video_max_mb"] = DEFAULTS["video_max_mb"]
                if not isinstance(self.data.get("benchmarks"), dict):
                    self.data["benchmarks"] = {}
                if not isinstance(self.data.get("vocabulary"), str):
                    self.data["vocabulary"] = ""
                self.data["vocabulary"] = self.data["vocabulary"][:2000]
                for key in ("translation_glossary", "translation_cache"):
                    if not isinstance(self.data.get(key), str):
                        self.data[key] = ""
                    self.data[key] = self.data[key][:6000]
                voice = self.data.get("voice_choice")
                if not isinstance(voice, str) or len(voice) > 2048 or not (
                        voice == "auto" or voice.startswith(("local:", "system:"))):
                    self.data["voice_choice"] = "auto"
                for key in ("output_folder", "microphone", "spoken_language"):
                    if not isinstance(self.data.get(key), str) or not self.data[key].strip():
                        self.data[key] = DEFAULTS[key]
                if not re.fullmatch(r"auto|[a-z]{2,3}", self.data["spoken_language"]):
                    self.data["spoken_language"] = "auto"
                geometry = self.data.get("window_geometry")
                if not isinstance(geometry, str) or not re.fullmatch(r"\d+x\d+(?:[+-]\d+[+-]\d+)?", geometry):
                    self.data["window_geometry"] = DEFAULTS["window_geometry"]
        except (OSError, ValueError, TypeError):
            return

    def save(self) -> None:
        with self._lock:
            atomic_write_text(self.path, json.dumps(self.data, indent=2, ensure_ascii=False))

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, DEFAULTS.get(key, default))

    def set(self, key: str, value: Any, save: bool = False) -> None:
        with self._lock:
            self.data[key] = value
            if save:
                self.save()

    def update(self, values: dict[str, Any], save: bool = False) -> None:
        with self._lock:
            self.data.update(values)
            if save:
                self.save()
