"""Tasks, reminders, project/learning tracking and a daily briefing."""
from __future__ import annotations

from datetime import datetime

from ..memory import SecretRejected
from ..timeparse import parse_when
from . import tool


@tool("add_task", "Add a to-do item. due is optional free text like '2026-12-25' or 'Friday'.",
      {"title": {"type": "string"}, "due": {"type": "string"}}, ["title"])
def add_task(ctx, title: str, due: str | None = None) -> str:
    try:
        return f"Task #{ctx.memory.add_task(title, due)} added"
    except SecretRejected as e:
        return f"REFUSED: {e}"


@tool("list_tasks", "List open tasks (include_done=true to also show completed).",
      {"include_done": {"type": "boolean"}})
def list_tasks(ctx, include_done: bool = False) -> str:
    rows = ctx.memory.list_tasks(include_done)
    return "\n".join(f"#{r['id']} [{'x' if r['done'] else ' '}] {r['title']}" + (f" (due {r['due']})" if r['due'] else "")
                     for r in rows) or "No tasks."


@tool("complete_task", "Mark a task done by id.", {"task_id": {"type": "integer"}}, ["task_id"])
def complete_task(ctx, task_id: int) -> str:
    return "Done" if ctx.memory.complete_task(task_id) else "ERROR: no such task"


@tool("set_reminder", "Schedule a reminder. when: 'in 30m', 'in 2h', 'HH:MM', or 'YYYY-MM-DD HH:MM' (local time).",
      {"text": {"type": "string"}, "when": {"type": "string"}}, ["text", "when"])
def set_reminder(ctx, text: str, when: str) -> str:
    due = parse_when(when)
    try:
        rid = ctx.memory.add_reminder(text, due.timestamp())
    except SecretRejected as e:
        return f"REFUSED: {e}"
    return f"Reminder #{rid} set for {due.strftime('%a %d %b %H:%M')}"


@tool("list_reminders", "List upcoming reminders.")
def list_reminders(ctx) -> str:
    rows = ctx.memory.upcoming_reminders()
    return "\n".join(f"#{r['id']} {datetime.fromtimestamp(r['due_ts']).strftime('%a %d %b %H:%M')} - {r['text']}"
                     for r in rows) or "No upcoming reminders."


@tool("update_project", "Create or update a project or learning goal. kind: 'project' or 'learning'. "
      "status e.g. planning/active/blocked/shipped/paused. notes = latest progress (no secrets).",
      {"name": {"type": "string"}, "kind": {"type": "string"}, "status": {"type": "string"},
       "notes": {"type": "string"}}, ["name"])
def update_project(ctx, name: str, kind: str | None = None, status: str | None = None,
                   notes: str | None = None) -> str:
    ctx.memory.upsert_project(name, kind, status, notes)
    return f"Updated {name}"


@tool("list_projects", "Show tracked projects/learning goals with status and notes.",
      {"kind": {"type": "string"}})
def list_projects(ctx, kind: str | None = None) -> str:
    rows = ctx.memory.list_projects(kind)
    return "\n".join(f"- {r['name']} [{r['kind']}/{r['status']}] {r['notes']}" for r in rows) or "Nothing tracked yet."


@tool("daily_briefing", "Everything needed to plan the day: open tasks, upcoming reminders, active projects.")
def daily_briefing(ctx) -> str:
    return (f"Now: {datetime.now().strftime('%A %d %b %Y %H:%M')}\n\nTASKS\n{list_tasks(ctx)}\n\n"
            f"REMINDERS\n{list_reminders(ctx)}\n\nPROJECTS\n{list_projects(ctx)}")
