"""Exercise the 4.1 desktop under Xvfb. Optional English documentation captures.

Run only on an isolated display. Supply --capture to create a gallery of real
windows with generated examples and simulated hardware. No live inputs.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import __version__  # noqa: E402
from src.audio import AudioRecorder  # noqa: E402
from src.gui import HistoryDialog, ModelSelectorDialog, TranscriberApp  # noqa: E402
from src.hardware import HardwareProfile  # noqa: E402
from src.history import HistoryStore, SessionRecord  # noqa: E402
from src.session import identified  # noqa: E402
from src.settings import SettingsStore  # noqa: E402


class Demo(TranscriberApp):
    def _start_microphone_monitor(self):
        pass


def examples():
    turns = [
        ("es", "Buenos días. ¿A qué hora sale el tren?", "Good morning. What time does the train leave?",
         "Bonjour. À quelle heure part le train ?"),
        ("en", "It leaves at 9 from platform 2.", "Sale a las 9 del andén 2.", "Il part à 9 h de la voie 2."),
        ("es", "¿Hay que cambiar de tren?", "Do I need to change trains?", "Est-ce que je dois changer de train ?"),
        ("en", "No, the train goes directly to the city centre.", "No, el tren va directo al centro.",
         "Non, le train va directement au centre-ville."),
        ("es", "¿Se puede comprar un billete aquí?", "Can I buy a ticket here?", "Puis-je acheter un billet ici ?"),
        ("en", "Yes, at the ticket counter.", "Sí, en la taquilla.", "Oui, au guichet."),
    ]
    return identified([dict(start=i * 5, end=i * 5 + 4, source_language=lang, source_text=source,
                            target_language="en" if lang == "es" else "es", text=translation, third_text=third,
                            third_language="fr", bookmark=i in (1, 3), language_uncertain=i == 4)
                       for i, (lang, source, translation, third) in enumerate(turns)])


def exercise(folder, capture):
    store = SettingsStore(folder / "settings.json")
    store.update(dict(preset="files", ui_language="en", check_updates=False, gpu_preload=False,
                      window_geometry="1320x990", ui_mode="simple", show_confidence=False,
                      translation_target="en", conversation_partner="es", translation_third="fr",
                      conversation_font_size=21, output_folder=str(folder / "output")), save=True)
    hardware = HardwareProfile("Test", "", "AMD64", "Example CPU", 8, 32, available_ram_gb=18, disk_free_gb=100,
                               nvidia_detected=True, ctranslate_cuda=True, gpu_vram_gb=12, gpu_vram_free_gb=10)
    hardware.refresh_resources = lambda: None
    app = Demo(hardware=hardware, settings=store, history=HistoryStore(folder / "history.sqlite3"))
    app.engine.cached_model_ids = lambda: set()
    errors = []
    app.report_callback_exception = lambda *exc: errors.append("".join(traceback.format_exception(*exc)))
    app.tk.createcommand("bgerror", lambda message: errors.append("Tcl: " + message))
    cases = []

    def pump(seconds=0.22):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.update()
            time.sleep(0.01)
        if errors:
            raise AssertionError(errors)

    def shot(name, window=None):
        if not capture:
            return
        from PIL import ImageGrab
        view = window or app
        view.geometry("+20+20")
        view.lift()
        pump(0.35)
        x, y = view.winfo_rootx(), view.winfo_rooty()
        width, height = view.winfo_width(), view.winfo_height()
        assert x >= 0 and y >= 0 and x + width <= view.winfo_screenwidth() and y + height <= view.winfo_screenheight()
        image = ImageGrab.grab((x, y, x + width, y + height))
        image.save(capture / f"local-transcriber-pro-{__version__}-{name}.jpg", quality=94, subsampling=0)

    try:
        app.geometry("1320x990+20+20")
        app.render_transcript()
        pump(1.0)
        assert app.turn_mode.get() and app.job_config()["file_language_by_turn"]
        app.turn_mode.toggle()
        assert not app.job_config()["file_language_by_turn"]
        app.turn_mode.toggle()
        shot("files")
        app.select_preset("universal")
        app.transcript_data = examples()[:3]
        app.render_transcript()
        app.translation_controls.update_pair(["es", "en"])
        app.textbox.see("1.0")
        app._set_status(app.t("progress_ready"))
        pump()
        shot("universal")
        app._append_segments(examples()[3:])
        app.open_audience()
        audience = app.audience_window
        audience.picker.set(next(label for label, code in audience.languages.items() if code == "en"))
        app._update_audience()
        pump()
        shot("audience", audience)
        audience.destroy()
        app.audience_window = None
        app.review_turns()
        view = app.turn_browser
        pump()
        assert len(view.visible) == 6
        view.box.selection_clear(0, "end")
        view.box.selection_set(1)
        view.preview()
        shot("review", view.dialog)
        view.by_language.set(next(key for key, value in view.languages.items() if value == "es"))
        view.refresh()
        assert len(view.visible) == 3 and all(row.language == "es" for row in view.visible)
        view.jump(2)
        assert view.current()["segment_id"] == app.transcript_data[4]["segment_id"]
        view.track.set(app.t("review_original"))
        with patch("src.desk_ui.filedialog.asksaveasfilename", return_value=str(folder / "spoken.txt")):
            app.open_result_var.set(False)
            view.export()
        assert "Buenos días" in (folder / "spoken.txt").read_text("utf-8")
        assert "Good morning" not in (folder / "spoken.txt").read_text("utf-8")
        view.track.set(app.t("desk_export"))
        view.reset()
        cases.append("turn-mode-filter-jump-and-track-export")
        view.filters.set(app.t("desk_flags"))
        view.refresh()
        assert len(view.visible) == 1
        view.filters.set(app.t("desk_marked"))
        view.refresh()
        assert len(view.visible) == 2
        view.bookmark()
        assert len(view.visible) == 1 and not app.transcript_data[1]["bookmark"]
        view.filters.set(app.t("desk_all"))
        view.query.insert(0, "DIAS")
        view.refresh()
        assert len(view.visible) == 1 and view.current()["segment_id"] == app.transcript_data[0]["segment_id"]
        with patch("src.desk_ui.filedialog.asksaveasfilename", return_value=str(folder / "print.html")):
            app.open_result_var.set(False)
            view.export()
        page = (folder / "print.html").read_text("utf-8")
        assert "Buenos días" in page and "platform" not in page
        view.edit()
        pump()
        edit = app.grab_current()
        assert edit and edit.title() == app.t("review_turns")
        shot("editor", edit)
        import customtkinter as ctk
        fields = [widget for widget in edit.winfo_children() if isinstance(widget, ctk.CTkTextbox)]
        assert len(fields) == 3 and "Bonjour" in fields[2].get("1.0", "end-1c")
        fields[2].delete("1.0", "end")
        fields[2].insert("1.0", "Bonjour, à quelle heure part le train ?")
        save = next(button for group in edit.winfo_children() for button in group.winfo_children()
                    if isinstance(button, ctk.CTkButton) and button.cget("text") == app.t("save"))
        save.invoke()
        assert app.transcript_data[0]["third_text"].startswith("Bonjour,")
        cases.append("third-language-manual-edit")
        edit.destroy()
        cases.append("review-flags-marks-search-export-and-edit")
        app.quick_actions()
        pump()
        quick = app.grab_current()
        assert quick and quick.title() == app.t("desk_actions")
        shot("actions", quick)
        quick.destroy()
        app.bookmark_last()
        assert app.transcript_data[-1]["bookmark"]
        app._toggle_services()
        pump()
        assert app.hardware_btn.winfo_ismapped()
        app._toggle_services()
        app.open_workspace_settings()
        pump()
        shot("settings", app.settings_window)
        app.close_workspace_settings()
        wizard = app.open_guided_setup()
        pump()
        shot("wizard", wizard)
        for _ in range(3):
            wizard.navigate(1)
            pump()
        shot("setup-review", wizard)
        wizard.destroy()
        cases.append("actions-settings-wizard")
        if capture:
            models = ModelSelectorDialog(app)
            shot("models", models)
            models.destroy()
            hardware.ram_gb, hardware.available_ram_gb = 4, 1.5
            hardware.nvidia_detected = hardware.ctranslate_cuda = False
            models = ModelSelectorDialog(app)
            shot("memory", models)
            models.destroy()
        app.select_preset("conference")
        app.transcript_data = identified([dict(start=i*4, end=i*4+3, speaker="Speaker 1", text=f"Phrase {i}.")
                                          for i in range(550)])
        app.render_transcript()
        app.textbox._textbox.yview_moveto(0.2)
        pump()
        anchor = app.textbox._textbox.index("@0,0")
        for i in range(550, 560):
            app._append_segments(identified([dict(start=i*4, end=i*4+3, speaker="Speaker 1", text=f"Phrase {i}.")]))
        pump()
        from src.transcript_format import format_transcript
        assert app._editor_text() == format_transcript(app.transcript_data, app.transcript_format_options())
        assert app.textbox._textbox.index("@0,0") == anchor
        assert "Phrase 559" in list(app.textbox._speech_lines.values())[-1][0]
        cases.append("paragraph-merge-preserves-scroll-text-and-speech")
        app._speaker_count_changed(3)
        assert app.job_config()["speaker_count"] == 3
        app.review_turns()
        browser = app.turn_browser
        browser.by_speaker.set("• Speaker 1")
        browser.refresh()
        assert len(browser.visible) == len(app.transcript_data) == 560
        browser.timeline.event_generate("<Button-1>", x=400, y=17)
        pump()
        browser.reset()
        with patch("src.desk_ui.simpledialog.askstring", return_value="Host"):
            app.turn_browser.rename()
        assert all(item["speaker"] == "Host" for item in app.transcript_data)
        app.turn_browser.dialog.destroy()
        app._apply_speaker_labels([dict(item, speaker="Speaker 2") for item in app.transcript_data])
        assert app.transcript_data[0]["speaker"] == "Host"
        app.clear_transcript()
        assert app.session_controller.snapshot([]) == []
        cases.append("speaker-count-rename-and-clean-document")
        for index, text in enumerate(["A train", "Le café", "Test"]):
            file = folder / f"sample-{index}.txt"
            file.write_text(text, "utf-8")
            app.history.add(SessionRecord.create(title=f"sample-{index}", task="conference",
                text_path=file, json_path=file.with_suffix(".json"), model="test", device="cpu", segments=[]))
        history = HistoryDialog(app)
        pump(0.6)
        assert len(history.records) == 3
        history.query.insert(0, "cafe")
        history._schedule_lookup()
        pump(0.6)
        assert len(history.records) == 1 and history.records[0].title == "sample-1"
        history.query.delete(0, "end")
        history._schedule_lookup()
        history.destroy()
        cases.append("background-text-search-and-immediate-close")
        pump()
        print(json.dumps({"version": __version__, "cases": cases, "errors": errors}))
    finally:
        app.running, app.closing = False, True
        app.destroy()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--capture", type=Path)
    args = parser.parse_args()
    if args.capture:
        if os.environ.get("LTP_ISOLATED_DISPLAY") != "1":
            raise SystemExit("Use a dedicated Xvfb display for documentation.")
        args.capture.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp, patch.object(AudioRecorder, "get_devices",
            return_value=(["0: Example microphone"], "0: Example microphone")), patch.object(
                AudioRecorder, "start_monitor", side_effect=AssertionError("microphone")):
        exercise(Path(temp), args.capture)


if __name__ == "__main__":
    main()
