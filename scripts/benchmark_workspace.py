"""Measure 32 successive Tk transcript updates after 800 synthetic turns.

Run this script on a virtual Linux display in the checkout being measured.
No input device, inference model, persistent profile or remote service is used.
"""

from __future__ import annotations

import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))

from scripts.qa_workspace import WorkspaceApp  # noqa: E402
from src.audio import AudioRecorder  # noqa: E402
from src.hardware import HardwareProfile  # noqa: E402
from src.history import HistoryStore  # noqa: E402
from src.settings import SettingsStore  # noqa: E402
from src.transcript_format import format_transcript  # noqa: E402


def measure(app, bilingual):
    turns = [
        dict(segment_id=str(i), text="Meeting for project review, item number " + str(i) + ".",
             start=i * 4, end=i * 4 + 3, speaker="Speaker " + str(i // 5 % 3 + 1),
             words=[dict(start=i * 4, end=i * 4 + 1, word="review")] * 9,
             **(dict(source_text="Bonjour " + str(i), source_language="fr", target_language="en")
                if bilingual else {})) for i in range(832)
    ]
    app.transcript_data = turns[:800]
    app.render_transcript()
    app.update()
    start = perf_counter()
    for i in range(800, 832):
        if bilingual:
            app._replace_segments(turns[:i + 1])
        else:
            app._append_segments([turns[i]])
        app.update_idletasks()
    duration = perf_counter() - start
    assert "number 831" in app.textbox.get("1.0", "end")
    if not bilingual:
        assert app._editor_text() == format_transcript(app.transcript_data, app.transcript_format_options()).strip()
    print("bilingual" if bilingual else "paragraphs", round(duration, 4), "seconds", flush=True)


def main():
    with TemporaryDirectory() as temp, patch.object(AudioRecorder, "get_devices", return_value=([], None)):
        root = Path(temp)
        settings = SettingsStore(root / "settings.json")
        settings.update(dict(preset="files", ui_language="en", show_confidence=False, check_updates=False,
                             output_folder=str(root / "out"), window_geometry="1260x850"), save=True)
        app = WorkspaceApp(hardware=HardwareProfile("Test", "", "", "CPU", 8, 32, available_ram_gb=16),
                           settings=settings, history=HistoryStore(root / "history.db"))
        try:
            app.update()
            for bilingual in (False, True):
                measure(app, bilingual)
        finally:
            app.destroy()


if __name__ == "__main__":
    main()
