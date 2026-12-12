"""Keyboard navigation, searchable turn review and offline document export."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog

import customtkinter as ctk

from src.desk import fold, index_document, matching, printable_document
from src.review import audience_lines
from src.session import identified
from src.tooltip import ToolTip
from src.translation_ui import display_line
from src.utils import atomic_write_text, format_timestamp, timestamped_name

BG, PANEL, LIGHT = "#0A1321", "#192B40", "#E8F1FA"
MINT, INK = "#68E3C0", "#092921"


def results_box(master):
    frame = ctk.CTkFrame(master, fg_color=BG)
    frame.pack(fill="both", expand=True, padx=20, pady=8)
    box = tk.Listbox(frame, exportselection=False, activestyle="none", relief="flat", bd=0,
                     bg=BG, fg=LIGHT, selectbackground="#23544F", selectforeground="#EAFFFA",
                     highlightthickness=0, font=("Segoe UI", 12), height=5, width=1)
    scroll = ctk.CTkScrollbar(frame, command=box.yview)
    box.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    box.pack(side="left", fill="both", expand=True, padx=6, pady=6)
    return box


def fill(box, labels, selected=0):
    box.delete(0, "end")
    if labels:
        box.insert("end", *labels)
        box.selection_set(selected)
        box.activate(selected)
        box.see(selected)


def arrow(box, delta):
    if box.size():
        current = box.curselection()
        index = min(box.size() - 1, max(0, (current[0] if current else 0) + delta))
        box.selection_clear(0, "end")
        box.selection_set(index)
        box.activate(index)
        box.see(index)
        box.event_generate("<<ListboxSelect>>")
    return "break"


def search_field(dialog, text, box, activate, refresh):
    query = ctk.CTkEntry(dialog, placeholder_text=text, height=40, fg_color=PANEL, border_width=1,
                         border_color="#415E76", font=("Segoe UI", 15))
    query.pack(before=box.master, fill="x", padx=20, pady=(5, 0))
    query.bind("<Down>", lambda _: arrow(box, 1))
    query.bind("<Up>", lambda _: arrow(box, -1))
    box.bind("<Return>", lambda _: activate())
    query.bind("<Return>", lambda _: activate())
    box.bind("<Double-Button-1>", lambda _: activate())
    query.bind("<KeyRelease>", lambda event: refresh() if event.keysym not in {"Up", "Down", "Return"} else None)
    dialog.after(110, query.focus_set)
    return query


class DeskMixin:
    def quick_actions(self):
        from src.gui import HelpDialog, HistoryDialog
        from src.storage_ui import StorageDialog

        dialog = self._tool_dialog(self.t("desk_actions"), 600, 475)
        dialog.grab_set()
        ctk.CTkLabel(dialog, text=self.t("desk_actions"), font=("Segoe UI", 19, "bold")).pack(
            anchor="w", padx=20, pady=(16, 6))
        actions = [
            ("desk_open", self.review_turns, "Ctrl+J"),
            ("workspace_find", self.transcript_search.show, "Ctrl+F"),
            ("reading_view", self.toggle_reading_view, ""),
            ("desk_mark_last", self.bookmark_last, "Ctrl+B"),
            ("export_html", lambda: self.export_transcript(".html"), ""),
            ("history", lambda: HistoryDialog(self), ""),
            ("settings", self.open_workspace_settings, "Ctrl+,"),
            ("audience", self.open_audience, ""),
            ("typed_reply", self.compose_reply, ""),
            ("privacy_controls", self.privacy_controls, ""),
            ("vocabulary", self.edit_vocabulary, ""),
            ("offline_prepare", self.offline_prepare, ""),
            ("workspace_choose_model", self.open_model_selector, ""),
            ("speech_bank", self.open_voice_bank, ""),
            ("storage_short", lambda: StorageDialog(self), ""),
            ("setup_short", self.open_guided_setup, ""),
            ("help", lambda: HelpDialog(self), ""),
        ]
        for number, task in enumerate(("files", "universal", "conference", "dictation", "link"), 1):
            actions.append(("workspace_task_" + task, lambda value=task: self.select_preset(value), f"Ctrl+{number}"))
        available = [(self.t(key) + ("      " + shortcut if shortcut else ""), command)
                     for key, command, shortcut in actions]
        matches = []
        box = results_box(dialog)

        def refresh():
            words = fold(query.get()).split()
            matches[:] = [entry for entry in available if all(word in fold(entry[0]) for word in words)]
            fill(box, ["  " + label for label, _ in matches])

        def run():
            if selected := box.curselection():
                action = matches[selected[0]][1]
                dialog.destroy()
                self.after_idle(action)

        query = search_field(dialog, self.t("desk_search"), box, run, refresh)
        refresh()
        return "break"

    def bookmark_last(self):
        self._commit_editor_changes()
        if not self.transcript_data:
            self._set_status(self.t("no_text"))
            return "break"
        if not self.transcript_data[-1].get("segment_id"):
            self.transcript_data = identified(self.transcript_data)
        item = self.transcript_data[-1]
        mark = not item.get("bookmark")
        self.set_bookmark(item, mark)
        self._set_status(self.t("desk_added" if mark else "desk_removed",
                                 time=format_timestamp(float(item.get("start", 0)), ".")[:8]))
        return "break"

    def review_turns(self):
        self._commit_editor_changes()
        if not self.transcript_data:
            self._set_status(self.t("no_text"))
            return "break"
        self.transcript_data = identified(self.transcript_data)
        TurnBrowser(self)
        return "break"

    def save_printable(self, items):
        if not items:
            self._set_status(self.t("no_text"))
            return
        selected = filedialog.asksaveasfilename(parent=self, defaultextension=".html",
                                                initialfile=timestamped_name() + ".html",
                                                filetypes=[("HTML", "*.html")])
        if not selected:
            return
        try:
            atomic_write_text(Path(selected), printable_document(items, title=self.t("transcript"), language=self.t.language))
        except OSError as error:
            messagebox.showerror(self.t("error"), self.t("desk_save_failed", error=error), parent=self)
            return
        self._set_status(self.t("saved", path=selected))
        if self.open_result_var.get():
            self.open_file_safe(Path(selected))


class TurnBrowser:
    """Keep one list widget even for thousands of turns. Resolve actions by ID."""

    def __init__(self, app):
        self.app = app
        self.t = t = app.t
        self.owner = app.session_controller
        self.rows, self.visible = [], []
        self.items = {}
        app.turn_browser = self
        self.dialog = dialog = app._tool_dialog(t("desk_title"), 865, 625)
        dialog.bind("<Destroy>", self._closed, add="+")
        dialog.grab_set()
        header = ctk.CTkFrame(dialog, fg_color="transparent")
        header.pack(fill="x", padx=20, pady=(15, 4))
        ctk.CTkLabel(header, text=t("desk_title"), font=("Segoe UI", 21, "bold")).pack(side="left")
        self.count = ctk.CTkLabel(header, text="", text_color=MINT)
        self.count.pack(side="right")
        self.modes = {t("desk_" + name): name for name in ("all", "flags", "marked")}
        self.filters = ctk.CTkSegmentedButton(dialog, values=list(self.modes), command=lambda _: self.refresh(),
                                            height=34, fg_color=PANEL, unselected_color=PANEL, unselected_hover_color="#29485B",
                                            selected_color="#23665A", selected_hover_color="#247968")
        self.filters.set(t("desk_all"))
        self.filters.pack(fill="x", padx=20, pady=6)
        ctk.CTkLabel(dialog, text=t("desk_query"), text_color="#AAC0D5", anchor="w").pack(fill="x", padx=21)
        self.box = results_box(dialog)
        self.query = search_field(dialog, t("desk_query"), self.box, self.edit, self.refresh)
        self.box.bind("<<ListboxSelect>>", lambda _: self.preview())
        self.note = ctk.CTkLabel(dialog, text="", anchor="w", text_color="#F6C476", wraplength=760)
        self.note.pack(fill="x", padx=20)
        self.body = ctk.CTkTextbox(dialog, height=130, fg_color=PANEL, wrap="word", font=("Segoe UI", 17))
        self.body.pack(fill="x", padx=20, pady=(0, 6))
        for tag, color in (("original", LIGHT), ("translated", MINT)):
            self.body._textbox.tag_configure(tag, foreground=color, spacing3=5)
            self.body._textbox.tag_configure(tag + "_rtl", foreground=color, justify="right", spacing3=5)
        footer = ctk.CTkFrame(dialog, fg_color="transparent")
        footer.pack(fill="x", padx=16, pady=(6, 17))
        self.buttons = {}
        for key, action in (("desk_edit", self.edit), ("desk_mark", self.bookmark),
                            ("review_audio", self.replay), ("desk_rename", self.rename), ("desk_export", self.export)):
            primary = key == "desk_edit"
            button = ctk.CTkButton(footer, text=t(key), height=34, width=105, command=action,
                                   text_color=INK if primary else LIGHT, fg_color=MINT if primary else PANEL,
                                   hover_color="#8EEBD0" if primary else "#264460")
            button.pack(side="left", padx=4, expand=True, fill="x")
            self.buttons[key] = button
        ToolTip(self.buttons["desk_export"], t("desk_export_help"))
        self.version = None
        self.poll()

    def _closed(self, event):
        if event.widget is self.dialog and self.app.turn_browser is self:
            self.app.turn_browser = None
            self.rows.clear()
            self.items.clear()
            self.visible.clear()

    def poll(self):
        if self.app.session_controller is not self.owner:
            self.dialog.destroy()
            return
        if self.version != self.app.document_revision:
            self.reload()
        self.dialog.after(400, self.poll)

    def reload(self):
        selected = self.current()
        self.version = self.app.document_revision
        self.rows = index_document(self.app.transcript_data)
        self.items = {item["segment_id"]: item for item in self.app.transcript_data}
        self.refresh(selected and selected["segment_id"])

    def current(self):
        if selection := self.box.curselection():
            return self.items.get(self.visible[selection[0]].key)
        return None

    def refresh(self, keep=None):
        self.visible = matching(self.rows, self.query.get(), self.modes[self.filters.get()])
        position = next((i for i, row in enumerate(self.visible) if row.key == keep), 0)
        fill(self.box, [row.summary for row in self.visible], position)
        self.count.configure(text=self.t("desk_count", count=len(self.visible), total=len(self.rows)))
        self.preview()

    def preview(self):
        item = self.current()
        self.body.configure(state="normal")
        self.body.delete("1.0", "end")
        for button in self.buttons.values():
            button.configure(state="normal" if item else "disabled")
        if item:
            row = self.visible[self.box.curselection()[0]]
            self.note.configure(text="  ·  ".join(self.t("desk_" + flag) for flag in row.flags) or self.t("desk_hint"),
                                text_color="#F6C476" if row.flags else "#A4BCD0")
            self.buttons["desk_rename"].configure(state="normal" if item.get("speaker") and not self.app.busy else "disabled")
            self.buttons["desk_mark"].configure(text=self.t("desk_unmark" if row.marked else "desk_mark"))
            self.buttons["review_audio"].configure(state="normal" if item.get("audio_path") else "disabled")
            for code, value, tag in audience_lines([item]):
                text, rtl = display_line(f"[{code}] {value}" if code else value)
                self.body.insert("end", text + "\n", tag + ("_rtl" if rtl else ""))
        else:
            self.note.configure(text=self.t("desk_none"))
        self.body.configure(state="disabled")

    def edit(self):
        if item := self.current():
            self.dialog.destroy()
            self.app.edit_turn(item["segment_id"])

    def bookmark(self):
        if item := self.current():
            self.app.set_bookmark(item, not item.get("bookmark", False))
            self.reload()

    def replay(self):
        self.app.replay_segment(self.current())

    def rename(self):
        item = self.current()
        if not item or self.app.busy or not (speaker := item.get("speaker")):
            return
        from src.desk import same_voice
        targets = [other for other in self.items.values() if same_voice(item, other)]
        name = simpledialog.askstring(self.t("desk_rename"), self.t("desk_rename_help", name=speaker, count=len(targets)),
                                      initialvalue=speaker, parent=self.dialog)
        if not name or not name.strip() or name.strip() == speaker:
            return
        from src.desk import rename_voice
        changes = [rename_voice(other, name) for other in targets]
        self.app.apply_reviews(changes)
        self.reload()

    def export(self):
        self.app.save_printable([self.items[row.key] for row in self.visible])
