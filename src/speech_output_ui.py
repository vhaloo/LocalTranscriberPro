"""On-demand voice bank and reading of logical transcript lines."""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from src.click_speech import ClickSpeechBinding, selected_lines
from src.jobs import JobCancelled
from src.speech_output import CATALOG, LocalSpeechOutput
from src.system_voices import installed_voices, speak_system
from src.tooltip import ToolTip
from src.translation_languages import language_label, normalize_language
from src.ui_lifecycle import ManagedToplevel


class SpeechOutputMixin:
    def _build_speech_controls(self, parent):
        if not hasattr(self, "speech_output"):
            self.speech_output = LocalSpeechOutput()
            self.voice_cancel = threading.Event()
            self.speech_thread = None
            self._pending_speech_operation = None
            self._speech_status = ""
            self.system_voices = []
            self.voice_choice = self.settings.get("voice_choice", "auto")
            self.playback_pause_owned = False
            self.voice_offered = set()
            self.last_audio = None
            if not hasattr(self, "show_confidence_var"):
                self.show_confidence_var = ctk.BooleanVar(value=self.settings.get("show_confidence", True))
            if not hasattr(self, "overlap_var"):
                self.overlap_var = ctk.BooleanVar(value=self.settings.get("overlap_separation", False))
            self.slow_voice_var = ctk.BooleanVar(value=self.settings.get("speech_slow", False))
            self.speech_click_var = ctk.BooleanVar(value=self.settings.get(self._click_speech_setting()))
            def detect():
                self.system_voices = installed_voices()
            threading.Thread(target=detect, daemon=True, name="InstalledVoices").start()
        workspace = getattr(self, "workspace_layout", False)
        if workspace:
            from src.settings_ui import build_voice_options

            build_voice_options(self, parent)
            return
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.grid(row=0 if workspace else 3, column=0, columnspan=2, sticky="ew", pady=(5, 0))
        for key, command, width, tip in (("speech_read", self.read_transcript_lines, 155, "tip_speech_read"),
                                         ("speech_stop", self.stop_speaking, 55, "tip_speech_stop"),
                                         ("speech_bank", self.open_voice_bank, 105, "speech_bank_help")):
            button = ctk.CTkButton(row, text=self.t(key), width=width, height=28, fg_color="#16233D", command=command)
            button.pack(side="left", padx=3)
            ToolTip(button, self.t(tip))
        options = ctk.CTkFrame(parent, fg_color="transparent") if workspace else row
        if workspace:
            options.grid(row=1, column=0, columnspan=2, sticky="ew", pady=12)
        slow = ctk.CTkCheckBox(options, text=self.t("speech_slow"), variable=self.slow_voice_var, width=105,
                               font=("Segoe UI", 11), checkbox_width=18, checkbox_height=18)
        slow.pack(side="left", padx=8)
        ToolTip(slow, self.t("tip_speech_slow"))
        confidence = ctk.CTkCheckBox(options, text=self.t("confidence_toggle"), variable=self.show_confidence_var,
                                     font=("Segoe UI", 11), checkbox_width=18, checkbox_height=18,
                                     command=self._confidence_changed)
        confidence.pack(side="left", padx=8)
        ToolTip(confidence, self.t("tip_confidence"))
        self.voice_prompt = ctk.CTkButton(row, text="", width=210, height=28, fg_color="#1D463A")
        overlap = ctk.CTkCheckBox(options, text=self.t("overlap_toggle"), variable=self.overlap_var,
                                  font=("Segoe UI", 11), checkbox_width=18, checkbox_height=18,
                                  command=self._overlap_changed)
        overlap.pack(side="left", padx=8)
        ToolTip(overlap, self.t("tip_overlap"))
        self.speech_menu = tk.Menu(self, tearoff=False)
        self.speech_menu.add_command(label=self.t("speech_read_selection"), command=self.read_transcript_lines)
        self.speech_menu.add_command(label=self.t("speech_original_audio"), command=self.replay_original_audio)
        self.speech_menu.add_command(label=self.t("speech_bank"), command=self.open_voice_bank)
        self.speech_menu.add_command(label=self.t("speech_stop"), command=self.stop_speaking)
        click_row = ctk.CTkFrame(parent, fg_color="transparent")
        click_row.grid(row=2 if workspace else 4, column=0, columnspan=2, sticky="ew", pady=(5, 1))
        self._click_speech_checkbox(click_row).pack(side="left", padx=3)
        ctk.CTkLabel(click_row, text=self.t("speech_click_hint"), text_color="#9AA8BE", wraplength=440 if workspace else 0,
                     font=("Segoe UI", 11)).pack(side="left", padx=12)

    def _click_speech_setting(self, preset=None):
        return "speech_click_live" if (preset or self.preset) == "universal" else "speech_click"

    def _default_speech_language(self):
        return self.selected_language if self.selected_language != "auto" else "und"

    def _switch_click_speech_mode(self, preset):
        self.settings.set(self._click_speech_setting(), bool(self.speech_click_var.get()))
        self.speech_click_var.set(self.settings.get(self._click_speech_setting(preset)))

    def _click_speech_checkbox(self, parent):
        checkbox = ctk.CTkCheckBox(parent, text=self.t("speech_click"), variable=self.speech_click_var,
                                  command=self._click_speech_changed, font=("Segoe UI", 12),
                                  checkbox_width=18, checkbox_height=18)
        ToolTip(checkbox, self.t("speech_click_help"))
        return checkbox

    def _bind_click_speech(self, textbox):
        textbox._speech_lines = {}
        textbox._click_speech = ClickSpeechBinding(textbox, lambda: bool(self.speech_click_var.get()) and not self.closing,
            lambda item: self.speak_items([item], follow_language=True, replace=True))

    def _click_speech_changed(self):
        self._commit_editor_changes()
        self.persist_settings()
        self.render_transcript()

    def _click_speech_state(self, textbox):
        textbox._textbox.configure(cursor="hand2" if self.speech_click_var.get() else "xterm")

    def _confidence_changed(self):
        self._commit_editor_changes()
        self.persist_settings()
        self.render_transcript()

    def _overlap_changed(self):
        if self.busy or self.recorder.recording:
            self.overlap_var.set(bool(self.settings.get("overlap_separation", False)))
            return
        self.persist_settings()
        self.preload_selected_model()

    def _transcript_context_menu(self, event):
        self.speech_menu.tk_popup(event.x_root, event.y_root)
        self.speech_menu.grab_release()

    def _system_voice(self, language):
        base = normalize_language(language).split("_")[0] if language else ""
        return next((voice for voice in self.system_voices
                     if voice["language"].replace("-", "_").split("_")[0] == base), None)

    def _offer_detected_voice(self, segments=None):
        seen = set()
        for item in reversed(self.transcript_data if segments is None else segments):
            code = normalize_language(item.get("source_language"))
            if code in seen:
                continue
            seen.add(code)
            if code and code not in self.voice_offered and self.speech_output.supports(code) and not self.speech_output.ready(code):
                self.voice_offered.add(code)
                self.voice_prompt.configure(text=self.t("speech_download_detected", language=language_label(code, self.t.language)),
                                             command=lambda value=code: self.prepare_voice(value))
                self.voice_prompt.pack(side="right", padx=3)
                break

    def open_voice_bank(self):
        dialog = ManagedToplevel(self)
        dialog.title(self.t("speech_bank"))
        dialog.t = self.t
        dialog.geometry("720x350")
        dialog.transient(self)
        dialog.configure(fg_color="#08101F")
        ctk.CTkLabel(dialog, text=self.t("speech_bank_help"), wraplength=650, justify="left").pack(padx=25, pady=22)
        choices = {self.t("speech_auto"): "auto"}
        for code in sorted(CATALOG["voices"], key=lambda value: language_label(value, self.t.language)):
            backend = "MMS · CC BY-NC" if CATALOG["voices"][code].get("backend") == "mms" else "Piper"
            choices[("✓ " if self.speech_output.ready(code) else "↓ ") + language_label(code, self.t.language) + " · " + backend] = "local:" + code
        for voice in self.system_voices:
            choices[voice["name"] + " · " + voice["language"] + " · " + self.t("speech_system")] = "system:" + voice["id"]
        picker = ctk.CTkOptionMenu(dialog, values=list(choices), width=650, dynamic_resizing=False)
        picker.set(next((label for label, value in choices.items() if value == self.voice_choice), self.t("speech_auto")))
        picker.pack(padx=25, pady=10)
        ToolTip(picker, self.t("speech_bank_help"))
        def choose():
            self.voice_choice = choices[picker.get()]
            self.settings.set("voice_choice", self.voice_choice, save=True)
            dialog.destroy()
            if self.voice_choice.startswith("local:") and not self.speech_output.ready(self.voice_choice[6:]):
                self.prepare_voice(self.voice_choice[6:])
        save = ctk.CTkButton(dialog, text=self.t("save"), command=choose)
        save.pack(pady=20)
        ToolTip(save, self.t("speech_bank_help"))

    def prepare_voice(self, language):
        if self.speech_thread and self.speech_thread.is_alive():
            return
        if not messagebox.askyesno(self.t("speech_bank"), self._voice_download_message([language]), parent=self):
            return
        self.voice_cancel = threading.Event()
        cancel = self.voice_cancel
        def worker():
            try:
                self._safe_ui(self._set_status, self.t("speech_preparing"))
                self.speech_output.prepare(language, cancel_event=cancel)
                self._safe_ui(self.voice_prompt.pack_forget)
                self._safe_ui(self._set_status, self.t("speech_ready", language=language_label(language, self.t.language)))
            except JobCancelled:
                pass
            except Exception as error:
                self._safe_ui(self._set_status, str(error))
            finally:
                self._safe_ui(self._speech_finished, cancel)
        self.speech_thread = threading.Thread(target=worker, daemon=True, name="VoicePreparation")
        self.speech_thread.start()

    def _voice_download_message(self, languages):
        message = self.t("speech_download_question", language=", ".join(language_label(code, self.t.language) for code in languages))
        if any(CATALOG["voices"].get(code, {}).get("backend") == "mms" for code in languages):
            message += "\n\n" + self.t("speech_mms_license")
        return message

    def selected_speech_lines(self):
        widget = self.textbox._textbox
        selection = widget.tag_ranges("sel")
        mapping = getattr(self.textbox, "_speech_lines", {})
        items = []
        if selection:
            first = int(str(selection[0]).split(".")[0])
            last_index = str(selection[1]).split(".")
            last = int(last_index[0]) - (1 if last_index[1] == "0" else 0)
            items = selected_lines(mapping, first, last)
            if not items:
                code = self.selected_language if self.selected_language != "auto" else self.t.language
                items = [(widget.get(*selection), code)]
        else:
            item = next((item for item in reversed(self.transcript_data) if item.get("text")), None)
            if item:
                items = [(item["text"], item.get("target_language") or item.get("source_language") or self.t.language)]
        return items

    def read_transcript_lines(self):
        self.speak_items(self.selected_speech_lines())

    def speak_items(self, items, *, follow_language=False, replace=False):
        if not items:
            return
        # Clicks must follow each line's language even if a manual voice was selected.
        mode = "auto" if follow_language else self.voice_choice
        if mode.startswith("local:"):
            items = [(text, mode[6:]) for text, _ in items]
        missing = {code for _, code in items if not mode.startswith("system:") and not self.speech_output.ready(code)
                   and (self.speech_output.supports(code) and not (mode == "auto" and self._system_voice(code)))}
        if missing and not messagebox.askyesno(self.t("speech_bank"), self._voice_download_message(sorted(missing)), parent=self):
            return
        for _, code in items:
            if not mode.startswith("system:") and not self.speech_output.supports(code) and not self._system_voice(code):
                self._set_status(self.t("speech_unavailable", language=language_label(code, self.t.language)))
                return
        slow = bool(self.slow_voice_var.get())
        def operation(cancel):
            import sounddevice as sd
            for text, code in items:
                if cancel.is_set():
                    return
                system = self._system_voice(code) if mode == "auto" and not self.speech_output.ready(code) else None
                if mode.startswith("system:") or system:
                    speak_system(text, mode[7:] if mode.startswith("system:") else system["id"], slow, cancel)
                else:
                    audio, rate = self.speech_output.synthesize(text, code, slow, cancel_event=cancel)
                    if cancel.is_set():
                        return
                    sd.play(audio, rate)
                    while sd.get_stream().active:
                        if cancel.wait(0.1):
                            sd.stop()
                            return
        self._start_speech_operation(operation, replace=replace)

    def replay_original_audio(self):
        if self.last_audio is None:
            self._set_status(self.t("speech_audio_unavailable"))
            return
        audio = self.last_audio.copy()
        def operation(cancel):
            import sounddevice as sd
            sd.play(audio, 16000)
            while sd.get_stream().active:
                if cancel.wait(0.1):
                    sd.stop()
                    return
        self._start_speech_operation(operation)

    def _start_speech_operation(self, operation, *, replace=False):
        if self.speech_thread and self.speech_thread.is_alive():
            if replace:
                self._pending_speech_operation = operation
            self.stop_speaking(clear_pending=not replace)
            return
        self._pending_speech_operation = None
        self.voice_cancel = threading.Event()
        cancel = self.voice_cancel
        pause = self.recorder.recording and not self.recorder.paused
        self.playback_pause_owned = self.playback_pause_owned or pause
        if pause:
            self.recorder.pause()
        self._speech_status = self.t("speech_playing" if self.playback_pause_owned else "speech_playing_idle")
        self._set_status(self._speech_status)
        def worker():
            try:
                operation(cancel)
            except JobCancelled:
                pass
            except Exception as error:
                self._safe_ui(self._set_status, self.t("speech_failed", error=str(error)))
            finally:
                self._safe_ui(self._speech_finished, cancel)
        self.speech_thread = threading.Thread(target=worker, daemon=True, name="LocalSpeechOutput")
        self.speech_thread.start()

    def _speech_finished(self, cancel):
        if cancel is not self.voice_cancel:
            return
        if self._pending_speech_operation is not None and not self.closing:
            if self.speech_thread and self.speech_thread.is_alive():
                self.after(20, self._speech_finished, cancel)
                return
            operation, self._pending_speech_operation = self._pending_speech_operation, None
            self._start_speech_operation(operation)
            return
        if self.playback_pause_owned and self.recorder.recording and not self.closing:
            self.recorder.resume()
        self.playback_pause_owned = False
        if "status_label" in self.__dict__ and self.status_label.cget("text") == self._speech_status:
            self._set_status(self.t("speech_finished"))

    def stop_speaking(self, resume=True, *, clear_pending=True):
        if clear_pending:
            self._pending_speech_operation = None
        if hasattr(self, "voice_cancel"):
            self.voice_cancel.set()
            import sounddevice as sd
            sd.stop()
            if not resume:
                self.playback_pause_owned = False
