import time

import pytest

from skydive.memory import Memory, SecretRejected
from skydive.timeparse import parse_when
from datetime import datetime


def test_facts_and_recall():
    m = Memory(":memory:")
    fid = m.remember("goal", "Wants an internship in 2027")
    assert m.remember("goal", "Wants an internship in 2027") == fid  # deduped
    assert m.recall("internship")[0]["id"] == fid
    assert m.forget(fid) and not m.recall("internship")


@pytest.mark.parametrize("bad", ["my password is hunter2", "key sk-abcdefghijklmnopqrstuvwx",
                                 "card 4111111111111111", "token: abc123"])
def test_secrets_rejected(bad):
    with pytest.raises(SecretRejected):
        Memory(":memory:").remember("x", bad)


def test_projects_tasks_reminders():
    m = Memory(":memory:")
    m.upsert_project("FinTrack", notes="dashboard done")
    m.upsert_project("fintrack", status="shipped")  # case-insensitive merge
    p = m.list_projects()
    assert len(p) == 1 and p[0]["status"] == "shipped" and p[0]["notes"] == "dashboard done"
    t = m.add_task("Solve 3 DSA problems"); m.complete_task(t)
    assert m.list_tasks() == []
    m.add_reminder("drink water", time.time() - 1); m.add_reminder("later", time.time() + 999)
    assert [r["text"] for r in m.due_reminders()] == ["drink water"]
    assert m.due_reminders() == []  # fires once


def test_parse_when():
    now = datetime(2026, 12, 19, 10, 0)
    assert parse_when("in 30m", now) == datetime(2026, 12, 19, 10, 30)
    assert parse_when("in 2h", now) == datetime(2026, 12, 19, 12, 0)
    assert parse_when("09:00", now) == datetime(2026, 12, 20, 9, 0)
    assert parse_when("2026-12-25 18:30", now) == datetime(2026, 12, 25, 18, 30)
    with pytest.raises(ValueError):
        parse_when("whenever", now)
