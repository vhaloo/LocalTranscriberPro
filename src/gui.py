"""Local Transcriber Pro desktop interface."""

from __future__ import annotations

import json
import logging
import os
import platform
import queue
import sqlite3
import subprocess
import threading
import time
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk
from platformdirs import user_cache_dir, user_data_dir

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD

    HAS_DND = True
except ImportError:
    HAS_DND = False
    DND_FILES = ""

    class TkinterDnD:
        class DnDWrapper:
            pass


from src import __version__
from src.audio import AudioRecorder
from src.click_speech import insert_speech_line, speech_language
from src.conversation_ui import ConversationMixin
from src.diarizer import Diarizer
from src.editing import apply_text_edits
from src.estimator import TimeEstimator, format_duration
from src.exports import write_bundle, write_export
from src.hardware import HardwareProfile, ModelCompatibility, detect_hardware
from src.history import HistoryStore, SessionRecord
from src.i18n import Translator
from src.jobs import JobCancelled, check_cancelled
from src.media import RecordingSpool, collect_media_paths
from src.models import (
    AUTO_FAST_MODEL_ID,
    AUTO_MODEL_ID,
    AUTO_MULTILINGUAL_MODEL_ID,
    get_model,
    model_capability_text,
    model_id_from_label,
    model_label,
    model_requirement_text,
    ranked_models,
)
from src.recording_ui import RecordingMixin
from src.segments import shift_segments, validate_segments
from src.session import SessionController, identified
from src.settings import SettingsStore, bounded_int, ensure_output_folder, speaker_detection_for
from src.tooltip import ToolTip
from src.transcriber import EngineStatus, TranscriberEngine, TranscriptionOptions
from src.transcript_format import TranscriptFormat, format_segment, format_transcript, plain_segments
from src.translation_ui import render_conversation
from src.ui_lifecycle import ManagedToplevel, cancel_widget_timers
from src.update_ui import UpdatesMixin
from src.utils import (
    atomic_write_text,
    create_srt_content,
    format_timestamp,
    timestamped_name,
)
from src.workspace_ui import WorkspaceMixin
from src.youtube_utils import (
    VideoDownloadError,
    cleanup_online_audio,
    download_youtube_audio,
    is_supported_url,
)

APP_VERSION = __version__
DEV_CREDIT = "Vhaloo"

BACKGROUND = "#08101F"
PANEL = "#111C32"
PANEL_ALT = "#16233D"
TEXT = "#F5F7FB"
MUTED = "#9AA8BE"
ACCENT = "#5EE4B7"
ACCENT_DARK = "#2BB98D"
BLUE = "#65A8FF"
RED = "#F06878"
AMBER = "#F3C969"

AUDIO_VIDEO_EXTENSIONS = {
    ".mp3",
    ".wav",
    ".m4a",
    ".aac",
    ".flac",
    ".ogg",
    ".opus",
    ".wma",
    ".mp4",
    ".mkv",
    ".mov",
    ".avi",
    ".webm",
    ".flv",
    ".wmv",
    ".m4v",
    ".mpeg",
    ".mpg",
}
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".wmv", ".m4v", ".mpeg", ".mpg"}


def compatibility_text(t: Translator, compatibility: ModelCompatibility) -> str:
    if compatibility.supported:
        if compatibility.reason_code == "cpu_virtual":
            return t("cpu_virtual_ready")
        return t("model_ready_on", device=compatibility.device.upper())
    if compatibility.reason_code in {"cpu_runtime", "gpu_runtime", "model_runtime"}:
        return t(f"compat_{compatibility.reason_code}")
    return t(
        f"compat_{compatibility.reason_code}",
        required=compatibility.required,
        detected=compatibility.detected,
    )

LANGUAGE_OPTIONS = {
    "auto": ("Detect automatically", "Détection automatique"),
    "fr": ("French", "Français"),
    "en": ("English", "Anglais"),
    "es": ("Spanish", "Espagnol"),
    "de": ("German", "Allemand"),
    "it": ("Italian", "Italien"),
    "pt": ("Portuguese", "Portugais"),
    "nl": ("Dutch", "Néerlandais"),
    "pl": ("Polish", "Polonais"),
    "ru": ("Russian", "Russe"),
    "uk": ("Ukrainian", "Ukrainien"),
    "ar": ("Arabic", "Arabe"),
    "zh": ("Chinese", "Chinois"),
    "ja": ("Japanese", "Japonais"),
    "ko": ("Korean", "Coréen"),
    "hi": ("Hindi", "Hindi"),
    "tr": ("Turkish", "Turc"),
    "sv": ("Swedish", "Suédois"),
}


class HelpDialog(ManagedToplevel):
    def __init__(self, parent: TranscriberApp):
        super().__init__(parent)
        self.t = parent.t
        self.title(self.t("help"))
        self.geometry("720x560")
        self.transient(parent)
        self.grab_set()
        self.configure(fg_color=BACKGROUND)

        ctk.CTkLabel(
            self,
            text=f"Local Transcriber Pro {APP_VERSION}",
            font=("Segoe UI", 25, "bold"),
            text_color=TEXT,
        ).pack(anchor="w", padx=28, pady=(26, 8))
        ctk.CTkLabel(
            self,
            text=self.t("about_help"),
            justify="left",
            wraplength=650,
            font=("Segoe UI", 14),
            text_color=MUTED,
        ).pack(anchor="w", padx=28, pady=(0, 18))

        guide = ctk.CTkScrollableFrame(self, fg_color=PANEL, corner_radius=18)
        guide.pack(fill="both", expand=True, padx=28, pady=(0, 18))
        items = [
            ("setup_open", "setup_subtitle"),
            ("ui_language_setting", "ui_language_help"),
            ("workspace_step_source", "workspace_quick_guide"),
            ("task_universal", "task_universal_help"),
            ("workspace_find", "workspace_search_help"),
            ("settings", "workspace_settings_help"),
            ("task_files", "task_files_help"),
            ("task_conference", "task_conference_help"),
            ("task_dictation", "task_dictation_help"),
            ("task_link", "task_link_help"),
            ("model", "workspace_openai_policy"),
            ("first_run", "first_run"),
        ]
        for title_key, body_key in items:
            ctk.CTkLabel(
                guide,
                text=self.t(title_key),
                font=("Segoe UI", 15, "bold"),
                text_color=TEXT,
                anchor="w",
            ).pack(fill="x", padx=18, pady=(14, 2))
            ctk.CTkLabel(
                guide,
                text=self.t(body_key),
                font=("Segoe UI", 13),
                text_color=MUTED,
                justify="left",
                wraplength=620,
                anchor="w",
            ).pack(fill="x", padx=18, pady=(0, 8))
        ctk.CTkButton(
            self,
            text=self.t("close"),
            command=self.destroy,
            fg_color=ACCENT_DARK,
            hover_color=ACCENT,
        ).pack(pady=(0, 22))


class HistoryDialog(ManagedToplevel):
    """Review every completed session without exposing database details."""

    def __init__(self, parent: TranscriberApp):
        super().__init__(parent)
        self.parent_app = parent
        self.t = parent.t
        self.title(self.t("history"))
        self.geometry("900x680")
        self.minsize(760, 520)
        self.transient(parent)
        self.grab_set()
        self.configure(fg_color=BACKGROUND)

        heading = ctk.CTkFrame(self, fg_color="transparent")
        heading.pack(fill="x", padx=28, pady=(24, 10))
        ctk.CTkLabel(
            heading,
            text=self.t("history"),
            font=("Segoe UI", 25, "bold"),
            text_color=TEXT,
        ).pack(side="left")
        ctk.CTkButton(
            heading,
            text=self.t("open_transcriptions_folder"),
            command=lambda: parent.open_file_safe(parent.output_folder),
            fg_color=PANEL_ALT,
            hover_color="#233654",
            cursor="hand2",
        ).pack(side="right")
        ctk.CTkLabel(
            self,
            text=self.t("history_help", path=parent.output_folder),
            font=("Segoe UI", 12),
            text_color=MUTED,
            justify="left",
            wraplength=820,
        ).pack(anchor="w", padx=28, pady=(0, 12))

        self.query = ctk.CTkEntry(self, placeholder_text=self.t("history_filter"), height=36, fg_color=PANEL_ALT)
        self.query.pack(fill="x", padx=28, pady=(0, 12))
        ToolTip(self.query, self.t("history_filter_help"))
        self.lookup = threading.Event()
        self.pending_lookup = None
        self.all_records = None
        self.query.bind("<KeyRelease>", self._schedule_lookup)
        scroll = ctk.CTkScrollableFrame(self, fg_color=PANEL, corner_radius=18)
        scroll.pack(fill="both", expand=True, padx=28, pady=(0, 14))
        self.results = scroll
        self.loading = ctk.CTkLabel(scroll, text=self.t("history_loading"), text_color=MUTED)
        self.loading.pack(padx=22, pady=28)
        self.records: list[SessionRecord] = []
        self.shown = 0
        self.more = ctk.CTkButton(scroll, text=self.t("history_more"), command=self._show_more, fg_color=PANEL_ALT)
        ctk.CTkButton(
            self,
            text=self.t("close"),
            command=self.destroy,
            width=120,
            fg_color=ACCENT_DARK,
            hover_color=ACCENT,
            cursor="hand2",
        ).pack(pady=(0, 20))
        folder = parent.output_folder
        index_legacy = not parent.busy and not parent.recorder.recording

        def load():
            if index_legacy:
                try:
                    parent.history.index_existing(folder)
                except (OSError, sqlite3.Error):
                    logging.warning("Could not check the export folder for older sessions", exc_info=True)
            try:
                records = parent.history.list_sessions(limit=-1)
            except sqlite3.Error:
                logging.exception("Could not read transcription history")
                records = None
            parent._safe_ui(self._display_records, records)

        threading.Thread(target=load, name="transcription-history", daemon=True).start()

    def _display_records(self, records: list[SessionRecord] | None) -> None:
        if not self.winfo_exists():
            return
        if not records:
            self.loading.configure(text=self.t("history_empty" if records == [] else "history_unavailable"))
            return
        self.all_records = records
        self._schedule_lookup()

    def destroy(self):
        self.lookup.set()
        super().destroy()

    def _schedule_lookup(self, _event=None):
        if self.all_records is None:
            return
        self.lookup.set()
        if self.pending_lookup is not None:
            self.after_cancel(self.pending_lookup)
        self.pending_lookup = self.after(250 if self.query.get() else 1, self._lookup)

    def _lookup(self):
        from src.history import search_sessions

        self.pending_lookup = None
        query = self.query.get().strip()
        cancel = self.lookup = threading.Event()
        self.loading.configure(text=self.t("history_loading"))
        self.loading.pack(pady=15)

        def work():
            rows = search_sessions(self.all_records, query, cancel)
            if not cancel.is_set():
                self.parent_app._safe_ui(self._show_matches, rows, cancel)

        threading.Thread(target=work, name="local-history-search", daemon=True).start()

    def _show_matches(self, rows, cancel):
        if cancel.is_set() or not self.winfo_exists():
            return
        for row in self.results.winfo_children():
            if row not in (self.more, self.loading):
                cancel_widget_timers(row)
                row.destroy()
        self.results._parent_canvas.yview_moveto(0)
        self.shown = 0
        self.records = rows
        self._show_more()
        if rows:
            self.loading.pack_forget()
        else:
            self.loading.configure(text=self.t("history_zero"))

    def _show_more(self) -> None:
        self.more.pack_forget()
        page = self.records[self.shown:self.shown + 15]
        for record in page:
            self._add_record(self.results, record)
        self.shown += len(page)
        if self.shown < len(self.records):
            self.more.pack(padx=20, pady=14)

    def _add_record(self, parent: ctk.CTkScrollableFrame, record: SessionRecord) -> None:
        row = ctk.CTkFrame(parent, fg_color=PANEL_ALT, corner_radius=14)
        row.pack(fill="x", padx=8, pady=6)
        text = ctk.CTkFrame(row, fg_color="transparent")
        text.pack(side="left", fill="both", expand=True, padx=15, pady=12)
        try:
            created = time.strftime("%Y-%m-%d  %H:%M", time.localtime(time.mktime(time.strptime(record.created_at[:19], "%Y-%m-%dT%H:%M:%S"))))
        except ValueError:
            created = record.created_at[:16].replace("T", "  ")
        ctk.CTkLabel(
            text,
            text=f"{record.title}  •  {created}",
            font=("Segoe UI", 14, "bold"),
            text_color=TEXT,
            anchor="w",
        ).pack(fill="x")
        meta = self.t(
            "history_meta",
            task=self.t(f"workspace_task_{record.task}") if record.task in {"files", "conference", "dictation", "link", "universal"} else self.t("history_legacy"),
            duration=format_duration(record.duration_seconds),
            words=record.word_count,
            model=record.model or "—",
        )
        ctk.CTkLabel(
            text,
            text=meta,
            font=("Segoe UI", 11),
            text_color=ACCENT,
            anchor="w",
        ).pack(fill="x", pady=(3, 0))
        ctk.CTkLabel(
            text,
            text=record.preview or self.t("history_no_preview"),
            font=("Segoe UI", 11),
            text_color=MUTED,
            justify="left",
            wraplength=580,
            anchor="w",
        ).pack(fill="x", pady=(4, 0))
        buttons = ctk.CTkFrame(row, fg_color="transparent")
        buttons.pack(side="right", padx=12)
        available = Path(record.text_path).exists()
        ctk.CTkButton(
            buttons,
            text=self.t("history_load"),
            width=96,
            state="normal" if Path(record.json_path).exists() else "disabled",
            command=lambda: self._load(record),
            fg_color=ACCENT_DARK,
            hover_color=ACCENT,
            cursor="hand2",
        ).pack(pady=(8, 4))
        ctk.CTkButton(
            buttons,
            text=self.t("history_open"),
            width=96,
            state="normal" if available else "disabled",
            command=lambda: self.parent_app.open_file_safe(Path(record.text_path)),
            fg_color=BLUE,
            hover_color="#86BBFF",
            text_color="#07111F",
            cursor="hand2",
        ).pack(pady=(4, 8))

    def _load(self, record: SessionRecord) -> None:
        self.parent_app.load_history_session(record)
        self.destroy()


class HardwareDialog(ManagedToplevel):
    def __init__(self, parent: TranscriberApp):
        super().__init__(parent)
        self.t = parent.t
        profile = parent.hardware
        self.title(self.t("hardware_title"))
        self.geometry("720x570")
        self.transient(parent)
        self.grab_set()
        self.configure(fg_color=BACKGROUND)

        ctk.CTkLabel(
            self,
            text=self.t("hardware_title"),
            font=("Segoe UI", 25, "bold"),
            text_color=TEXT,
        ).pack(anchor="w", padx=28, pady=(26, 10))
        summary = self.t(
            "hardware_summary",
            os=f"{profile.os_name} {profile.os_version} ({profile.architecture})",
            cpu=profile.cpu_name,
            ram=profile.ram_gb,
            gpu=profile.gpu_name or "CPU",
        )
        ctk.CTkLabel(
            self,
            text=summary,
            font=("Segoe UI", 14),
            text_color=MUTED,
            justify="left",
            wraplength=620,
        ).pack(anchor="w", padx=28, pady=(0, 18))

        status_key = (
            "hardware_gpu_ok"
            if profile.gpu_available
            else ("hardware_gpu_missing" if profile.nvidia_detected else "hardware_cpu_ok")
        )
        status = ctk.CTkFrame(self, fg_color=PANEL, corner_radius=16)
        status.pack(fill="x", padx=28, pady=6)
        ctk.CTkLabel(
            status,
            text=self.t(status_key),
            font=("Segoe UI", 14, "bold"),
            text_color=ACCENT if profile.gpu_available else AMBER,
            wraplength=580,
            justify="left",
        ).pack(anchor="w", padx=18, pady=(16, 8))
        ctk.CTkLabel(
            status,
            text=self.t(
                "recommended_model",
                model=profile.recommended_model(cached_model_ids=parent.engine.cached_model_ids()),
            ),
            font=("Segoe UI", 13),
            text_color=TEXT,
        ).pack(anchor="w", padx=18, pady=3)
        resources = self.t(
            "hardware_resources",
            available=profile.effective_available_ram_gb,
            total=profile.ram_gb,
            disk=profile.disk_free_gb,
            vram_free=profile.effective_free_vram_gb,
            vram_total=profile.gpu_vram_gb,
        )
        ctk.CTkLabel(
            status,
            text=resources,
            font=("Segoe UI", 12),
            text_color=MUTED,
            justify="left",
        ).pack(anchor="w", padx=18, pady=(8, 2))
        details = (
            f"CTranslate2 CUDA: {'yes' if profile.ctranslate_cuda else 'no'}   •   "
            f"PyTorch CUDA: {'yes' if profile.torch_cuda else 'no'}\n"
            f"MLX: {'yes' if profile.mlx_available else 'no'}   •   "
            f"PyTorch MPS: {'yes' if profile.torch_mps else 'no'}"
        )
        ctk.CTkLabel(
            status,
            text=details,
            font=("Consolas", 12),
            text_color=MUTED,
            justify="left",
        ).pack(anchor="w", padx=18, pady=(8, 16))
        ctk.CTkLabel(
            self,
            text=self.t("hardware_safety_explainer"),
            font=("Segoe UI", 12),
            text_color=MUTED,
            justify="left",
            wraplength=650,
        ).pack(anchor="w", padx=28, pady=(12, 4))
        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.pack(fill="x", padx=28, pady=18)
        ctk.CTkButton(
            buttons,
            text=self.t("model_requirements"),
            command=lambda: (self.destroy(), ModelSelectorDialog(parent)),
            fg_color=BLUE,
            hover_color="#86BBFF",
            text_color="#07111F",
        ).pack(side="left")
        ctk.CTkButton(
            buttons,
            text=self.t("close"),
            command=self.destroy,
            fg_color=ACCENT_DARK,
            hover_color=ACCENT,
        ).pack(side="right")


class ModelSelectorDialog(ManagedToplevel):
    """Select, download or remove individual models without loading their weights."""

    def __init__(self, parent: TranscriberApp):
        super().__init__(parent)
        self.parent_app = parent
        self.t = parent.t
        self.cached = parent.engine.cached_model_ids()
        self.download_cancel = None
        self.download_worker = None
        self.closed = False
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        parent.hardware.refresh_resources()
        self.title(self.t("model_requirements"))
        self.geometry(f"{min(1180, parent.winfo_screenwidth() - 40)}x760")
        self.minsize(min(1040, parent.winfo_screenwidth() - 40), 580)
        self.transient(parent)
        self.grab_set()
        self.configure(fg_color=BACKGROUND)

        ctk.CTkLabel(
            self,
            text=self.t("model_requirements"),
            font=("Segoe UI", 25, "bold"),
            text_color=TEXT,
        ).pack(anchor="w", padx=28, pady=(24, 4))
        ctk.CTkLabel(
            self,
            text=self.t("model_requirements_help"),
            font=("Segoe UI", 13),
            text_color=MUTED,
            justify="left",
            wraplength=960,
        ).pack(anchor="w", padx=28, pady=(0, 12))

        self.scroll = ctk.CTkScrollableFrame(self, fg_color=PANEL, corner_radius=18)
        self.scroll.pack(fill="both", expand=True, padx=28, pady=4)
        self.action_label = ctk.CTkLabel(self, text=self.t("model_download_help"), wraplength=1040,
                                       text_color=MUTED, justify="left")
        self.action_label.pack(fill="x", padx=28, pady=6)
        self.download_progress = ctk.CTkProgressBar(self, mode="determinate", height=4)
        self.download_progress.pack(fill="x", padx=28, pady=(0, 4))
        self.download_progress.set(0)
        self.download_cancel_button = ctk.CTkButton(self, text=self.t("model_cancel_download"), state="disabled",
            command=self.cancel_download, width=220)
        self.download_cancel_button.pack(pady=(0, 4))
        self.refresh()

        ctk.CTkButton(self, text=self.t("close"), command=self.destroy, fg_color=ACCENT_DARK,
                      hover_color=ACCENT, width=120).pack(pady=(4, 14))

    def refresh(self):
        from src.model_store import ModelStore
        self.store = ModelStore.from_engine(self.parent_app.engine, self.parent_app.selected_device)
        self.entries = self.store.entries()
        self.model_rows = {}
        self.cached = self.parent_app.engine.cached_model_ids()
        for widget in self.scroll.winfo_children():
            widget.destroy()
        self._add_auto_row()
        self._add_auto_row(AUTO_FAST_MODEL_ID)
        self._add_auto_row(AUTO_MULTILINGUAL_MODEL_ID)
        for spec in ranked_models():
            self._add_model_row(spec.model_id)

    def _add_auto_row(self, profile_id: str = AUTO_MODEL_ID) -> None:
        recommended = self.parent_app.hardware.resolve_model(
            profile_id, self.parent_app.selected_device, self.cached,
            self.parent_app.selected_language,
            "transcribe",
        )
        selection = self.parent_app.hardware.selection_compatibility(
            profile_id, self.parent_app.selected_device, self.cached,
            self.parent_app.selected_language,
        )
        supported = selection.supported
        selected = self.parent_app.selected_model_id == profile_id
        row = ctk.CTkFrame(
            self.scroll,
            fg_color="#14372F" if selected else PANEL_ALT,
            corner_radius=14,
            border_width=1,
            border_color=ACCENT if selected else "#2A3C5E",
        )
        row.pack(fill="x", padx=8, pady=(8, 5))
        row.grid_columnconfigure(0, weight=1)
        text = ctk.CTkFrame(row, fg_color="transparent")
        text.grid(row=0, column=0, sticky="nsew", padx=15, pady=12)
        ctk.CTkLabel(
            text,
            text=model_label(profile_id, self.t.language),
            font=("Segoe UI", 14, "bold"),
            text_color=TEXT,
        ).pack(anchor="w")
        ctk.CTkLabel(
            text,
            text=self.t("auto_multilingual_will_use" if profile_id == AUTO_MULTILINGUAL_MODEL_ID else (
                "auto_fast_will_use" if profile_id == AUTO_FAST_MODEL_ID else "auto_will_use"), model=recommended)
                 + ("\n" + self.t("cpu_virtual_ready") if selection.reason_code == "cpu_virtual" else ""),
            font=("Segoe UI", 12),
            text_color=ACCENT if supported else RED,
        ).pack(anchor="w", pady=(3, 0))
        self._add_scores(row, recommended)
        ctk.CTkButton(
            row,
            text=self.t("selected" if selected else "select"),
            width=112,
            state="disabled" if selected or not supported else "normal",
            fg_color=ACCENT_DARK,
            hover_color=ACCENT,
            command=lambda: self._select(profile_id),
        ).grid(row=0, column=4, padx=14)

    def _add_scores(self, row: ctk.CTkFrame, model_id: str) -> None:
        spec = get_model(model_id)
        for column, label, score, color in (
            (1, self.t("model_precision_score"), spec.multilingual_score, ACCENT),
            (2, self.t("model_speed_score"), spec.relative_speed_score, BLUE),
            (3, self.t("model_coverage_score"), spec.coverage_score, AMBER),
        ):
            cell = ctk.CTkFrame(row, fg_color="transparent", width=100)
            cell.grid(row=0, column=column, padx=5, pady=12)
            ctk.CTkLabel(cell, text=label, font=("Segoe UI", 11), text_color=MUTED).pack()
            value = f"{score:.1f}/10" if score is not None else self.t("model_english_only_score")
            ctk.CTkLabel(cell, text=value, font=("Segoe UI", 18, "bold"), text_color=color).pack(pady=(3, 4))
            if score is not None:
                bar = ctk.CTkProgressBar(cell, width=100, height=5, progress_color=color)
                bar.set(score / 10)
                bar.pack()
            if column == 3:
                ctk.CTkLabel(cell, text=self.t("model_languages", count=spec.language_count),
                             font=("Segoe UI", 10), text_color=MUTED).pack(pady=(3, 0))

    def _add_model_row(self, model_id: str) -> None:
        compatibility = self.parent_app.hardware.model_compatibility(
            model_id,
            self.parent_app.selected_device,
            model_id in self.cached,
        )
        selected = self.parent_app.selected_model_id == model_id
        row = ctk.CTkFrame(
            self.scroll,
            fg_color="#14372F" if selected else (PANEL_ALT if compatibility.supported else "#111827"),
            corner_radius=14,
            border_width=1,
            border_color=ACCENT if selected else ("#2A3C5E" if compatibility.supported else "#222C3E"),
        )
        row.pack(fill="x", padx=8, pady=5)
        self.model_rows[model_id] = row
        row.grid_columnconfigure(0, weight=1)
        text = ctk.CTkFrame(row, fg_color="transparent")
        text.grid(row=0, column=0, sticky="nsew", padx=15, pady=11)
        ctk.CTkLabel(
            text,
            text=model_label(model_id, self.t.language),
            font=("Segoe UI", 14, "bold"),
            text_color=TEXT if compatibility.supported else "#69768B",
            wraplength=450,
            justify="left",
        ).pack(anchor="w")
        ctk.CTkLabel(
            text,
            text=model_capability_text(model_id, self.t.language),
            font=("Segoe UI", 11),
            text_color=MUTED,
        ).pack(anchor="w", pady=(2, 0))
        ctk.CTkLabel(
            text,
            text=model_requirement_text(model_id, self.t.language),
            font=("Segoe UI", 11),
            text_color=MUTED if compatibility.supported else "#596579",
            wraplength=520,
            justify="left",
        ).pack(anchor="w", pady=(2, 0))
        ctk.CTkLabel(
            text,
            text=compatibility_text(self.t, compatibility),
            font=("Segoe UI", 11, "bold"),
            text_color=ACCENT if compatibility.supported else AMBER,
        ).pack(anchor="w", pady=(3, 0))
        self._add_scores(row, model_id)
        present = any(entry["model_id"] == model_id for entry in self.entries)
        ctk.CTkLabel(text, text=self.t("model_on_disk" if model_id in self.cached else
                        "model_partial" if present else "model_missing"),
                     text_color=ACCENT if model_id in self.cached else MUTED,
                     font=("Segoe UI", 11)).pack(anchor="w", pady=(3, 0))
        virtual = (not compatibility.supported and compatibility.reason_code in {"ram", "available_ram"}
                   and self.parent_app.hardware.model_compatibility(model_id, "cpu-virtual", model_id in self.cached).supported)
        actions = ctk.CTkFrame(row, fg_color="transparent")
        actions.grid(row=0, column=4, padx=12, pady=10)
        ctk.CTkButton(
            actions,
            text=self.t("cpu_virtual_select" if virtual else "selected" if selected else ("select" if compatibility.supported else "unavailable")),
            width=112,
            state="normal" if virtual else "disabled" if selected or not compatibility.supported else "normal",
            fg_color=ACCENT_DARK if compatibility.supported else "#293244",
            hover_color=ACCENT,
            text_color_disabled="#647084",
            command=lambda value=model_id, force=virtual: self._select(value, force),
        ).pack(pady=3)
        ctk.CTkButton(actions, text=self.t("model_download"), width=112,
            state="disabled" if model_id in self.cached else "normal", fg_color="#244D78",
            command=lambda value=model_id: self.download(value)).pack(pady=3)
        ctk.CTkButton(actions, text=self.t("delete"), width=112, fg_color="#793548",
            state="normal" if present else "disabled",
            command=lambda value=model_id: self.delete_model(value)).pack(pady=3)

    def _busy(self):
        app = self.parent_app
        return (app.busy or app.recorder.recording or app.model_preloading
                or self.download_cancel is not None or getattr(app, "model_download_cancel", None) is not None)

    def download(self, model_id):
        if self._busy():
            messagebox.showinfo(self.t("model_manager"), self.t("model_delete_busy"), parent=self)
            return
        from src.cpu_worker import CPUWorkerClient
        cancel = self.download_cancel = threading.Event()
        app = self.parent_app
        app.model_download_cancel = cancel
        self.download_cancel_button.configure(state="normal")
        self.download_progress.configure(mode="indeterminate")
        self.download_progress.start()
        self.action_label.configure(text=self.t("model_download_running", model=model_id), text_color=ACCENT)
        store = self.store

        def work():
            client, error = None, None
            try:
                check_cancelled(cancel)
                client = self.download_worker = CPUWorkerClient()
                app.model_download_worker = client
                client.call("download_model", {"model": model_id, "cache": str(store.root),
                            "prefer_mlx": store.prefer_mlx, "omnilingual_root": str(store.omnilingual_root)}, cancel_event=cancel)
            except Exception as caught:
                error = caught
            finally:
                if client is not None:
                    client.close()
                self.download_worker = None
                app.model_download_worker = None
                app.model_download_cancel = None
            app._safe_ui(self._download_done, model_id, error)

        thread = threading.Thread(target=work, name="selected-model-download", daemon=True)
        app.tool_threads = [item for item in app.tool_threads if item.is_alive()]
        app.tool_threads.append(thread)
        thread.start()

    def _download_done(self, model_id, error):
        if self.closed:
            return
        self.download_cancel = None
        self.download_cancel_button.configure(state="disabled")
        self.download_progress.stop()
        self.download_progress.configure(mode="determinate")
        self.download_progress.set(0 if error else 1)
        self.action_label.configure(text=self.t("job_cancelled") if isinstance(error, JobCancelled) else
            self.t("model_download_failed", error=error) if error else self.t("model_download_done", model=model_id),
            text_color=AMBER if error else ACCENT)
        self.refresh()
        self.parent_app.preload_selected_model()

    def cancel_download(self):
        if getattr(self, "download_cancel", None) is not None:
            self.download_cancel.set()
        if getattr(self, "download_worker", None) is not None:
            self.download_worker.close()

    def delete_model(self, model_id):
        if self._busy():
            messagebox.showinfo(self.t("model_manager"), self.t("model_delete_busy"), parent=self)
            return
        entries = self.store.model_entries(model_id, measure=True)
        if not entries:
            self.refresh()
            return
        detail = "\n".join(f"{entry['size']} · {entry['path']}" for entry in entries)
        if not messagebox.askyesno(self.t("model_manager"),
                self.t("model_remove_question", model=model_id, details=detail), parent=self):
            return
        app = self.parent_app
        app._cancel_gpu_preload()
        if app.engine.model_name == model_id:
            app.engine.unload_model()
            app.last_engine_status = None
        success = all([app.engine.delete_model_file(entry["path"]) for entry in entries])
        self.refresh()
        app.preload_selected_model()
        self.action_label.configure(text=self.t("model_remove_done" if success else "model_remove_failed"),
                                   text_color=ACCENT if success else AMBER)

    def destroy(self):
        if getattr(self, "closed", False):
            return
        self.closed = True
        self.cancel_download()
        super().destroy()

    def _select(self, model_id: str, virtual: bool = False) -> None:
        if virtual:
            self.parent_app.selected_device = "cpu-virtual"
        self.parent_app._select_model(model_id)
        if virtual:
            self.parent_app._sync_device_control()
        self.destroy()


class ModelManagerDialog(ManagedToplevel):
    def __init__(self, parent: TranscriberApp):
        super().__init__(parent)
        self.parent_app = parent
        self.t = parent.t
        self.title(self.t("model_manager"))
        self.geometry("680x500")
        self.transient(parent)
        self.grab_set()
        self.configure(fg_color=BACKGROUND)
        ctk.CTkLabel(
            self,
            text=self.t("model_manager"),
            font=("Segoe UI", 23, "bold"),
            text_color=TEXT,
        ).pack(anchor="w", padx=26, pady=(24, 10))
        self.scroll = ctk.CTkScrollableFrame(self, fg_color=PANEL, corner_radius=16)
        self.scroll.pack(fill="both", expand=True, padx=26, pady=8)
        self.refresh()
        ctk.CTkButton(self, text=self.t("model_browse_download"),
                      command=lambda: (self.destroy(), ModelSelectorDialog(parent))).pack(pady=4)
        ctk.CTkButton(
            self,
            text=self.t("close"),
            command=self.destroy,
            fg_color=ACCENT_DARK,
            hover_color=ACCENT,
        ).pack(pady=(8, 22))

    def refresh(self) -> None:
        for widget in self.scroll.winfo_children():
            widget.destroy()
        models = self.parent_app.engine.get_downloaded_models()
        if not models:
            ctk.CTkLabel(
                self.scroll,
                text=self.t("empty_models"),
                text_color=MUTED,
                font=("Segoe UI", 14),
            ).pack(pady=30)
            return
        for item in models:
            row = ctk.CTkFrame(self.scroll, fg_color=PANEL_ALT, corner_radius=12)
            row.pack(fill="x", padx=8, pady=6)
            ctk.CTkLabel(
                row,
                text=f"{item['name']}\n{item['size']}",
                font=("Segoe UI", 13),
                text_color=TEXT,
                justify="left",
            ).pack(side="left", padx=14, pady=12)
            ctk.CTkButton(
                row,
                text=self.t("delete"),
                width=90,
                fg_color=RED,
                hover_color="#D94F60",
                command=lambda path=item["path"]: self.delete(path),
            ).pack(side="right", padx=12)

    def delete(self, path: str) -> None:
        if (self.parent_app.busy or self.parent_app.recorder.recording or self.parent_app.model_preloading
                or getattr(self.parent_app, "model_download_cancel", None) is not None):
            messagebox.showinfo(self.t("model_manager"), self.t("model_delete_busy"), parent=self)
            return
        if not messagebox.askyesno(self.t("model_manager"), self.t("confirm_delete"), parent=self):
            return
        self.parent_app._cancel_gpu_preload()
        self.parent_app.engine.unload_model()
        self.parent_app.last_engine_status = None
        if self.parent_app.engine.delete_model_file(path):
            self.refresh()
            self.parent_app.preload_selected_model()
        else:
            messagebox.showerror(self.t("error"), self.t("job_error", error=path), parent=self)


class TranscriberApp(WorkspaceMixin, RecordingMixin, ConversationMixin, UpdatesMixin, ctk.CTk, TkinterDnD.DnDWrapper):
    def __init__(
        self,
        hardware: HardwareProfile | None = None,
        engine: TranscriberEngine | None = None,
        preloaded_status: EngineStatus | None = None,
        settings: SettingsStore | None = None,
        history: HistoryStore | None = None,
        show_onboarding: bool | None = None,
    ):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")
        self.configure(fg_color=BACKGROUND)

        self.settings = settings or SettingsStore()
        self._show_onboarding = (show_onboarding if show_onboarding is not None else
                                 settings is None and history is None and self.settings.first_run)
        self.t = Translator(self.settings.get("ui_language"))
        self.hardware: HardwareProfile = hardware or detect_hardware()
        self.engine = engine or TranscriberEngine(self.hardware)
        self.estimator = TimeEstimator(self.settings.get("benchmarks", {}))
        self.recorder = AudioRecorder()
        self.diarizer = Diarizer()
        self.output_folder = ensure_output_folder(self.settings.get("output_folder"))
        self.settings.set("output_folder", str(self.output_folder))
        self.history = history or HistoryStore()

        self.ui_mode = self.settings.get("ui_mode", "simple")
        self.simple_quality = self.settings.get("simple_quality", "best")
        self.saved_microphone = self.settings.get("microphone", "auto")
        self.preset = self.settings.get("preset", "files")
        self.selected_model_id = self.settings.get("model", AUTO_MODEL_ID)
        self.selected_device = self.settings.get("device", "auto")
        self.selected_language = self.settings.get("spoken_language", "auto")
        self.transcript_layout = self.settings.get("transcript_layout", "blocks")
        self.show_timestamps = bool(self.settings.get("show_timestamps", True))
        self.show_duration = bool(self.settings.get("show_duration", False))
        self.maximum_quality_beam = (
            8
            if self.hardware.ram_gb >= 8 and self.hardware.effective_available_ram_gb >= 4
            else 5
        )
        self.maximum_quality_chunk = 30 if self.hardware.ram_gb >= 6 else 20
        if self.preset == "universal":
            self.selected_model_id = self.settings.get("model", AUTO_MODEL_ID)
            self.selected_language = "auto"
        available_devices = {"auto", "cpu", "cpu-virtual"}
        if self.hardware.ctranslate_cuda or self.hardware.torch_cuda:
            available_devices.add("cuda")
        if self.hardware.mlx_available or self.hardware.torch_mps:
            available_devices.add("metal")
        if self.selected_device not in available_devices:
            self.selected_device = "auto"
        cached_models = self.engine.cached_model_ids()
        if self.selected_model_id not in {AUTO_MODEL_ID, AUTO_FAST_MODEL_ID, AUTO_MULTILINGUAL_MODEL_ID} and not self.hardware.model_compatibility(
            self.selected_model_id,
            self.selected_device,
            self.selected_model_id in cached_models,
        ).supported:
            self.selected_model_id = AUTO_MODEL_ID
            self.simple_quality = "best"
        self.hardware_ready = self.hardware.has_safe_model(self.selected_device, cached_models)
        self.pending_files: list[str] = []
        self.video_cookies_file = ""
        self.document_revision = 0
        self.transcript_data: list[dict[str, Any]] = []
        self.recording_spool: RecordingSpool | None = None
        self.recording_offset = 0.0
        self.running = True
        self.closing = False
        self.update_checking = False
        self.cancel_event = threading.Event()
        self.preload_cancel = threading.Event()
        self.ui_tasks: queue.Queue = queue.Queue()
        self.worker_thread: threading.Thread | None = None
        self._rendered_text = ""
        self.busy = False
        self.job_started = 0.0
        self.estimated_job_seconds = 0.0
        self._last_progress = 0.0
        self.microphone_auto_selected = False
        self.selected_microphone_name = ""
        self.last_engine_status = preloaded_status
        self.preload_generation = 0
        self.model_preloading = False
        self.preload_threads = []
        self.gpu_preload_timer = None
        self.gpu_preload_cancel = None
        self.gpu_preload_key = None
        self.gpu_retry = 0
        self.active_recording_base: Path | None = None
        self.translation_target = self.settings.get("translation_target", "fr" if self.t.language == "fr" else "en")
        self.conversation_partner = self.settings.get("conversation_partner", "auto")
        self.translation_third = self.settings.get("translation_third", "none")
        self.conversation_font_size = self.settings.get("conversation_font_size", 22)
        self.reading_view = False
        self.pipeline_stage = "waiting"
        self.pipeline_started = time.monotonic()

        data_dir = history.database_path.parent if history is not None else Path(user_data_dir("LocalTranscriberPro", "Vhaloo"))
        data_dir.mkdir(parents=True, exist_ok=True)
        self.backup_file = data_dir / "unsaved_session.json"

        self.translate_var = ctk.BooleanVar(value=self.preset == "universal" or bool(self.settings.get("translate")))
        self.speaker_var = ctk.BooleanVar(value=speaker_detection_for(self.settings, self.preset))
        self.gpu_preload_var = ctk.BooleanVar(value=self.settings.get("gpu_preload"))
        self.vad_var = ctk.BooleanVar(value=bool(self.settings.get("vad", True)))
        self.cleanup_var = ctk.BooleanVar(value=bool(self.settings.get("cleanup", True)))
        self.open_result_var = ctk.BooleanVar(value=bool(self.settings.get("open_result")))
        self.smart_subtitles_var = ctk.BooleanVar(value=bool(self.settings.get("smart_subtitles", True)))
        self.chunk_var = ctk.StringVar(value=str(self.settings.get("chunk_seconds", 30)))
        self.beam_var = ctk.StringVar(value=str(self.settings.get("beam_size", 8)))
        self.layout_var = ctk.StringVar(value=self.transcript_layout)
        self.show_timestamps_var = ctk.BooleanVar(value=self.show_timestamps)
        self.show_duration_var = ctk.BooleanVar(value=self.show_duration)

        self._load_recovery()
        self.title(f"Local Transcriber Pro {APP_VERSION}")
        geometry = self.settings.get("window_geometry", "1220x940").split("+")[0].split("-")[0]
        width, height = (int(value) for value in geometry.split("x"))
        self.geometry(f"{min(width, self.winfo_screenwidth() - 40)}x{min(height, self.winfo_screenheight() - 80)}")
        self.minsize(min(1000, self.winfo_screenwidth() - 40), min(760, self.winfo_screenheight() - 80))
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self._init_drag_and_drop()
        self.build_ui()
        self._bind_shortcuts()
        self.render_transcript()
        try:
            self.settings.save()
        except OSError:
            logging.warning("Could not persist migrated preferences", exc_info=True)
            self._set_status(self.t("settings_save_unavailable"))
        if preloaded_status is not None:
            self.after(80, self._show_preloaded_model_ready)
        else:
            self.after(700, self.preload_selected_model)
        self.after(500, self._tick_clock)
        self.after(350, self._start_microphone_monitor)
        self.after(80, self._update_microphone_meter)
        self.after(25, self._drain_ui_tasks)
        self.after(2000, self._autosave_editor)
        self.start_update_monitor()
        if self.settings.get("check_updates", True):
            self.after(3500, lambda: self.check_updates(silent=True))
        if self._show_onboarding and not self.settings.get("guided_setup_done", False):
            self.after(900, self.maybe_show_guided_setup)

    def destroy(self):
        cancel_widget_timers(self)
        super().destroy()

    def _bind_shortcuts(self) -> None:
        def action(callback):
            def invoke(_event):
                callback()
                return "break"
            return invoke

        self.bind("<Control-o>", action(self.choose_files))
        self.bind("<Control-s>", action(lambda: self.export_transcript(".txt")))
        self.bind("<Control-Shift-S>", action(lambda: self.export_transcript(".srt")))
        self.bind("<Control-Shift-R>", action(self._recording_shortcut))
        self.bind("<Control-p>", action(self.toggle_pause))
        self.bind("<Escape>", action(self._escape_action))
        self.bind("<F11>", action(self.toggle_reading_view))
        self.bind("<Control-plus>", action(lambda: self.change_transcript_font(2)))
        self.bind("<Control-minus>", action(lambda: self.change_transcript_font(-2)))

    def _recording_shortcut(self) -> None:
        if self.recorder.recording:
            self.stop_recording()
        elif not self.busy and not self.closing:
            self.select_preset("dictation")
            self.start_recording()

    def _init_drag_and_drop(self) -> None:
        self.TkdndVersion = None
        if not HAS_DND:
            return
        try:
            self.TkdndVersion = TkinterDnD._require(self)
        except Exception:
            logging.exception("Drag-and-drop initialization failed")

    def _build_blocking_overlay(self) -> None:
        self.blocking_overlay = ctk.CTkFrame(
            self,
            fg_color="#050A13",
            corner_radius=0,
        )
        card = ctk.CTkFrame(
            self.blocking_overlay,
            width=650,
            height=340,
            fg_color=PANEL,
            corner_radius=32,
            border_width=2,
            border_color=ACCENT_DARK,
        )
        card.place(relx=0.5, rely=0.5, anchor="center")
        card.pack_propagate(False)
        self.blocking_badge = ctk.CTkLabel(
            card,
            text=self.t("initializing_badge"),
            fg_color="#12392F",
            corner_radius=14,
            text_color=ACCENT,
            font=("Segoe UI", 11, "bold"),
            padx=12,
            pady=5,
        )
        self.blocking_badge.pack(pady=(34, 18))
        self.blocking_title = ctk.CTkLabel(
            card,
            text=self.t("record_initializing_title"),
            font=("Segoe UI", 25, "bold"),
            text_color=TEXT,
        )
        self.blocking_title.pack(padx=34)
        self.blocking_detail = ctk.CTkLabel(
            card,
            text=self.t("record_initializing_help"),
            font=("Segoe UI", 14),
            text_color=MUTED,
            justify="center",
            wraplength=560,
        )
        self.blocking_detail.pack(padx=34, pady=(12, 24))
        self.blocking_progress = ctk.CTkProgressBar(
            card,
            width=500,
            height=12,
            mode="indeterminate",
            progress_color=ACCENT,
            fg_color="#26344D",
        )
        self.blocking_progress.pack()
        ctk.CTkLabel(
            card,
            text=self.t("record_initializing_patience"),
            font=("Segoe UI", 11),
            text_color=AMBER,
        ).pack(pady=(18, 0))
        self.blocking_overlay.place_forget()

    def _show_recording_initialization(self) -> None:
        self.blocking_title.configure(text=self.t("record_initializing_title"))
        self.blocking_detail.configure(text=self.t("record_initializing_help"))
        self.blocking_overlay.place(x=0, y=0, relwidth=1, relheight=1)
        self.blocking_overlay.lift()
        self.blocking_overlay.focus_set()
        self.blocking_progress.start()
        self.update_idletasks()

    def _set_initialization_detail(self, text: str) -> None:
        if hasattr(self, "blocking_detail") and self.blocking_overlay.winfo_ismapped():
            self.blocking_detail.configure(text=text)

    def _hide_recording_initialization(self) -> None:
        if not hasattr(self, "blocking_overlay"):
            return
        self.blocking_progress.stop()
        self.blocking_overlay.place_forget()







    def open_model_selector(self) -> None:
        if not self.busy and not self.recorder.recording:
            ModelSelectorDialog(self)

    def _build_advanced_panel(self) -> None:
        from src.settings_ui import build_recognition_settings

        build_recognition_settings(self)

    def _device_display_map(self) -> dict[str, str]:
        values = {self.t("device_auto"): "auto", self.t("device_cpu"): "cpu",
                  self.t("device_cpu_virtual"): "cpu-virtual"}
        if self.hardware.ctranslate_cuda or self.hardware.torch_cuda:
            values[self.t("device_cuda")] = "cuda"
        if self.hardware.mlx_available or self.hardware.torch_mps:
            values[self.t("device_metal")] = "metal"
        return values

    def _language_display_map(self) -> dict[str, str]:
        language_index = 1 if self.t.language == "fr" else 0
        return {
            f"{labels[language_index]} ({code})" if code != "auto" else labels[language_index]: code
            for code, labels in LANGUAGE_OPTIONS.items()
        }

    def _update_hardware_chip(self) -> None:
        self.hardware_btn.configure(text=self.t("hardware_ready", device=self.hardware.display_device))


    def _refresh_task_styles(self) -> None:
        for task_id, button in self.task_buttons.items():
            selected = task_id == self.preset
            button.configure(
                fg_color="#193D3B" if selected else "transparent",
                hover_color="#20544B" if selected else PANEL_ALT,
                text_color=ACCENT if selected else TEXT,
            )
        for task_id, button in getattr(self, "simple_task_buttons", {}).items():
            selected = task_id == self.preset
            button.configure(
                fg_color=ACCENT_DARK if selected else PANEL_ALT,
                hover_color=ACCENT if selected else "#233654",
                text_color="#07140F" if selected else TEXT,
                border_color=ACCENT if selected else "#2A4760",
                border_width=2 if selected else 1,
            )

    def _update_source_context(self) -> None:
        self.file_controls.grid_remove()
        self.record_controls.grid_remove()
        self.link_controls.grid_remove()
        if self.preset == "files":
            self.file_controls.grid()
        elif self.preset in {"conference", "dictation", "universal"}:
            self.record_controls.grid()
        else:
            self.link_controls.grid()
        if self.translate_var.get() or self.preset == "universal":
            self.translation_controls.grid()
            self.translation_controls.refresh()
        else:
            self.translation_controls.grid_remove()
        if self.preset in {"universal", "conference", "dictation"}:
            self.after_idle(self._start_microphone_monitor)
        else:
            self.recorder.stop_monitor()
        self._workspace_refresh()

    def _setup_dnd_target(self) -> None:
        if not HAS_DND or not self.TkdndVersion:
            return
        try:
            self.source_card.drop_target_register(DND_FILES)
            self.source_card.dnd_bind("<<Drop>>", self.drop_files)
        except Exception:
            logging.exception("Could not bind drag-and-drop")
            self.file_hint.configure(text=self.t("supported_files"))

    def _populate_microphones(self) -> None:
        devices, selected = self.recorder.get_devices()
        values = devices or [self.t("default_microphone")]
        manual = None
        if self.saved_microphone != "auto":
            manual = next((value for value in values if value.split(":", 1)[-1].strip() == self.saved_microphone), None)
        chosen = manual or selected or values[0]
        self.microphone_auto_selected = manual is None
        self.selected_microphone_name = chosen.split(":", 1)[-1].strip()
        self.microphone_combo.configure(values=values)
        self.microphone_combo.set(chosen)
        self._refresh_microphone_labels()

    def _microphone_changed(self, selection: str) -> None:
        self.microphone_auto_selected = False
        self.selected_microphone_name = selection.split(":", 1)[-1].strip()
        self.saved_microphone = self.selected_microphone_name
        self.settings.set("microphone", self.saved_microphone, save=True)
        self._refresh_microphone_labels()
        self.after(80, self._start_microphone_monitor)

    def _refresh_microphone_labels(self) -> None:
        label = self.t(
            "microphone_selected_auto" if self.microphone_auto_selected else "microphone_selected_manual",
            name=self.selected_microphone_name or self.t("default_microphone"),
        )
        if hasattr(self, "microphone_selection_label"):
            self.microphone_selection_label.configure(text=label)

    def _selected_microphone_index(self) -> int | None:
        try:
            selection = self.microphone_combo.get()
            return int(selection.split(":", 1)[0]) if ":" in selection else None
        except (AttributeError, ValueError, tk.TclError):
            return None

    def _start_microphone_monitor(self) -> None:
        if not self.running or self.recorder.recording or self.preset not in {"universal", "conference", "dictation"}:
            return
        available = self.recorder.start_monitor(self._selected_microphone_index())
        try:
            if available:
                self.microphone_status_label.configure(
                    text=self.t("microphone_ready"),
                    text_color=ACCENT,
                    fg_color="#12392F",
                )
                self.microphone_privacy_label.configure(text=self.t("microphone_level_only"), text_color=MUTED)
            else:
                self.microphone_status_label.configure(
                    text=self.t("warning").upper(),
                    text_color=AMBER,
                    fg_color="#45381A",
                )
                self.microphone_privacy_label.configure(text=self.t("microphone_unavailable"), text_color=AMBER)
        except tk.TclError:
            pass

    def _update_microphone_meter(self) -> None:
        if not self.running or self.closing:
            return
        if self.preset not in {"universal", "conference", "dictation"}:
            self.after(250, self._update_microphone_meter)
            return
        amplitude, waveform = self.recorder.get_visual_state()
        try:
            self.microphone_meter.update_levels(
                amplitude,
                waveform,
                active=self.recorder.monitoring or self.recorder.recording,
                recording=self.recorder.recording and not self.recorder.paused,
            )
            indicator = self.recorder.recording, self.recorder.monitoring, self.preset
            if getattr(self.microphone_status_label, "_last_state", None) == indicator:
                self._update_pipeline_display()
                self.after(60, self._update_microphone_meter)
                return
            self.microphone_status_label._last_state = indicator
            if self.recorder.recording:
                self.microphone_status_label.configure(
                    text=self.t("microphone_recording"),
                    text_color="#FFDDE2",
                    fg_color="#5A2430",
                )
            elif self.recorder.monitoring:
                self.microphone_status_label.configure(
                    text=self.t("microphone_ready"),
                    text_color=ACCENT,
                    fg_color="#12392F",
                )
            self._update_pipeline_display()
        except (AttributeError, tk.TclError):
            pass
        self.after(60, self._update_microphone_meter)

    def _simple_language_changed(self, label: str) -> None:
        self.selected_language = self.simple_language_map.get(label, "auto")
        if hasattr(self, "language_combo"):
            selected = next(
                (name for name, value in self.language_display_map.items() if value == self.selected_language),
                next(iter(self.language_display_map)),
            )
            self.language_combo.set(selected)
        self.persist_settings()
        self._update_model_indicators()

    def _simple_quality_changed(self, label: str) -> None:
        if self.busy or self.recorder.recording:
            self._update_model_indicators()
            return
        profiles = {self.t("quality_best"): AUTO_MODEL_ID, self.t("quality_fast"): AUTO_FAST_MODEL_ID,
                    self.t("quality_coverage"): AUTO_MULTILINGUAL_MODEL_ID}
        self.selected_model_id = profiles.get(label, self.selected_model_id)
        self.simple_quality = "fast" if self.selected_model_id == AUTO_FAST_MODEL_ID else "best"
        self.persist_settings()
        self._update_model_indicators()
        self.preload_selected_model()

    def _layout_changed(self, label: str) -> None:
        self._commit_editor_changes()
        self.transcript_layout = self.layout_display_map.get(label, "blocks")
        self.layout_var.set(self.transcript_layout)
        self.persist_settings()
        self.render_transcript()

    def _format_options_changed(self) -> None:
        self._commit_editor_changes()
        self.show_timestamps = bool(self.show_timestamps_var.get())
        self.show_duration = bool(self.show_duration_var.get())
        self.persist_settings()
        self.render_transcript()

    def _apply_maximum_quality_defaults(self, preset: str) -> None:
        """Apply task defaults without replacing an explicit model or processor."""
        self.chunk_var.set(str(self.maximum_quality_chunk))
        self.vad_var.set(True)
        self.cleanup_var.set(True)
        self.smart_subtitles_var.set(True)
        self.translate_var.set(False)
        if preset == "universal":
            self.selected_language = "auto"
            self.translate_var.set(True)
            self.chunk_var.set("12")

    def toggle_language(self) -> None:
        self.set_ui_language("fr" if self.t.language == "en" else "en")

    def toggle_mode(self) -> None:
        if self.busy or self.recorder.recording:
            return
        self.ui_mode = "advanced" if self.ui_mode == "simple" else "simple"
        self.settings.set("ui_mode", self.ui_mode, save=True)
        self._apply_mode_visibility()
        self._update_source_context()
        self.persist_settings()
        self.preload_selected_model()

    def select_preset(self, preset: str) -> None:
        if self.busy or self.recorder.recording or preset == self.preset:
            return
        previous = self.preset
        self._switch_click_speech_mode(preset)
        self.preset = preset
        self.speaker_var.set(speaker_detection_for(self.settings, preset))
        if previous == "universal" and preset != "universal":
            self.translate_var.set(False)
        if self.ui_mode == "simple":
            self._apply_maximum_quality_defaults(preset)
            self._update_model_indicators()
        elif preset == "universal":
            self.selected_language = "auto"
            self.translate_var.set(True)
            self.vad_var.set(True)
            self.chunk_var.set("12")
        elif preset == "conference":
            self.chunk_var.set("30")
        elif preset == "dictation":
            self.chunk_var.set("10")
        self.settings.set("preset", preset)
        self.persist_settings()
        self._refresh_task_styles()
        self._apply_mode_visibility()
        self._update_source_context()
        self._update_model_indicators()
        self.render_transcript()
        self.preload_selected_model()

    def _model_changed(self, label: str) -> None:
        self._select_model(model_id_from_label(label, self.t.language))

    def _select_model(self, model_id: str) -> None:
        if self.busy or self.recorder.recording:
            return
        cached = self.engine.cached_model_ids()
        if model_id not in {AUTO_MODEL_ID, AUTO_FAST_MODEL_ID, AUTO_MULTILINGUAL_MODEL_ID}:
            compatibility = self.hardware.model_compatibility(
                model_id, self.selected_device, model_id in cached
            )
            if not compatibility.supported:
                messagebox.showwarning(
                    self.t("warning"), compatibility_text(self.t, compatibility), parent=self
                )
                return
        self.selected_model_id = model_id
        self.simple_quality = {
            AUTO_MODEL_ID: "best",
            AUTO_FAST_MODEL_ID: "fast",
            "large-v3-turbo": "fast",
            "tiny": "light",
        }.get(self.selected_model_id, "best")
        self._update_model_indicators()
        self.persist_settings()
        self.preload_selected_model()

    def _device_changed(self, label: str) -> None:
        if self.busy or self.recorder.recording:
            return
        self.selected_device = self.device_display_map.get(label, "auto")
        cached = self.engine.cached_model_ids()
        if self.selected_model_id not in {AUTO_MODEL_ID, AUTO_FAST_MODEL_ID, AUTO_MULTILINGUAL_MODEL_ID} and not self.hardware.model_compatibility(
            self.selected_model_id,
            self.selected_device,
            self.selected_model_id in cached,
        ).supported:
            self.selected_model_id = AUTO_MODEL_ID
            self.simple_quality = "best"
        self._update_model_indicators()
        self.persist_settings()
        self.preload_selected_model()

    def _sync_device_control(self):
        if hasattr(self, "device_combo"):
            self.device_combo.set(next(label for label, value in self.device_display_map.items()
                                       if value == self.selected_device))

    def _update_model_indicators(self) -> None:
        self._refresh_file_turns()
        if hasattr(self, "quality_control"):
            self.quality_control.set(self.t({AUTO_MODEL_ID: "quality_best", AUTO_FAST_MODEL_ID: "quality_fast",
                                             AUTO_MULTILINGUAL_MODEL_ID: "quality_coverage"}.get(self.selected_model_id, "quality_custom")))
        if hasattr(self, "model_button"):
            self.model_button.configure(text=model_label(self.selected_model_id, self.t.language))
        if hasattr(self, "simple_auto_summary_label"):
            selection = self.hardware.selection_compatibility(self.selected_model_id, self.selected_device,
                cached := self.engine.cached_model_ids(), self.selected_language)
            resolved = selection.model_id
            route = selection.device or "cpu"
            virtual = selection.reason_code == "cpu_virtual"
            status = self.last_engine_status
            state = "desk_model_cached" if resolved in cached else "desk_model_new"
            if (status is not None and status.requested_model_id == self.selected_model_id
                    and status.requested_device == self.selected_device
                    and getattr(self.engine, "model_name", None) == status.model_id):
                resolved, route = status.model_id, status.device
                virtual = status.memory_mode == "virtual"
                state = "desk_model_ready"
            detail = self.t("device_cpu_virtual") if virtual else route.upper()
            if state == "desk_model_ready" and route == "cuda":
                detail += " · " + status.compute_type.upper()
            self.simple_auto_summary_label.configure(
                text=self.t(
                    "workspace_profile_summary",
                    model=("OpenAI Whisper " if get_model(resolved).family == "whisper" else "") + resolved,
                    device=detail,
                    count=get_model(resolved).language_count,
                ) + "  ·  " + self.t(state)
            )

    def _spoken_language_changed(self, label: str) -> None:
        if self.busy or self.recorder.recording:
            return
        self.selected_language = self.language_display_map.get(label, "auto")
        simple_label = next(
            (name for name, value in self.simple_language_map.items() if value == self.selected_language),
            self.t("language_auto"),
        )
        self.simple_language_control.set(simple_label)
        self.persist_settings()
        self._refresh_file_turns()
        self._update_model_indicators()

    def persist_settings(self) -> None:
        self.settings.update(
            {
                "ui_mode": self.ui_mode,
                "simple_quality": self.simple_quality,
                "microphone": self.saved_microphone,
                "preset": self.preset,
                "model": self.selected_model_id,
                "device": self.selected_device,
                "spoken_language": self.selected_language,
                "translate": bool(self.translate_var.get()),
                "translation_target": self.translation_target,
                "conversation_partner": self.conversation_partner,
                "translation_third": self.translation_third,
                "conversation_font_size": self.conversation_font_size,
                "show_confidence": bool(self.show_confidence_var.get()),
                "speech_slow": bool(self.slow_voice_var.get()),
                self._click_speech_setting(): bool(self.speech_click_var.get()),
                "overlap_separation": bool(self.overlap_var.get()),
                "speaker_detection": bool(self.speaker_var.get()),
                "vad": bool(self.vad_var.get()),
                "cleanup": bool(self.cleanup_var.get()),
                "open_result": bool(self.open_result_var.get()),
                "smart_subtitles": bool(self.smart_subtitles_var.get()),
                "chunk_seconds": bounded_int(self.chunk_var.get(), self.settings.get("chunk_seconds", 30), 5, 60),
                "beam_size": bounded_int(self.beam_var.get(), self.settings.get("beam_size", 8), 1, 10),
                "check_updates": bool(self.update_var.get()),
                "auto_install_updates": bool(self.auto_update_var.get()),
                "keep_recording_audio": bool(self.keep_audio_var.get()),
                "transcript_layout": self.transcript_layout,
                "show_timestamps": self.show_timestamps,
                "show_duration": self.show_duration,
                "output_folder": str(self.output_folder),
                "benchmarks": self.estimator.benchmarks,
            },
            save=True,
        )

    def _speaker_count_changed(self, count):
        self.settings.set("speaker_count", count, save=True)
        self._workspace_refresh()

    def _speaker_detection_changed(self) -> None:
        choices = self.settings.get("speaker_detection_by_preset")
        if self.preset != "universal":
            self.settings.set("speaker_detection_by_preset", {**choices, self.preset: bool(self.speaker_var.get())})
        self.persist_settings()
        self._workspace_refresh()

    def job_config(self, *, speaker_preset: str | None = None) -> dict[str, Any]:
        speaker = (self.speaker_var.get() if speaker_preset is None or speaker_preset == self.preset
                   else speaker_detection_for(self.settings, speaker_preset))
        return {
            "model": self.selected_model_id,
            "device": self.selected_device,
            "language": None if self.selected_language == "auto" or self.preset == "universal" else self.selected_language,
            "task": "transcribe",
            "target_language": self.translation_target if self.translate_var.get() or self.preset == "universal" else None,
            "conversation": self.preset == "universal",
            "partner_language": None if self.conversation_partner == "auto" else self.conversation_partner,
            "third_language": None if self.translation_third == "none" else self.translation_third,
            "speaker_count": self.settings.get("speaker_count", 0) or None,
            "file_language_by_turn": bool(self.settings.get("file_language_by_turn", True)),
            "speaker": bool(speaker) and (speaker_preset or self.preset) != "universal" and not self.private_mode,
            "vad": bool(self.vad_var.get()),
            "cleanup": bool(self.cleanup_var.get()),
            "smart_subtitles": bool(self.smart_subtitles_var.get()) and not self.private_mode,
            "open_result": bool(self.open_result_var.get()),
            "beam": bounded_int(self.beam_var.get(), 8, 1, 10),
            "chunk": 12 if self.preset == "universal" else bounded_int(self.chunk_var.get(), 30, 5, 60),
            "vocabulary": self.settings.get("vocabulary", ""),
            "keep_audio": bool(self.settings.get("keep_recording_audio", True)) and not self.private_mode,
            "private": self.private_mode,
            "overlap_separation": bool(self.overlap_var.get()),
            "translation_model": self.settings.get("translation_model", "madlad400-3b"),
            "translation_cache": self.settings.get("translation_cache", ""),
            "translation_context": bool(self.settings.get("translation_context", False)),
            "glossary": self.settings.get("translation_glossary", ""),
        }

    def transcribe_options(self, config: dict[str, Any]) -> TranscriptionOptions:
        return TranscriptionOptions(
            task=config["task"],
            language=config["language"],
            beam_size=config["beam"],
            vad_filter=config["vad"],
            file_language_by_turn=config.get("file_language_by_turn", True),
            file_preview=lambda text, code, at: self._safe_ui(self._preview_file, text, code, at),
            word_timestamps=True,
            initial_prompt=config.get("vocabulary") or None,
            cancel_event=self.cancel_event,
            target_language=config.get("target_language"),
            conversation=config.get("conversation", False),
            partner_language=config.get("partner_language"),
            third_language=config.get("third_language") if config.get("conversation") else None,
            activity_callback=lambda stage: self._safe_ui(self._pipeline_activity, stage),
            overlap_separation=config.get("overlap_separation", False),
            original_callback=(lambda result: self._safe_ui(self._preview_conversation, result, self.recording_offset))
                if config.get("conversation") else None,
            translation_model=config.get("translation_model", "madlad400-3b"),
            translation_cache=config.get("translation_cache") or None,
            translation_context=config.get("translation_context", False),
            glossary=config.get("glossary", ""),
            recover_model_errors=True,
        )

    def _engine_load_status(self, stage: str, model: str, device: str) -> None:
        key = {
            "resource_check": "load_resource_check",
            "model_download": "load_model_download",
            "model_cached": "load_model_cached",
            "engine_start": "load_engine_start",
            "safe_fallback": "load_safe_fallback",
            "translation_prepare": "load_translation_prepare",
            "separation_prepare": "load_separation_prepare",
            "cpu_virtual": "load_cpu_virtual",
        }.get(stage, "progress_loading")
        self._safe_ui(
            self._set_status,
            self.t(key, model=model, device=device.upper()),
        )
        self._safe_ui(
            self._set_initialization_detail,
            self.t(key, model=model, device=device.upper()),
        )

    def _show_preloaded_model_ready(self) -> None:
        if self.last_engine_status is None:
            return
        self.model_preloading = False
        if self.busy or self.recorder.recording or self.closing:
            return
        self._set_status(
            self.t(
                "model_armed",
                model=self.last_engine_status.model_id,
                device=self.last_engine_status.device.upper(),
            )
        )
        self._update_model_indicators()
        if self.engine.translator.model is not None:
            self._set_status(self.t("translation_armed", model=self.last_engine_status.model_id,
                                    device=self.engine.translator.device.upper()))

    def preload_selected_model(self) -> None:
        """Preview the choice and schedule an eligible local GPU load when idle."""
        if self.closing or self.busy or self.recorder.recording:
            return
        self.preload_generation += 1
        if self.model_preloading:
            self.preload_cancel.set()
            self.engine.cancel_cpu_worker()
        self.model_preloading = False
        cached = self.engine.cached_model_ids()
        selection = self.hardware.selection_compatibility(self.selected_model_id, self.selected_device,
            cached, self.selected_language)
        model = selection.model_id
        ready = self._model_is_armed(self.job_config())
        if hasattr(self, "prepare_model_button"):
            self.prepare_model_button.configure(text=self.t("model_prepared" if ready else "model_prepare"),
                                               state="disabled" if ready or not selection.supported else "normal")
        self._update_model_indicators()
        if ready:
            self._show_preloaded_model_ready()
        else:
            self._set_status(self.t("model_waiting_cached" if model in cached else "model_waiting_download",
                                    model=model, size=get_model(model).size_gb))
        self.cancel_button.configure(state="disabled")
        self.record_button.configure(state="normal", text=self.t("record"))
        self._schedule_gpu_preload()

    def _gpu_preload_changed(self) -> None:
        self.settings.set("gpu_preload", bool(self.gpu_preload_var.get()), save=True)
        self._schedule_gpu_preload()

    def _cancel_gpu_preload(self) -> None:
        if self.gpu_preload_timer is not None:
            self.after_cancel(self.gpu_preload_timer)
            self.gpu_preload_timer = None
        if self.gpu_preload_cancel is not None:
            self.gpu_preload_cancel.set()
            self.gpu_preload_cancel = None
        self.gpu_preload_key = None

    def _schedule_gpu_preload(self) -> None:
        eligible = (not self.closing and self.gpu_preload_var.get()
                    and self.hardware.can_preload_cuda(self.selected_device) and self.engine.model is None)
        key = (self.selected_model_id, self.selected_device, self.selected_language)
        if eligible and key == self.gpu_preload_key:
            return
        self._cancel_gpu_preload()
        if eligible and self._configuration_idle():
            self.gpu_preload_key = key
            self.gpu_retry = 0
            self.gpu_preload_timer = self.after(1050, self._start_gpu_preload)

    def _start_gpu_preload(self) -> None:
        self.gpu_preload_timer = None
        wizard = getattr(self, "_setup_wizard", None)
        if self.closing or not self._configuration_idle() or (wizard is not None and wizard.winfo_exists()):
            self.gpu_preload_key = None
            return
        config = self.job_config()
        cancel = self.gpu_preload_cancel = threading.Event()
        options = TranscriptionOptions(language=config["language"], task=config["task"], cancel_event=cancel)

        def work():
            status = None
            deferred = None
            try:
                status = self.engine.preload_cuda(config["model"], config["device"], options)
                if status is None and self.engine.model is None and not cancel.is_set():
                    cached = self.engine.cached_model_ids()
                    name = self.hardware.resolve_model(config["model"], config["device"], cached, config["language"])
                    if name in cached and get_model(name).family == "whisper" and self.hardware.ctranslate_cuda:
                        deferred = name
            except JobCancelled:
                pass
            except Exception:
                logging.warning("Startup GPU preload did not complete", exc_info=True)
            self._safe_ui(self._finish_gpu_preload, cancel, status, deferred)

        thread = threading.Thread(target=work, daemon=True, name="startup-gpu-preload")
        self.preload_threads = [item for item in self.preload_threads if item.is_alive()] + [thread]
        thread.start()

    def _finish_gpu_preload(self, cancel: threading.Event, status: EngineStatus | None, deferred=None) -> None:
        if cancel is not self.gpu_preload_cancel:
            return
        self.gpu_preload_cancel = None
        retry_delays = (15000, 45000, 120000)
        if (deferred and not self.closing and self._configuration_idle() and self.gpu_preload_var.get()
                and self.gpu_retry < len(retry_delays)):
            self.gpu_preload_timer = self.after(retry_delays[self.gpu_retry], self._start_gpu_preload)
            self.gpu_retry += 1
            if self.gpu_retry == 1:
                self._set_status(self.t("desk_gpu_wait", model=deferred))
            return
        self.gpu_preload_key = None
        if status is None or self.closing or not self._configuration_idle():
            return
        self.last_engine_status = status
        self._update_model_indicators()
        self._set_status(self.t("gpu_preload_ready", model=status.model_id))
        if self._model_is_armed(self.job_config()) and hasattr(self, "prepare_model_button"):
            self.prepare_model_button.configure(text=self.t("model_prepared"), state="disabled")

    def prepare_selected_model(self) -> None:
        """Explicit preparation downloads only the selected job's dependencies."""
        if self.closing:
            return
        if self.busy or self.recorder.recording or self.model_preloading:
            return
        if not self._can_start_safely():
            return
        self._cancel_gpu_preload()
        self.preload_generation += 1
        self.preload_cancel = threading.Event()
        generation = self.preload_generation
        model = self.selected_model_id
        device = self.selected_device
        options = self.transcribe_options(self.job_config())
        options.cancel_event = self.preload_cancel
        self.model_preloading = True
        self.cancel_button.configure(state="normal")
        if hasattr(self, "prepare_model_button"):
            self.prepare_model_button.configure(state="disabled")
        resolved = self.hardware.resolve_model(model, device, self.engine.cached_model_ids(),
                                               options.language, options.task)
        self._set_status(self.t("model_arming", model=resolved))
        if self.preset in {"conference", "dictation", "universal"}:
            self.record_button.configure(state="disabled", text=self.t("arming"))

        thread = threading.Thread(
            target=self._preload_worker,
            args=(generation, model, device, options),
            daemon=True,
            name="model-preload",
        )
        self.preload_threads = [item for item in self.preload_threads if item.is_alive()]
        self.preload_threads.append(thread)
        thread.start()

    def _preload_worker(self, generation: int, model: str, device: str, options: TranscriptionOptions) -> None:
        try:
            status = self.engine.load_model(model, device,
                lambda stage, selected, mode: self._safe_ui(self._preload_progress, generation, stage, selected, mode), options)
            self._safe_ui(self._finish_preload, generation, status)
        except Exception as error:
            if not isinstance(error, JobCancelled):
                logging.exception("Background model preload failed")
            self._safe_ui(self._fail_preload, generation, error)

    def _preload_progress(self, generation: int, stage: str, model: str, device: str) -> None:
        if generation == self.preload_generation and not self.busy and not self.recorder.recording and not self.closing:
            self._engine_load_status(stage, model, device)

    def _finish_preload(self, generation: int, status: EngineStatus) -> None:
        if generation != self.preload_generation:
            return
        self.last_engine_status = status
        self.model_preloading = False
        self._update_model_indicators()
        self._show_preloaded_model_ready()
        if hasattr(self, "prepare_model_button"):
            self.prepare_model_button.configure(text=self.t("model_prepared"), state="disabled")
        if not self.busy and not self.recorder.recording:
            self.record_button.configure(state="normal", text=self.t("record"))
            self.cancel_button.configure(state="disabled")

    def _fail_preload(self, generation: int, error: Exception) -> None:
        if generation != self.preload_generation:
            return
        self.model_preloading = False
        if hasattr(self, "prepare_model_button"):
            self.prepare_model_button.configure(text=self.t("model_prepare"), state="normal")
        self._set_status(self.t("job_cancelled") if isinstance(error, JobCancelled)
                         else self.t("model_preload_failed", error=error))
        if not self.busy and not self.recorder.recording:
            self.record_button.configure(state="normal", text=self.t("record"))
            self.cancel_button.configure(state="disabled")

    def _model_is_armed(self, config: dict[str, Any]) -> bool:
        if self.model_preloading:
            return False
        try:
            return self.engine.is_ready(config["model"], config["device"]) and (
                not config.get("target_language") or self.engine.translator.model is not None) and (
                not config.get("overlap_separation") or self.engine.separator.encoder is not None
                or getattr(self.engine, "_cpu_worker", None) is not None)
        except (OSError, RuntimeError, ValueError):
            return False

    def _can_start_safely(self) -> bool:
        if getattr(self, "model_download_cancel", None) is not None:
            messagebox.showinfo(self.t("model_manager"), self.t("model_delete_busy"), parent=self)
            return False
        cached = self.engine.cached_model_ids()
        compatibility = self.hardware.selection_compatibility(
            self.selected_model_id, self.selected_device, cached, self.selected_language
        )
        if compatibility.supported or compatibility.temporary:
            return True
        messagebox.showerror(
            self.t("error"),
            self.t("no_safe_model"),
            parent=self,
        )
        return False

    def choose_files(self) -> None:
        if self.busy or self.recorder.recording or self.closing:
            return
        paths = filedialog.askopenfilenames(
            parent=self,
            title=self.t("select_files"),
            filetypes=[
                (self.t("supported_files"), " ".join(f"*{ext}" for ext in sorted(AUDIO_VIDEO_EXTENSIONS))),
                (self.t("all_files"), "*.*"),
            ],
        )
        if paths:
            self.start_batch(list(paths))

    def drop_files(self, event) -> None:
        if self.busy or self.recorder.recording:
            return
        try:
            paths = list(self.tk.splitlist(event.data))
        except (tk.TclError, AttributeError):
            paths = [event.data]
        self.select_preset("files")
        self.start_batch(paths, include_folders=True)

    def start_batch(self, paths: list[str], *, include_folders: bool = False) -> None:
        if self.busy or self.recorder.recording or self.closing:
            return
        if not self._can_start_safely():
            return
        config = self.job_config(speaker_preset="files")
        self._start_job(0)
        config["session_offset"] = self.transcript_data[-1].get("end", 0.0) + 1.0 if self.transcript_data else 0.0
        self._set_status(self.t("batch_inspecting"))
        self.worker_thread = threading.Thread(
            target=self._prepare_batch,
            args=(paths, config, include_folders),
            daemon=True,
            name="batch-transcription",
        )
        self.worker_thread.start()

    def _prepare_batch(self, paths: list[str], config: dict[str, Any], include_folders: bool) -> None:
        try:
            files = collect_media_paths(paths, AUDIO_VIDEO_EXTENSIONS, self.cancel_event, include_folders=include_folders)
            if not files:
                self._safe_ui(self._empty_batch)
                return
            durations = []
            for path in files:
                check_cancelled(self.cancel_event)
                durations.append(self.engine.audio_duration(path))
            choice = self.hardware.selection_compatibility(
                config["model"], config["device"], self.engine.cached_model_ids(), config["language"], config["task"],
            )
            seconds = self.estimator.estimate(sum(durations), choice.model_id, choice.device).seconds
            self._safe_ui(self._update_batch_estimate, seconds)
            check_cancelled(self.cancel_event)
            self._batch_worker(files, durations, config)
        except Exception as error:
            self._safe_ui(self._fail_job, error)

    def _empty_batch(self) -> None:
        self.busy = False
        self.cancel_button.configure(state="disabled")
        self.eta_label.configure(text="")
        self._set_source_buttons_state("normal")
        self._set_status(self.t("no_files"))

    def _update_batch_estimate(self, seconds: float) -> None:
        self.estimated_job_seconds = seconds
        if seconds > 0:
            self.eta_label.configure(text=self.t("remaining", time=format_duration(seconds)))

    def _preview_file(self, text, code, at):
        if self.busy and not self.recorder.recording and not self.closing:
            from src.translation_ui import display_line

            label = f"{format_timestamp(at, '.')[:8]}  ·  {code.upper()}"
            self._show_live_preview(display_line(" ".join(text.split()))[0], label)

    def _batch_worker(self, paths: list[str], durations: list[float], config: dict[str, Any]) -> None:
        try:
            resolved = self.hardware.resolve_model(
                config["model"], config["device"], self.engine.cached_model_ids()
            )
            self._safe_ui(self._set_status, self.t("progress_loading", model=resolved))
            status = self.engine.load_model(
                config["model"], config["device"], self._engine_load_status, self.transcribe_options(config)
            )
            self.last_engine_status = status
            session_offset = config.get("session_offset", 0.0)
            from src.jobs import batch_ranges
            ranges = batch_ranges(durations)
            total = len(paths)
            last_saved: Path | None = None
            failed: list[str] = []
            speaker_warning = ""
            done = 0
            for index, (filepath, duration) in enumerate(
                zip(paths, durations, strict=True), start=1
            ):
                check_cancelled(self.cancel_event)
                name = Path(filepath).name
                self._safe_ui(
                    self._set_status,
                    self.t("progress_file", name=name, index=index, total=total),
                )
                started = time.monotonic()

                base, span = ranges[index - 1]
                recognition_weight = .90 if config["speaker"] else .98
                self._safe_ui(self._show_live_preview, "")

                def progress(value: float, origin=base, width=span, weight=recognition_weight) -> None:
                    self._safe_ui(self._set_progress, origin + value * width * weight)

                try:
                    result = self.engine.transcribe_file(
                        filepath, self.transcribe_options(config), progress_callback=progress,
                    )
                    segments = self._prepare_segments(result.get("segments", []), config["cleanup"])
                    if config["speaker"] and segments:
                        self._safe_ui(self._set_status, self.t("progress_diarizing"))
                        segments = self.diarizer.process(filepath, segments, num_speakers=config.get("speaker_count"), callback=logging.info, cancel_event=self.cancel_event)
                        speaker_warning = self.diarizer.last_warning or speaker_warning
                    file_segments = [dict(item, source=name, audio_path=str(filepath), audio_start=item["start"], audio_end=item["end"]) for item in segments]
                    display_segments = shift_segments(file_segments, session_offset)
                    self._safe_ui(self._append_segments, display_segments)
                    # An export error must never make the next file overlap
                    # segments already displayed for this one.
                    session_offset += max((item.get("end", 0.0) for item in file_segments), default=0.0) + 1.0
                    saved = self.save_result_bundle(file_segments, Path(filepath).stem)
                    if saved is not None:
                        last_saved = saved
                    if config["smart_subtitles"] and Path(filepath).suffix.lower() in VIDEO_EXTENSIONS:
                        try:
                            self.save_smart_subtitle(Path(filepath), file_segments)
                        except OSError:
                            logging.exception("Could not write subtitle beside %s; output-folder exports were saved", filepath)
                    done += 1
                except JobCancelled:
                    raise
                except Exception:
                    logging.exception("Skipping failed batch file: %s", filepath)
                    failed.append(name)
                    continue
                finally:
                    if not self.cancel_event.is_set():
                        self._safe_ui(self._set_progress, base + span)
                observed_audio = duration or result.get("duration", 0.0)
                self.estimator.observe(
                    observed_audio,
                    result.get("processing_seconds", time.monotonic() - started),
                    status.model_id,
                    status.device,
                )
            if speaker_warning:
                self.diarizer.last_warning = speaker_warning
            self._safe_ui(self._finish_batch, last_saved, status.backend, done, failed)
        except Exception as error:
            logging.exception("Batch transcription failed")
            self._safe_ui(self._fail_job, error)

    def start_link(self) -> None:
        if self.busy or self.recorder.recording or self.closing:
            return
        if not self._can_start_safely():
            return
        url = self.url_entry.get().strip()
        if not is_supported_url(url):
            messagebox.showwarning(self.t("warning"), self.t("invalid_url"), parent=self)
            return
        config = self.job_config()
        config["session_offset"] = max((item.get("end", 0) for item in self.transcript_data), default=-1) + 1.0
        config["video_cookies_file"] = self.video_cookies_file
        config["video_max_bytes"] = bounded_int(self.settings.get("video_max_mb", 2000), 2000, 512, 4000) * 1_000_000
        self._start_job(0)
        self.worker_thread = threading.Thread(
            target=self._link_worker,
            args=(url, config),
            daemon=True,
            name="online-video-transcription",
        )
        self.worker_thread.start()

    def _link_worker(self, url: str, config: dict[str, Any]) -> None:
        downloaded: Path | None = None
        try:
            self._safe_ui(self._set_status, self.t("progress_downloading"))
            temp_dir = Path(user_cache_dir("LocalTranscriberPro", "Vhaloo")) / "online-audio"
            downloaded = Path(
                download_youtube_audio(
                    url,
                    temp_dir,
                    lambda percent: self._safe_ui(self._set_progress, percent / 400.0),
                    cancel_event=self.cancel_event,
                    cookies_file=config.get("video_cookies_file") or None,
                    max_bytes=config.get("video_max_bytes", 2_000_000_000),
                    status_callback=lambda stage: self._safe_ui(self._set_status, self.t("video_stage_" + stage)),
                )
            )
            self._safe_ui(self._set_progress, 0.25)
            resolved = self.hardware.resolve_model(
                config["model"], config["device"], self.engine.cached_model_ids()
            )
            self._safe_ui(self._set_status, self.t("progress_loading", model=resolved))
            status = self.engine.load_model(
                config["model"], config["device"], self._engine_load_status, self.transcribe_options(config)
            )
            self.last_engine_status = status
            result = self.engine.transcribe_file(
                str(downloaded),
                self.transcribe_options(config),
                progress_callback=lambda value: self._safe_ui(self._set_progress, 0.25 + value * (.65 if config["speaker"] else .73)),
            )
            segments = self._prepare_segments(result.get("segments", []), config["cleanup"])
            if config["speaker"] and segments:
                self._safe_ui(self._set_status, self.t("progress_diarizing"))
                segments = self.diarizer.process(str(downloaded), segments, num_speakers=config.get("speaker_count"), callback=logging.info, cancel_event=self.cancel_event)
            from uuid import uuid4
            source_id = uuid4().hex
            segments = [dict(item, source_id=source_id) for item in segments]
            self._safe_ui(self._append_segments, shift_segments(segments, config.get("session_offset", 0.0)))
            saved = self.save_result_bundle(segments, downloaded.stem)
            self.estimator.observe(
                result.get("duration", 0),
                result.get("processing_seconds", 0),
                status.model_id,
                status.device,
            )
            self._safe_ui(self._finish_job, saved, status.backend)
        except VideoDownloadError as error:
            logging.warning("Online video import failed: %s", error.code)
            self._safe_ui(self._fail_job, RuntimeError(self.t("video_error_" + error.code)))
        except Exception as error:
            logging.exception("Online video transcription failed")
            self._safe_ui(self._fail_job, error)
        finally:
            if downloaded:
                cleanup_online_audio(downloaded)

    def _prepare_segments(self, segments: list[dict[str, Any]], cleanup: bool) -> list[dict[str, Any]]:
        prepared = []
        for item in identified(segments):
            text = str(item.get("text", "")).strip()
            if cleanup and "source_text" not in item:
                text = self.engine.cleanup_text(text)
            if not text:
                continue
            prepared.append(
                {
                    **item,
                    "start": float(item.get("start", 0.0)),
                    "end": float(item.get("end", 0.0)),
                    "text": text,
                    "words": item.get("words", []),
                    **({"speaker": item["speaker"]} if item.get("speaker") else {}),
                }
            )
        return prepared

    def _append_segments(self, segments: list[dict[str, Any]]) -> None:
        if not segments:
            return
        self._commit_editor_changes()
        first = len(self.transcript_data)
        self.transcript_data.extend(segments)
        self.render_transcript(append_from=first)

    def _replace_segments(self, segments: list[dict[str, Any]]) -> None:
        delta = self.session_controller.append_delta(self.transcript_data, segments)
        if delta is not None:
            self._append_segments(delta)
            return
        updated = self.session_controller.snapshot(segments)
        first = len(self.transcript_data)
        if updated == self.transcript_data:
            return
        append_from = first if len(updated) > first and updated[:first] == self.transcript_data else None
        self.transcript_data = updated
        self.render_transcript(append_from=append_from)

    def _apply_speaker_labels(self, segments: list[dict[str, Any]]) -> None:
        self._commit_editor_changes()
        labels = {item.get("segment_id"): item for item in segments if item.get("segment_id")}
        for index, item in enumerate(self.transcript_data):
            labeled = labels.get(item.get("segment_id"))
            if labeled is not None:
                if item.get("speaker") and not labeled.get("speaker"):
                    continue
                merged = {**item, **{key: labeled[key] for key in ("speaker", "speaker_warning") if key in labeled}}
                if item.get("speaker"):
                    merged["speaker"] = item["speaker"]
                if merged.get("speaker"):
                    merged.pop("speaker_warning", None)
                self.transcript_data[index] = merged
                controller = self.__dict__.get("session_controller")
                if controller and item.get("segment_id") in controller.edits:
                    controller.correct(merged)
        self.render_transcript()

    def _preview_conversation(self, result: dict[str, Any], offset: float) -> None:
        self._show_live_preview(str(result.get("text", "")), str(result.get("language") or ""))

    def transcript_format_options(self) -> TranscriptFormat:
        return TranscriptFormat(
            mode=self.transcript_layout,
            show_timestamps=self.show_timestamps,
            show_duration=self.show_duration,
        )

    def render_transcript(self, *, append_from: int | None = None) -> None:
        if not hasattr(self, "textbox"):
            return
        box = self.textbox
        widget = box._textbox
        options = self.transcript_format_options()
        confidence = self.show_confidence_var.get()
        bilingual = any("source_text" in item for item in self.transcript_data)
        signature = (options, confidence, bilingual, self.conversation_font_size)
        adjacent = append_from is not None and getattr(box, "_rendered_count", None) == append_from
        append = adjacent and append_from > 0 and getattr(box, "_render_signature", None) == signature
        follow_end = widget.yview()[1] >= 0.995
        top = widget.index("@0,0") if not follow_end else None
        segments = self.transcript_data[append_from:] if append else self.transcript_data
        previous = self._rendered_text if append else ""
        box.configure(state="normal")
        if not append:
            box.configure(font=("Segoe UI", self.conversation_font_size))
            box.delete("1.0", "end")
            box._speech_lines = {}
            box._tail_block = None
        lines = []
        fallback = self._default_speech_language()
        if bilingual:
            render_conversation(box, segments, options, self.t, confidence)
        elif confidence:
            from src.confidence import confidence_caption
            widget.tag_configure("confidence", foreground=MUTED, font=("Segoe UI", 10), spacing3=0)
            for item in segments:
                line = format_segment(item, options)
                if line:
                    lines.append(line)
                    insert_speech_line(box, line, item["text"], speech_language(item, fallback))
                    box.insert("end", confidence_caption(item, self.t) + "\n", "confidence")
                    box.insert("end", "\n")
        else:
            # Only the final paragraph can absorb an adjacent new turn.
            # Preserve earlier Tk rows, selection, scroll and speech mappings.
            blocks = options.mode == "blocks"
            extend = append and blocks and box._tail_block is not None
            if extend:
                last, row, last_line = box._tail_block
                paragraphs = plain_segments([last, *segments], options)
                if paragraphs[0]["text"] == last["text"]:
                    paragraphs = paragraphs[1:]
                else:
                    end_row = int(widget.index("end-1c").split(".")[0])
                    widget.delete(f"{row}.0", "end-1c")
                    for n in range(row, end_row):
                        box._speech_lines.pop(n, None)
                    previous = previous.removesuffix(last_line).removesuffix("\n\n")
                    extend = False
            else:
                paragraphs = plain_segments(segments, options)
            for item in paragraphs:
                line = format_segment(item, options)
                if line:
                    if (lines or extend) and blocks:
                        box.insert("end", "\n")
                    if blocks:
                        box._tail_block = (item, int(widget.index("end-1c").split(".")[0]), line)
                    lines.append(line)
                    insert_speech_line(box, line, item["text"], speech_language(item, fallback))
        if bilingual or self.speech_click_var.get():
            box.configure(state="disabled")
        self._click_speech_state(box)
        separator = "\n\n" if confidence or options.mode == "blocks" else "\n"
        added = separator.join(lines)
        self._rendered_text = separator.join(value for value in (previous, added) if value)
        box._rendered_count = len(self.transcript_data)
        box._render_signature = signature
        self._refresh_document_stats()
        widget.edit_modified(False)
        self._recovery_dirty = True
        if follow_end:
            box.see("end")
        elif not append and top:
            widget.yview(top)
        if append:
            self._offer_detected_voice(segments)
            self._update_audience(append_from=append_from)
            self.transcript_search.schedule()
            return
        if bilingual or self.preset == "universal":
            self.conversation_legend.grid()
        else:
            self.conversation_legend.grid_remove()
        self._offer_detected_voice()
        self._update_audience()
        self._workspace_refresh()

    def copy_transcript(self) -> None:
        text = (format_transcript(self.transcript_data, self.transcript_format_options())
                if any("source_text" in item for item in self.transcript_data)
                else self._editor_text())
        if not text:
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self._set_status(self.t("copied"))

    def clear_transcript(self) -> None:
        if self.busy or self.recorder.recording:
            return
        self.transcript_data = []
        self.current_session_base = None
        self.session_controller = SessionController()
        self._clear_recovery_on_empty = True
        self.render_transcript()
        self._save_backup()

    def _transcript_action(self, label: str) -> None:
        self.transcript_more.set(self.t("transcript_more"))
        if label == self.t("vocabulary"):
            self.edit_vocabulary()
        elif label == self.t("clear") and not (self.busy or self.recorder.recording):
            if (self.transcript_data or self._editor_text()) and messagebox.askyesno(
                self.t("clear"), self.t("transcript_clear_confirm"), parent=self,
            ):
                self.clear_transcript()

    def export_selected(self, label: str) -> None:
        mapping = {
            self.t("export_html"): ".html",
            self.t("export_txt"): ".txt",
            self.t("export_srt"): ".srt",
            self.t("export_vtt"): ".vtt",
            self.t("export_json"): ".json",
            self.t("export_csv"): ".csv",
        }
        extension = mapping.get(label)
        if extension:
            self.export_transcript(extension)
        self.export_menu.set(self.t("export"))

    def export_transcript(self, extension: str) -> None:
        self._commit_editor_changes()
        if not self.transcript_data and not self.textbox.get("1.0", "end-1c").strip():
            messagebox.showinfo(self.t("export"), self.t("no_text"), parent=self)
            return
        if extension == ".html":
            self.save_printable(self.transcript_data)
            return
        path = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=extension,
            initialfile=timestamped_name() + extension,
            filetypes=[(extension.upper().lstrip("."), f"*{extension}")],
        )
        if not path:
            return
        destination = Path(path)
        try:
            self._write_export(destination, self.transcript_data)
        except (OSError, ValueError) as error:
            messagebox.showerror(self.t("error"), self.t("desk_save_failed", error=error), parent=self)
            return
        self._set_status(self.t("saved", path=destination))
        if self.open_result_var.get():
            self.open_file_safe(destination)

    def _write_export(self, path: Path, segments: list[dict[str, Any]]) -> None:
        bilingual = any("source_text" in item for item in segments)
        write_export(path, segments, self.transcript_format_options(),
                     self._editor_text() if path.suffix.lower() == ".txt" and not bilingual else None)

    def _new_output_base(self, prefix: str) -> Path:
        self.output_folder = ensure_output_folder(self.output_folder)
        safe_prefix = "".join(
            char if char.isalnum() or char in "-_ " else "_" for char in prefix
        ).strip()
        candidate = self.output_folder / timestamped_name(safe_prefix or "Transcription")
        suffix = 2
        while candidate.with_suffix(".txt").exists() or candidate.with_suffix(".json").exists():
            candidate = candidate.with_name(f"{candidate.name}_{suffix}")
            suffix += 1
        return candidate

    def save_result_bundle(
        self,
        segments: list[dict[str, Any]],
        prefix: str,
        base_override: Path | None = None,
    ) -> Path | None:
        if not segments or getattr(self, "private_mode", False):
            return None
        base = base_override or self._new_output_base(prefix)
        self.current_session_base = base
        self._session_export_ids = tuple(row.get("segment_id") for row in segments if row.get("input_mode") != "typed")
        text_path = base.with_suffix(".txt")
        json_path = base.with_suffix(".json")
        write_bundle(base, segments, self.transcript_format_options())
        status = self.last_engine_status
        try:
            self.history.add(
                SessionRecord.create(
                    title=base.stem,
                    task=self.preset,
                    text_path=text_path,
                    json_path=json_path,
                    model=status.model_id if status else "",
                    device=status.device if status else "",
                    segments=segments,
                )
            )
        except (OSError, sqlite3.Error, ValueError):
            logging.exception("Could not add the completed transcription to history")
        return text_path

    @staticmethod
    def save_smart_subtitle(filepath: Path, segments: list[dict[str, Any]]) -> None:
        atomic_write_text(filepath.with_suffix(".srt"), create_srt_content(segments))

    def change_output_folder(self) -> None:
        folder = filedialog.askdirectory(
            parent=self,
            initialdir=self.settings.get("output_folder"),
            title=self.t("output_folder"),
        )
        if folder:
            self.output_folder = ensure_output_folder(folder)
            self.settings.set("output_folder", str(self.output_folder), save=True)
            self.storage_output.configure(state="normal")
            self.storage_output.delete(0, "end")
            self.storage_output.insert(0, str(self.output_folder))
            self.storage_output.configure(state="readonly")
            self.storage_output_tip.text = self.t("storage_output_tip", path=self.output_folder)

    def load_history_session(self, record: SessionRecord) -> None:
        if self.busy or self.recorder.recording:
            return
        try:
            self.transcript_data = identified(self.history.load_segments(record))
            self.session_controller = SessionController()
            self.current_session_base = Path(record.json_path).with_suffix("")
            self._session_export_ids = tuple(row["segment_id"] for row in self.transcript_data if row.get("input_mode") != "typed")
        except (OSError, ValueError, TypeError) as error:
            messagebox.showerror(
                self.t("error"), self.t("history_load_error", error=error), parent=self
            )
            return
        if record.task in {"files", "conference", "dictation", "link", "universal"}:
            self._switch_click_speech_mode(record.task)
            self.preset = record.task
            self.speaker_var.set(speaker_detection_for(self.settings, self.preset))
            self._refresh_task_styles()
            self._update_source_context()
        self.render_transcript()
        self._set_status(self.t("history_loaded", title=record.title))

    @staticmethod
    def open_file_safe(path: Path) -> None:
        try:
            if platform.system() == "Windows":
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif platform.system() == "Darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except OSError:
            logging.exception("Could not open result: %s", path)

    def _start_job(self, estimated_seconds: float) -> None:
        self.diarizer.last_warning = ""
        self._commit_editor_changes()
        self.cancel_event.clear()
        self.busy = True
        self.job_started = time.monotonic()
        self.estimated_job_seconds = estimated_seconds
        self._last_progress = 0.0
        self._set_progress(0)
        self._set_source_buttons_state("disabled")
        self._set_status(self.t("processing"))
        self.cancel_button.configure(state="normal")
        self.eta_label.configure(
            text=self.t("remaining", time=format_duration(estimated_seconds))
            if estimated_seconds > 0
            else self.t("calculating")
        )

    def _finish_job(self, saved: Path | None, backend: str) -> None:
        self._show_live_preview("")
        self.busy = False
        self._pipeline_activity("waiting")
        self._set_progress(1.0)
        self._set_source_buttons_state("normal")
        self.cancel_button.configure(state="disabled")
        self._set_status(f"{self.t('progress_done')} • {self.t('backend', backend=backend)}")
        if self.diarizer.last_warning:
            self._set_status(self.t(self.diarizer.last_warning))
        self.eta_label.configure(text=self.t("autosaved") if saved else "")
        try:
            self.persist_settings()
        except OSError:
            logging.warning("Could not persist settings after transcription", exc_info=True)
        if saved and self.open_result_var.get():
            self.open_file_safe(saved)

    def _finish_batch(self, saved: Path | None, backend: str, done: int, failed: list[str]) -> None:
        self._finish_job(saved, backend)
        if failed:
            summary = self.t("batch_partial", done=done, failed=len(failed))
            if self.diarizer.last_warning:
                summary += " • " + self.t(self.diarizer.last_warning)
            self._set_status(summary)
            if not self.closing:
                messagebox.showwarning(self.t("warning"), self.t("batch_partial", done=done, failed=len(failed))
                                       + "\n\n" + "\n".join(failed[:20]), parent=self)

    def _fail_job(self, error: Exception) -> None:
        self._show_live_preview("")
        self.busy = False
        self._pipeline_activity("waiting")
        self._set_source_buttons_state("normal")
        self._set_status(self.t("error"))
        self.eta_label.configure(text="")
        self.cancel_button.configure(state="disabled")
        if isinstance(error, JobCancelled):
            self._save_backup()
            self._set_status(self.t("job_cancelled"))
            return
        if not self.closing:
            messagebox.showerror(self.t("error"), self.t("job_error", error=str(error)), parent=self)

    def _set_source_buttons_state(self, state: str) -> None:
        for button in getattr(self, "task_buttons", {}).values():
            button.configure(state=state)
        for button in getattr(self, "simple_task_buttons", {}).values():
            button.configure(state=state)
        for name in ("choose_button", "link_button", "record_button", "prepare_model_button", "model_button",
                     "device_combo", "language_combo", "quality_control", "chunk_combo", "beam_combo"):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.configure(state="readonly" if state == "normal" and getattr(widget, "_ltp_readonly", False) else state)
        if self.recorder.recording:
            self.record_button.configure(state="disabled")
        self.translation_controls.set_enabled(state == "normal" and not self.recorder.recording)
        self._workspace_refresh()

    def _set_status(self, text: str) -> None:
        if self.__dict__.get("private_mode", False):
            text = self.t("private_active") + " · " + text
        self.status_label.configure(text=text)
        if "progress_bar" in self.__dict__:
            self._job_controls()

    def _set_progress(self, value: float) -> None:
        self._last_progress = max(0.0, min(1.0, float(value)))
        self.progress_bar.set(self._last_progress)

    def _tick_clock(self) -> None:
        if not self.running:
            return
        if self.busy or self.recorder.recording:
            elapsed = time.monotonic() - self.job_started
            if self.estimated_job_seconds > 0 and self._last_progress > 0.02:
                projected = elapsed / self._last_progress
                remaining = max(0.0, projected - elapsed)
                self.eta_label.configure(
                    text=f"{self.t('elapsed', time=format_duration(elapsed))} • "
                    f"{self.t('remaining', time=format_duration(remaining))}"
                )
            elif self.recorder.recording:
                self.eta_label.configure(text=self.t("elapsed", time=format_duration(elapsed)))
        self.after(500, self._tick_clock)

    def _safe_ui(self, callback: Callable[..., None], *args: Any) -> None:
        if self.running:
            self.ui_tasks.put((callback, args))

    def _drain_ui_tasks(self, *, closing: bool = False) -> None:
        if not self.running:
            return
        deadline = time.monotonic() + 0.009
        while closing or time.monotonic() < deadline:
            try:
                callback, args = self.ui_tasks.get_nowait()
            except queue.Empty:
                break
            try:
                callback(*args)
            except tk.TclError:
                logging.debug("A closed dialog no longer accepts UI updates")
            except Exception:
                logging.exception("Background UI task failed")
        if not closing:
            self.after(25 if self.ui_tasks.empty() else 1, self._drain_ui_tasks)

    def _commit_editor_changes(self) -> None:
        if not hasattr(self, "textbox"):
            return
        widget = self.textbox._textbox
        if not widget.edit_modified():
            return
        widget.edit_modified(False)
        if any("source_text" in item for item in self.transcript_data):
            # Visual RTL shaping is presentation only. Never overwrite logical
            # originals/translation metadata with the displayed glyph order.
            return
        edited = self._editor_text()
        if edited == self._rendered_text:
            return
        self.transcript_data = identified(apply_text_edits(self.transcript_data, self._rendered_text, edited))
        for item in self.transcript_data:
            if item.get("edited") or item["segment_id"] in self.session_controller.edits:
                self.session_controller.correct(item)
        self._rendered_text = edited
        self._refresh_document_stats()
        self.textbox._rendered_count = -1
        self._recovery_dirty = True
        self._clear_recovery_on_empty = not self.transcript_data

    def _editor_text(self):
        widget = self.textbox._textbox
        ranges = widget.tag_ranges("confidence")
        cursor = "1.0"
        pieces = []
        for start, end in zip(ranges[::2], ranges[1::2], strict=True):
            pieces.append(widget.get(cursor, start))
            cursor = end
        pieces.append(widget.get(cursor, "end-1c"))
        return "".join(pieces).strip()

    def _autosave_editor(self) -> None:
        if not self.running:
            return
        self._commit_editor_changes()
        self._save_backup()
        self.after(2000, self._autosave_editor)

    def cancel_job(self) -> None:
        if self.model_preloading and not self.busy and not self.recorder.recording:
            self.preload_cancel.set()
            self.engine.cancel_cpu_worker()
            self.preload_generation += 1
            self.model_preloading = False
            if hasattr(self, "prepare_model_button"):
                self.prepare_model_button.configure(text=self.t("model_prepare"), state="normal")
            self.last_engine_status = None
            self.cancel_button.configure(state="disabled")
            self.record_button.configure(state="normal", text=self.t("record"))
            self._set_status(self.t("job_cancelled"))
        elif self.recorder.recording:
            self.stop_recording()
        elif self.busy:
            self.cancel_event.set()
            self.cancel_button.configure(state="disabled")
            self._set_status(self.t("job_cancelling"))

    def edit_vocabulary(self) -> None:
        dialog = ManagedToplevel(self)
        dialog.title(self.t("vocabulary"))
        dialog.geometry("600x330")
        dialog.transient(self)
        dialog.grab_set()
        ctk.CTkLabel(dialog, text=self.t("vocabulary_help"), wraplength=530, justify="left").pack(padx=24, pady=18)
        editor = ctk.CTkTextbox(dialog, height=150)
        editor.pack(fill="both", expand=True, padx=24, pady=8)
        editor.insert("1.0", self.settings.get("vocabulary", ""))

        def save():
            self.settings.set("vocabulary", editor.get("1.0", "end-1c").strip()[:2000], save=True)
            dialog.destroy()

        ctk.CTkButton(dialog, text=self.t("save"), command=save).pack(pady=18)

    def _save_backup(self) -> None:
        if self.__dict__.get("private_mode", False) or not self.__dict__.get("_recovery_dirty", True):
            return
        try:
            if self.transcript_data:
                atomic_write_text(self.backup_file, json.dumps(self.transcript_data, ensure_ascii=False))
            elif self.__dict__.get("_clear_recovery_on_empty", False):
                self.backup_file.unlink(missing_ok=True)
            self._clear_recovery_on_empty = False
            self._recovery_dirty = False
        except OSError:
            logging.exception("Could not save recovery data")

    def _load_recovery(self) -> None:
        try:
            data = json.loads(self.backup_file.read_text(encoding="utf-8"))
            if isinstance(data, list):
                self.transcript_data = identified(validate_segments(data))
        except (OSError, ValueError, TypeError):
            return

    def on_close(self) -> None:
        if self.closing:
            return
        self.closing = True
        if getattr(self, "model_download_cancel", None) is not None:
            self.model_download_cancel.set()
        if getattr(self, "model_download_worker", None) is not None:
            self.model_download_worker.close()
        self.preload_cancel.set()
        self._cancel_gpu_preload()
        self.engine.cancel_cpu_worker()
        self.stop_update_tasks()
        self.stop_speaking(resume=False)
        if self.recorder.recording:
            self.stop_recording()
        elif self.busy:
            self.cancel_event.set()
        self._commit_editor_changes()
        self.recorder.stop_monitor()
        self._save_backup()
        self._close_when_idle()

    def _close_when_idle(self) -> None:
        if ((self.worker_thread is not None and self.worker_thread.is_alive())
                or any(thread.is_alive() for thread in self.preload_threads)
                or any(thread.is_alive() for thread in self.__dict__.get("tool_threads", []))):
            self._set_status(self.t("closing_safely"))
            self.after(100, self._close_when_idle)
            return
        # Consume the final worker's completion/segment events before saving.
        self._drain_ui_tasks(closing=True)
        self._commit_editor_changes()
        self._save_backup()
        self.running = False
        try:
            self.settings.set("window_geometry", self.geometry())
            self.persist_settings()
        except (tk.TclError, OSError, ValueError):
            logging.warning("Could not save settings while closing", exc_info=True)
        self.destroy()
