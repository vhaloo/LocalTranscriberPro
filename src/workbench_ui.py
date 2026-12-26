"""Conversation review, audience display, typed replies and private sessions."""
from __future__ import annotations

import json
import threading
from dataclasses import replace
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog

import customtkinter as ctk

from src.click_speech import insert_speech_line, selected_lines
from src.desk_ui import DeskMixin
from src.exports import write_bundle
from src.private_session import decrypt_segments, save_private
from src.review import audience_lines, retranslate_segment, review_values
from src.session import SessionController, identified
from src.tooltip import ToolTip
from src.translation_languages import language_label, normalize_language
from src.translation_ui import LanguagePickerDialog, display_line
from src.ui_lifecycle import ManagedToplevel

PANEL = "#16233D"


class WorkbenchMixin(DeskMixin):
    def _tool_dialog(self, title, width, height):
        width = min(width, self.winfo_screenwidth()-60)
        height = min(height, self.winfo_screenheight()-100)
        dialog = ManagedToplevel(self)
        dialog.title(title)
        x = self.winfo_rootx() + max(0, (self.winfo_width() - width) // 2)
        y = self.winfo_rooty() + max(0, min(60, (self.winfo_height() - height) // 2))
        dialog.geometry(f"{width}x{height}{x:+d}{y:+d}")
        dialog.transient(self)
        dialog.t = self.t
        dialog.configure(fg_color="#08101F")
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        return dialog

    def _workbench_controls(self, master):
        if not hasattr(self, "session_controller"):
            self.session_controller = SessionController()
            self.private_mode = False
            self.audience_window = None
            self.current_session_base = None
            self.tool_threads = []
        workspace = getattr(self, "workspace_layout", False)
        if workspace:
            ctk.CTkLabel(master, text=self.t("workspace_step_tools"), text_color="#9AA8BE",
                         font=("Segoe UI", 11, "bold"), anchor="w").grid(row=0, column=0, sticky="ew", padx=5)
        tools = ctk.CTkFrame(master, fg_color="transparent")
        tools.grid(row=1 if workspace else 5, column=0, columnspan=2, sticky="ew", pady=(5, 2))
        self.session_tool_buttons = {}
        for key, command in (("review_turns", self.review_turns), ("audience", self.open_audience),
                             ("typed_reply", self.compose_reply), ("offline_prepare", self.offline_prepare),
                             ("privacy_controls", self.privacy_controls)):
            button = ctk.CTkButton(tools, text=self.t(key), height=28, width=145,
                                   fg_color=PANEL, command=command)
            if workspace:
                button.pack(fill="x", pady=3)
            else:
                button.pack(side="left", padx=(0, 5))
            ToolTip(button, self.t(key + "_help"))
            self.session_tool_buttons[key] = button
        if workspace:
            self.session_tools_toggle = ctk.CTkButton(master, text=self.t("workspace_tools_more"), height=27,
                fg_color="transparent", border_width=1, border_color="#304864", command=self._toggle_session_tools)
            self.session_tools_toggle.grid(row=2, column=0, sticky="ew", pady=(3, 0))
            ToolTip(self.session_tools_toggle, self.t("workspace_tools_help"))
        self.live_preview_label = ctk.CTkLabel(self.preview_host if workspace else master, text="", font=("Segoe UI", 17),
                                              text_color="#F3C969", anchor="w", justify="left",
                                              wraplength=1060)
        self.live_preview_label.grid(row=1 if workspace else 6, column=0, columnspan=2, sticky="ew", pady=(3, 1))
        if workspace:
            self.live_preview_label.grid_remove()

    def _show_live_preview(self, text, language=""):
        if hasattr(self, "live_preview_label"):
            self.live_preview_label.configure(text=self.t("provisional", text=text[:1000], language=language) if text else "")
            if getattr(self, "workspace_layout", False):
                if text:
                    self.preview_host.grid()
                    self.live_preview_label.grid()
                else:
                    self.live_preview_label.grid_remove()
                    if not self.transcript_search.visible:
                        self.preview_host.grid_remove()

    def _update_audience(self, *, append_from=None):
        window = getattr(self, "audience_window", None)
        if window is None or not window.winfo_exists():
            return
        box = window.box
        selected = window.languages.get(window.picker.get(), "all")
        languages = self._audience_languages()
        if languages != window.languages:
            window.languages = languages
            window.picker.configure(values=list(languages))
            window.picker.set(next((label for label, code in languages.items() if code == selected), next(iter(languages))))
            selected = window.languages[window.picker.get()]
        widget = box._textbox
        append = (append_from is not None and getattr(window, "rendered_count", None) == append_from
                  and getattr(window, "rendered_language", None) == selected)
        follow_end = widget.yview()[1] >= 0.995
        top = widget.index("@0,0") if not follow_end else None
        box.configure(state="normal")
        if not append:
            box.configure(font=("Segoe UI", window.font_size))
            box.delete("1.0", "end")
            for tag, color in (("original", "#F5F7FB"), ("translated", "#5EE4B7")):
                widget.tag_configure(tag, foreground=color, spacing3=15)
                widget.tag_configure(tag + "_rtl", foreground=color, justify="right", spacing3=15)
            window.speech_lines = box._speech_lines = {}
        segments = self.transcript_data[append_from:] if append else self.transcript_data
        fallback = self._default_speech_language()
        for code, text, tag in audience_lines(segments, selected):
            shaped, rtl = display_line(text)
            insert_speech_line(box, shaped, text, code or fallback, tag + ("_rtl" if rtl else ""))
            box.insert("end", "\n")
        window.rendered_count = len(self.transcript_data)
        window.rendered_language = selected
        box.configure(state="disabled")
        self._click_speech_state(box)
        if follow_end:
            box.see("end")
        elif not append and top:
            widget.yview(top)

    def _audience_languages(self):
        codes = {self.translation_target, self.conversation_partner, self.translation_third}
        codes.update(item.get(field) for item in self.transcript_data
                     for field in ("language", "source_language", "target_language", "third_language"))
        languages = {self.t("audience_both"): "all"}
        languages.update({language_label(code, self.t.language): code for code in
                          sorted(code for code in codes if code and code not in {"auto", "none", "und"})})
        return languages

    def open_audience(self):
        if self.audience_window is not None and self.audience_window.winfo_exists():
            self.audience_window.lift()
            return
        window = self.audience_window = ManagedToplevel(self)
        window.title(self.t("audience"))
        window.geometry("1050x720")
        window.configure(fg_color="#08101F")
        window.font_size = 32
        ctk.CTkLabel(window, text=self.t("audience_help"), wraplength=950).pack(padx=20, pady=10)
        controls = ctk.CTkFrame(window, fg_color="transparent")
        controls.pack(fill="x", padx=20)
        window.languages = self._audience_languages()
        window.picker = ctk.CTkOptionMenu(controls, values=list(window.languages), command=lambda _: self._update_audience())
        window.picker.pack(side="left", padx=5)
        def resize(delta):
            window.font_size = max(18, min(72, window.font_size + delta))
            self._update_audience()
        for label, delta in (("A−", -4), ("A+", 4)):
            ctk.CTkButton(controls, text=label, width=50, command=lambda value=delta: resize(value)).pack(side="left", padx=4)
        def read_visible():
            selection = window.box._textbox.tag_ranges("sel")
            if selection:
                first = int(str(selection[0]).split(".")[0])
                end_row, end_column = str(selection[1]).split(".")
                last = int(end_row) - (1 if end_column == "0" else 0)
                items = selected_lines(window.speech_lines, first, last)
            else:
                items = list(window.speech_lines.values())[-1:]
            self.speak_items(items)
        ctk.CTkButton(controls, text=self.t("speech_read_selection"), command=read_visible).pack(side="right", padx=5)
        click_row = ctk.CTkFrame(window, fg_color="transparent")
        click_row.pack(fill="x", padx=25, pady=(8, 0))
        self._click_speech_checkbox(click_row).pack(side="left")
        ctk.CTkButton(click_row, text=self.t("speech_stop"), command=self.stop_speaking,
                      width=90, fg_color=PANEL).pack(side="right", padx=5)
        ToolTip(click_row, self.t("speech_click_help"))
        window.box = ctk.CTkTextbox(window, wrap="word", fg_color="#111C32")
        window.box.pack(fill="both", expand=True, padx=20, pady=20)
        self._bind_click_speech(window.box)
        self._update_audience()

    def edit_turn(self, key):
        if not self.transcript_data:
            return
        self.transcript_data = identified(self.transcript_data)
        target = next((item for item in self.transcript_data if item["segment_id"] == key), None)
        if target is None:
            return
        dialog = self._tool_dialog(self.t("review_turns"), 900, 690 if target.get("third_language") else 610)
        dialog.grab_set()
        dialog.t = self.t
        dialog.configure(fg_color="#08101F")
        ctk.CTkLabel(dialog, text=self.t("review_turns_help"), wraplength=830, justify="left").pack(padx=20, pady=12)
        choices = {f"{index + 1} · {item.get('source_text', item.get('text', ''))[:85]}": key
                   for index, item in enumerate(self.transcript_data) if item is target}
        selected = {"id": next(iter(choices.values()))}
        history = ctk.CTkLabel(dialog, text="", text_color="#9AA8BE")
        field_style = dict(height=76, font=("Segoe UI", 17), wrap="word", fg_color="#14243A",
                           border_width=1, border_color="#26405A", corner_radius=9)
        source = ctk.CTkTextbox(dialog, text_color="#F5F7FB", **field_style)
        source_preview = ctk.CTkLabel(dialog, text="", font=("Segoe UI", 18), wraplength=830,
                                     anchor="e", justify="right", text_color="#9AA8BE")
        translated = ctk.CTkTextbox(dialog, text_color="#68E3C0", **field_style)
        third = ctk.CTkTextbox(dialog, text_color="#8DBDFF", **field_style) if target.get("third_language") else None
        speaker = ctk.CTkEntry(dialog, fg_color="#14243A", placeholder_text=self.t("review_speaker"))
        language_row = ctk.CTkFrame(dialog, fg_color="transparent")
        language_row.grid_columnconfigure((0, 1), weight=1)
        code = ctk.CTkButton(language_row, fg_color="#21425D", text="", width=350)
        destination = ctk.CTkButton(language_row, fg_color="#20584F", text="", width=350)
        code.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        destination.grid(row=0, column=1, sticky="ew", padx=(5, 0))
        def choose_source_language(value):
            selected["language"] = value
            code.configure(text=language_label(value, self.t.language))
        code.configure(command=lambda: LanguagePickerDialog(dialog, selected.get("language"), choose_source_language))
        def choose_destination(value):
            selected["target"] = value
            destination.configure(text=language_label(value, self.t.language) if value else self.t("review_add_target"))
        destination.configure(command=lambda: LanguagePickerDialog(dialog, selected.get("target"), choose_destination))
        def current():
            return next((item for item in self.transcript_data if item.get("segment_id") == selected["id"]), None)
        def load(label):
            selected["id"] = choices[label]
            item = current()
            for widget, text in ((source, item.get("source_text", item.get("text", ""))), (translated, item.get("text", "") if "source_text" in item else "")):
                widget.delete("1.0", "end")
                widget.insert("1.0", text)
            if third is not None:
                third.delete("1.0", "end")
                third.insert("1.0", item.get("third_text", ""))
            speaker.delete(0, "end")
            speaker.insert(0, item.get("speaker", ""))
            choose_source_language(item.get("source_language", item.get("language", "und")))
            choose_destination(item.get("target_language"))
            history.configure(text=self.t("review_history", count=len(item.get("revisions", []))))
            update_preview()
        caption = next(iter(choices))
        ctk.CTkLabel(dialog, text=caption[:72], text_color="#68E3C0", anchor="w").pack(fill="x", padx=20)
        source_head = ctk.CTkFrame(dialog, fg_color="transparent")
        source_head.pack(fill="x", padx=20)
        ctk.CTkLabel(source_head, text=self.t("review_source")).pack(side="left")
        retry_cancel = threading.Event()

        def retry():
            from src.audio_excerpt import retry_turn

            item = current()
            if not item or self.busy or self.recorder.recording:
                return
            original = source.get("1.0", "end-1c")
            language = selected.get("language")
            retry_button.configure(state="disabled", text=self.t("retry_busy"))

            def recognize():
                try:
                    return retry_turn(self.engine, item, language, retry_cancel)
                except Exception:
                    return "retry_failed", ""

            def suggest(value):
                if retry_cancel.is_set() or not dialog.winfo_exists():
                    return
                retry_button.configure(state="normal", text=self.t("retry_turn"))
                if (not current() or original != source.get("1.0", "end-1c")
                        or selected.get("language") != language):
                    history.configure(text=self.t("retry_changed"))
                    return
                error, proposal = value
                if error or proposal == original.strip():
                    history.configure(text=self.t(error or "retry_same"))
                    return
                if messagebox.askyesno(self.t("retry_turn"), self.t("retry_proposal", text=proposal), parent=dialog):
                    source.delete("1.0", "end")
                    source.insert("1.0", proposal)
                    update_preview()
                    history.configure(text=self.t("retry_save"))

            self._workbench_job(recognize, suggest)

        retry_button = ctk.CTkButton(source_head, text=self.t("retry_turn"), command=retry,
                                     fg_color="#20584F", height=28, state="normal" if (
                                         target.get("audio_path") and not self.busy and not self.recorder.recording
                                     ) else "disabled")
        retry_button.pack(side="right")
        ToolTip(retry_button, self.t("retry_help"))
        dialog.bind("<Destroy>", lambda event: retry_cancel.set() if event.widget is dialog else None, add="+")
        source.pack(fill="x", padx=20, pady=4)
        def update_preview(*_):
            value, rtl = display_line(source.get("1.0", "end-1c")[:70])
            source_preview.configure(text=value if rtl else "")
            if rtl and not source_preview.winfo_manager():
                source_preview.pack(after=source, fill="x", padx=20, pady=2)
            elif not rtl:
                source_preview.pack_forget()
        source.bind("<KeyRelease>", update_preview)
        ctk.CTkLabel(dialog, text=self.t("review_translation")).pack(anchor="w", padx=20)
        translated.pack(fill="x", padx=20, pady=4)
        if third is not None:
            ctk.CTkLabel(dialog, text=self.t("review_third") + "  ·  " +
                         language_label(target["third_language"], self.t.language)).pack(anchor="w", padx=20)
            third.pack(fill="x", padx=20, pady=4)
        ctk.CTkLabel(dialog, text=self.t("review_speaker")).pack(anchor="w", padx=20)
        speaker.pack(fill="x", padx=20, pady=5)
        language_row.pack(fill="x", padx=20, pady=5)
        history.pack(pady=5)
        def commit(retranslate=False):
            item = current()
            if item is None:
                return
            source_value = source.get("1.0", "end-1c")
            translated_value = translated.get("1.0", "end-1c")
            if not selected.get("target") and (retranslate or translated_value.strip()):
                history.configure(text=self.t("review_add_target"))
                return
            third_value = third.get("1.0", "end-1c") if third is not None else None
            try:
                corrected = review_values(item, source_value, translated_value, normalize_language(selected.get("language")),
                                          speaker.get(), selected.get("target"), retranslate, third_text=third_value)
            except ValueError as error:
                messagebox.showerror(self.t("error"), str(error), parent=dialog)
                return
            self._apply_review(corrected)
            translated.delete("1.0", "end")
            translated.insert("1.0", corrected.get("text", "") if "source_text" in corrected else "")
            if third is not None:
                third.delete("1.0", "end")
                third.insert("1.0", corrected.get("third_text", ""))
            if retranslate:
                def operation():
                    with self.engine._load_lock:
                        self.engine.translator.load(self.hardware, allow_download=False,
                            allow_cpu_virtual_memory=self.selected_device == "cpu-virtual")
                        return retranslate_segment(corrected, self.engine.translator)
                def finished(result):
                    self._apply_retranslation(result)
                    if (dialog.winfo_exists() and selected["id"] == result.get("segment_id")
                            and source.get("1.0", "end-1c").strip() == source_value.strip()
                            and (third is None or third.get("1.0", "end-1c") == corrected.get("third_text", ""))
                            and translated.get("1.0", "end-1c") == corrected.get("text", "")):
                        load(caption)
                self._workbench_job(operation, finished)
            history.configure(text=self.t("review_history", count=len(corrected.get("revisions", []))))
        buttons = ctk.CTkFrame(dialog, fg_color="transparent")
        buttons.pack(fill="x", padx=20, pady=10)
        ctk.CTkButton(buttons, text=self.t("save"), fg_color="#68E3C0", text_color="#05261D", command=commit).pack(side="left", padx=5)
        ctk.CTkButton(buttons, text=self.t("review_retranslate"), command=lambda: commit(True)).pack(side="left", padx=5)
        ctk.CTkButton(buttons, text=self.t("review_audio"), command=lambda: self.replay_segment(current())).pack(side="left", padx=5)
        ctk.CTkButton(buttons, text=self.t("review_show_history"), command=lambda: messagebox.showinfo(self.t("review_show_history"), json.dumps(current().get("revisions", []), ensure_ascii=False, indent=2), parent=dialog)).pack(side="left", padx=5)
        load(next(iter(choices)))

    def _apply_review(self, item):
        self.apply_reviews([item])

    def apply_reviews(self, items):
        for item in items:
            self.session_controller.correct(item)
        self.transcript_data = self.session_controller.snapshot(self.transcript_data)
        self.render_transcript()
        self._save_review()

    def set_bookmark(self, item, value):
        key = item["segment_id"]
        for index, row in enumerate(self.transcript_data):
            if row.get("segment_id") == key:
                self.session_controller.bookmark(key, value)
                self.transcript_data[index] = dict(row, bookmark=value)
                self._recovery_dirty = True
                self._refresh_document_stats()
                self._save_review()
                break

    def _save_review(self):
        self._save_backup()
        if self.current_session_base and not self.private_mode and not self.recorder.recording and not self.busy:
            # Never overwrite one file's export with a combined multi-file timeline.
            try:
                base = self.current_session_base
                original_ids = self.__dict__.get("_session_export_ids")
                current_ids = tuple(row.get("segment_id") for row in self.transcript_data if row.get("input_mode") != "typed")
                if original_ids is not None and original_ids != current_ids:
                    base = self._new_output_base("Review")
                    self.current_session_base = base
                write_bundle(base, self.transcript_data, self.transcript_format_options())
                self._session_export_ids = current_ids
            except (OSError, ValueError, AttributeError, TypeError) as error:
                self._set_status(self.t("desk_save_failed", error=error))

    def _apply_retranslation(self, item):
        current = next((value for value in self.transcript_data if value.get("segment_id") == item.get("segment_id")), None)
        if (current is None or current.get("source_text") != item.get("source_text")
                or len(current.get("revisions", [])) != item.get("retranslated_from_revision")):
            self._set_status(self.t("review_stale"))
            return
        self._apply_review(item)

    def replay_segment(self, item):
        if item is None:
            return
        path = item.get("audio_path")
        if not path or not Path(path).is_file():
            self._set_status(self.t("speech_audio_unavailable"))
            return
        start, end = float(item.get("audio_start", item.get("start", 0))), float(item.get("audio_end", item.get("end", 0)))
        def operation(cancel):
            import sounddevice as sd

            from src.audio_excerpt import read_excerpt
            from src.jobs import JobCancelled
            try:
                audio = read_excerpt(path, start, end, cancel)
            except JobCancelled:
                return
            if len(audio) and not cancel.is_set():
                sd.play(audio, 16000)
                while sd.get_stream().active:
                    if cancel.wait(0.1):
                        sd.stop()
                        return
        self._start_speech_operation(operation)

    def _workbench_job(self, operation, completed):
        def worker():
            try:
                result = operation()
                self._safe_ui(completed, result)
            except Exception as error:
                self._safe_ui(self._set_status, self.t("workbench_failed", error=str(error)))
        thread = threading.Thread(target=worker, daemon=True, name="conversation-tools")
        self.tool_threads = [value for value in self.tool_threads if value.is_alive()]
        self.tool_threads.append(thread)
        thread.start()

    def compose_reply(self):
        dialog = self._tool_dialog(self.t("typed_reply"), 760, 430)
        ctk.CTkLabel(dialog, text=self.t("typed_reply_help"), wraplength=700).pack(padx=20, pady=15)
        text = ctk.CTkTextbox(dialog, height=220, font=("Segoe UI", 21))
        text.pack(fill="both", expand=True, padx=20)
        def submit():
            value = text.get("1.0", "end-1c").strip()
            if not value:
                return
            target = self.conversation_partner if self.conversation_partner != "auto" else None
            if target is None and self.engine.translator.router:
                target = next((code for code in self.engine.translator.router.pair if code != self.translation_target), None)
            if not target:
                self._set_status(self.t("reply_choose_language"))
                return
            source_language = self.translation_target
            controller = self.session_controller
            position = self.recording_offset if self.recorder.recording else max((item.get("end", 0) for item in self.transcript_data), default=0)
            dialog.destroy()
            def operation():
                with self.engine._load_lock:
                    self.engine.translator.load(self.hardware, allow_download=False,
                        allow_cpu_virtual_memory=self.selected_device == "cpu-virtual")
                    result = identified([{"start": position, "end": position, "source_text": value,
                                          "source_language": source_language, "target_language": target,
                                          "text": "", "input_mode": "typed", "words": []}])[0]
                    return retranslate_segment(result, self.engine.translator)
            def done(item):
                self._accept_reply(item, controller)
            self._workbench_job(operation, done)
        ctk.CTkButton(dialog, text=self.t("reply_translate_speak"), command=submit).pack(pady=15)

    def _accept_reply(self, item, controller):
        if controller is not self.session_controller:
            return
        self.session_controller.add_reply(item)
        self._apply_review(item)
        self.speak_items([(item["text"], item["target_language"])])

    def offline_prepare(self):
        if self.busy or self.recorder.recording:
            self._set_status(self.t("tools_idle"))
            return
        dialog = self._tool_dialog(self.t("offline_prepare"), 800, 730)
        content = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        content.pack(fill="both", expand=True, padx=8, pady=8)
        ctk.CTkLabel(content, text=self.t("offline_prepare_help"), wraplength=710, justify="left").pack(padx=25, pady=20)
        codes = [self.translation_target, self.conversation_partner, self.translation_third]
        codes += [item.get(field) for item in self.transcript_data[-20:] for field in ("source_language", "target_language", "third_language")]
        codes = list(dict.fromkeys(code for code in codes if code and code not in {"auto", "none", "und"}))
        ctk.CTkLabel(content, text=" · ".join(language_label(code, self.t.language) for code in codes), wraplength=700).pack(pady=10)
        model_choices = {"MADLAD 3B · 452 · standard": "madlad400-3b", "MADLAD 7B · 452 · expérimental / experimental · 8.3 GB": "madlad400-7b"}
        model_picker = ctk.CTkOptionMenu(content, values=list(model_choices), width=700)
        model_picker.set(next(label for label, code in model_choices.items() if code == self.settings.get("translation_model", "madlad400-3b")))
        model_picker.pack(pady=8)
        ToolTip(model_picker, self.t("translation_model_resources"))
        ctk.CTkLabel(content, text=self.t("translation_model_resources"), wraplength=710, justify="left").pack(padx=25, pady=3)
        context = ctk.BooleanVar(value=bool(self.settings.get("translation_context", False)))
        context_check = ctk.CTkCheckBox(content, text=self.t("context_translation"), variable=context)
        context_check.pack(pady=7)
        ToolTip(context_check, self.t("context_translation_help"))
        ctk.CTkLabel(content, text=self.t("glossary_label")).pack(anchor="w", padx=25, pady=(6, 0))
        glossary = ctk.CTkTextbox(content, height=90)
        glossary.insert("1.0", self.settings.get("translation_glossary", ""))
        glossary.pack(fill="x", padx=25, pady=7)
        ToolTip(glossary, self.t("glossary_help"))
        cache_label = ctk.CTkLabel(content, text=self.settings.get("translation_cache", "") or self.t("default_cache"), wraplength=700)
        cache_label.pack()
        def choose_cache():
            folder = filedialog.askdirectory(parent=dialog, title=self.t("translation_cache_choose"))
            if folder:
                self.settings.set("translation_cache", folder, save=True)
                cache_label.configure(text=folder)
        cache_button = ctk.CTkButton(content, text=self.t("translation_cache_choose"), command=choose_cache, width=330)
        cache_button.pack(pady=7)
        ToolTip(cache_button, self.t("translation_cache_help"))
        report = ctk.CTkLabel(content, text="", wraplength=700, justify="left")
        report.pack(padx=25, pady=20)
        buttons = []
        def save_preferences():
            self.settings.update({"translation_model": model_choices[model_picker.get()],
                                  "translation_context": bool(context.get()),
                                  "translation_glossary": glossary.get("1.0", "end-1c")[:6000]}, save=True)
            report.configure(text=self.t("translation_saved"))
        save = ctk.CTkButton(content, text=self.t("translation_save"), command=save_preferences, width=330)
        save.pack(pady=7)
        buttons.append(save)
        ToolTip(save, self.t("translation_save_help"))
        def prepare(download):
            if download and not messagebox.askyesno(self.t("offline_prepare"), self._voice_download_message(codes), parent=dialog):
                return
            for button in buttons:
                button.configure(state="disabled")
            save_preferences()
            config = self.job_config()
            options = replace(self.transcribe_options(config), offline=not download, original_callback=None, activity_callback=None)
            self._set_source_buttons_state("disabled")
            self.busy = True
            def operation():
                from src.offline_profile import prepare_profile
                return prepare_profile(self.engine, self.speech_output, options, config["model"], config["device"], codes, download)
            def finished(value):
                self.busy = False
                self._set_source_buttons_state("normal")
                if dialog.winfo_exists():
                    report.configure(text=value)
                    for button in buttons:
                        button.configure(state="normal")
                self._set_status(self.t("offline_complete"))
            def run():
                try:
                    value = operation()
                except Exception as error:
                    value = str(error)
                self._safe_ui(finished, value)
            thread = threading.Thread(target=run, daemon=True, name="offline-preparation")
            self.tool_threads.append(thread)
            thread.start()
        for key, download in (("offline_verify", False), ("offline_download", True)):
            button = ctk.CTkButton(content, text=self.t(key), command=lambda value=download: prepare(value), width=330)
            button.pack(pady=7)
            buttons.append(button)
            ToolTip(button, self.t("offline_verify_help" if not download else "offline_prepare_help"))

    def privacy_controls(self):
        if self.busy or self.recorder.recording:
            self._set_status(self.t("tools_idle"))
            return
        dialog = self._tool_dialog(self.t("privacy_controls"), 780, 440)
        ctk.CTkLabel(dialog, text=self.t("privacy_controls_help"), wraplength=710, justify="left").pack(padx=25, pady=25)
        active = ctk.BooleanVar(value=self.private_mode)
        def change():
            self.private_mode = bool(active.get())
            self._workspace_refresh()
            self._set_status(self.t("private_active" if self.private_mode else "private_inactive"))
        toggle = ctk.CTkCheckBox(dialog, text=self.t("private_toggle"), variable=active, command=change)
        toggle.pack(pady=12)
        ToolTip(toggle, self.t("privacy_controls_help"))
        for key, opening in (("private_save", False), ("private_open", True)):
            button = ctk.CTkButton(dialog, text=self.t(key), command=lambda value=opening: self.private_file(value))
            button.pack(pady=10)
            ToolTip(button, self.t("privacy_controls_help"))

    def private_file(self, opening=False):
        if self.busy or self.recorder.recording:
            return
        chooser = filedialog.askopenfilename if opening else filedialog.asksaveasfilename
        chosen = chooser(parent=self, defaultextension=".ltps", filetypes=[("Local Transcriber private", "*.ltps")])
        if not chosen:
            return
        password = simpledialog.askstring(self.t("privacy_controls"), self.t("private_password"), show="*", parent=self)
        if password is None:
            return
        try:
            if opening:
                path = Path(chosen)
                if path.stat().st_size > 33 * 1024 * 1024:
                    raise ValueError("Private session exceeds 32 MB")
                self.transcript_data = identified(decrypt_segments(path.read_bytes(), password))
                self.session_controller = SessionController()
                self.private_mode = True
                self.current_session_base = None
                self.render_transcript()
            else:
                confirmation = simpledialog.askstring(self.t("privacy_controls"), self.t("private_confirm"), show="*", parent=self)
                if confirmation != password:
                    raise ValueError(self.t("private_mismatch"))
                save_private(Path(chosen), self.transcript_data, password)
            self._set_status(self.t("private_active" if opening else "private_saved"))
        except Exception:
            messagebox.showerror(self.t("error"), self.t("private_error"), parent=self)
