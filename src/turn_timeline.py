"""An indexed timeline for fast navigation of filtered transcripts."""
from __future__ import annotations

import tkinter as tk
from bisect import bisect_left

from src.utils import format_timestamp

PALETTE = ("#52D6B4", "#72AEFC", "#CD9BFA", "#F39882", "#5FD2EE", "#BCCB85")


class TurnTimeline(tk.Canvas):
    """Keep canvas size proportional to the screen, even on a long recording."""

    def __init__(self, parent, jump):
        super().__init__(parent, bg="#101E30", highlightthickness=0, bd=0, height=48, cursor="hand2")
        self.jump = jump
        self.all_rows, self.sorted_rows, self.times = (), (), ()
        self.duration, self.current = 1, None
        self.bind("<Configure>", lambda _: self.draw())
        self.bind("<Button-1>", self._go)

    def load(self, rows, visible):
        if rows is not self.all_rows:
            self.all_rows = rows
            self.duration = max(1, max((row.end for row in rows), default=0))
            self.colors = {code: PALETTE[index % len(PALETTE)]
                           for index, code in enumerate(dict.fromkeys(row.language for row in rows))}
        self.sorted_rows = sorted(enumerate(visible), key=lambda pair: pair[1].start)
        self.times = [row.start for _, row in self.sorted_rows]
        self.current = None
        self.draw()

    def _x(self, seconds):
        return 10 + int((self.winfo_width() - 20) * min(1, max(0, seconds / self.duration)))

    def draw(self):
        self.delete("all")
        width = self.winfo_width()
        if width < 80 or not self.sorted_rows:
            return
        self.create_rectangle(10, 11, width - 10, 23, fill="#213953", outline="")
        previous = -1
        for _, row in self.sorted_rows:
            start = self._x(row.start)
            if previous == start:
                continue
            previous = start
            end = max(start + 1, self._x(row.end) - 1)
            self.create_rectangle(start, 11, end, 23, fill=self.colors[row.language], outline="")
            if row.flags:
                self.create_rectangle(start, 24, max(start + 3, end), 27, fill="#FFBC60", outline="")
            if row.marked:
                self.create_text(start, 5, text="★", fill="#FFDA89", font=("Segoe UI", 9))
        for i in range(5 if width > 380 else 2):
            value = self.duration * (i / 4 if width > 380 else i)
            self.create_text(self._x(value), 37, text=format_timestamp(value, ".")[:8],
                             anchor="w" if i == 0 else "e" if value == self.duration else "center",
                             font=("Segoe UI", 9), fill="#B5CADD")
        self.highlight(self.current)

    def highlight(self, row):
        self.current = row
        self.delete("cursor")
        if row is not None:
            start = self._x(row.start)
            self.create_rectangle(start - 1, 9, max(start + 3, self._x(row.end)), 25, width=2,
                                  outline="#FFFFFF", tags="cursor")

    def _go(self, event):
        if not self.times:
            return
        time = (event.x - 10) * self.duration / max(1, self.winfo_width() - 20)
        pos = bisect_left(self.times, time)
        candidates = self.sorted_rows[max(0, pos - 1):pos + 1]
        selected, _ = min(candidates, key=lambda pair: max(0, pair[1].start - time, time - pair[1].end))
        self.jump(selected)
