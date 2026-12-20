"""Tiny, predictable time parser for reminders. Accepts: 'in 30m', 'in 2h', 'in 1d',
'YYYY-MM-DD HH:MM', 'YYYY-MM-DDTHH:MM', or 'HH:MM' (today, or tomorrow if already past)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta


def parse_when(text: str, now: datetime | None = None) -> datetime:
    now = now or datetime.now()
    s = text.strip().lower()
    m = re.fullmatch(r"in\s+(\d+)\s*(m|min|mins|minutes?|h|hr|hrs|hours?|d|days?)", s)
    if m:
        n, unit = int(m.group(1)), m.group(2)[0]
        return now + {"m": timedelta(minutes=n), "h": timedelta(hours=n), "d": timedelta(days=n)}[unit]
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
    if m:
        t = now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
        return t if t > now else t + timedelta(days=1)
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text.strip(), fmt)
        except ValueError:
            pass
    raise ValueError("could not understand time; use 'in 30m', 'HH:MM' or 'YYYY-MM-DD HH:MM'")
