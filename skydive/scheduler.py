"""Background thread that fires due reminders."""
from __future__ import annotations

import threading
from typing import Callable

from .memory import Memory


class ReminderScheduler:
    def __init__(self, memory: Memory, notify: Callable[[str], None], interval: float = 15.0):
        self.memory, self.notify, self.interval = memory, notify, interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="skydive-reminders")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def tick(self) -> int:
        due = self.memory.due_reminders()
        for r in due:
            self.notify(f"⏰ Reminder: {r['text']}")
        return len(due)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.tick()
            except Exception:  # keep the thread alive
                pass
