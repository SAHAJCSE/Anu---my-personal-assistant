#!/usr/bin/env python3
"""SKYDIVE - personal AI operating companion.

  python main.py            text chat
  python main.py --topbar   floating top-bar UI with fast STT & captions (fast startup)
  python main.py --voice    voice mode (needs requirements-voice.txt)
  python main.py --doctor   check setup + API key
"""
from __future__ import annotations

import sys
from pathlib import Path

# Fast path: launch the floating top bar or animated setup wizard without paying heavy CLI imports first.
if "--setup" in sys.argv:
    from skydive.setup_wizard import run_setup_wizard
    raise SystemExit(run_setup_wizard())

if "--topbar" in sys.argv:
    from skydive.topbar import run_topbar
    raise SystemExit(run_topbar())

if getattr(sys, "frozen", False) and len(sys.argv) == 1:
    from skydive.config import ENV_PATH
    exe_stem = Path(sys.executable).stem.lower()
    if "setup" in exe_stem or not ENV_PATH.exists():
        from skydive.setup_wizard import run_setup_wizard
        raise SystemExit(run_setup_wizard(launch_after=True))
    from skydive.topbar import run_topbar
    raise SystemExit(run_topbar())

import argparse

import yaml

from skydive.config import settings
from skydive.context import Context
from skydive.memory import Memory
from skydive.permissions import Gate
from skydive.scheduler import ReminderScheduler

HELP = """Commands: /tasks  /projects  /facts  /reminders  /help  /quit
Everything else goes to SKYDIVE. Anything with side effects asks you first."""


def seed_projects(mem: Memory) -> None:
    if mem.get_meta("seeded"):
        return
    p = settings.config_dir / "seed_projects.yaml"
    if p.exists():
        for item in yaml.safe_load(p.read_text(encoding="utf-8")) or []:
            mem.upsert_project(item["name"], item.get("kind"), item.get("status"), item.get("notes"))
    mem.set_meta("seeded", "1")


def main() -> int:
    ap = argparse.ArgumentParser(description="SKYDIVE personal AI assistant")
    ap.add_argument("--topbar", action="store_true", help="floating top-bar UI with voice")
    ap.add_argument("--voice", action="store_true", help="voice mode")
    ap.add_argument("--doctor", action="store_true", help="check setup and API key")
    args = ap.parse_args()

    if args.doctor:
        from skydive.doctor import run
        return run()

    mem = Memory(settings.db_path)
    seed_projects(mem)
    auto_ok = (mem.get_meta("approvals") or settings.approvals) == "off"
    ctx = Context(memory=mem, gate=Gate(auto_approve=auto_ok), settings=settings)

    from skydive.agent import Agent
    try:
        agent = Agent(ctx)
    except RuntimeError as e:
        print(f"❌ {e}")
        return 1

    sched = ReminderScheduler(mem, lambda msg: print(f"\n{msg}\nyou ▸ ", end="", flush=True))
    sched.start()

    if args.voice:
        from skydive.voice import run_voice
        sched.notify = lambda msg: print(f"\n{msg}")
        run_voice(agent, settings)
        return 0

    print("SKYDIVE online. Type /help for commands, /quit to exit.")
    shortcuts = {
        "/tasks": lambda: __import__("skydive.tools.tasks", fromlist=["x"]).list_tasks(ctx),
        "/projects": lambda: __import__("skydive.tools.tasks", fromlist=["x"]).list_projects(ctx),
        "/reminders": lambda: __import__("skydive.tools.tasks", fromlist=["x"]).list_reminders(ctx),
        "/facts": lambda: "\n".join(f"#{f['id']} [{f['category']}] {f['content']}" for f in mem.recall(limit=50)) or "No facts yet.",
        "/help": lambda: HELP,
    }
    while True:
        try:
            text = input("\nyou ▸ ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye!")
            return 0
        if not text:
            continue
        if text in ("/quit", "/exit"):
            print("Bye! 👋")
            return 0
        if text in shortcuts:
            print(shortcuts[text]())
            continue
        print("SKYDIVE ▸ ", end="", flush=True)
        try:
            agent.chat(text, on_text=lambda d: print(d, end="", flush=True),
                       on_tool=lambda n, a: print(f"\n  ⚙ {n}", flush=True))
        except Exception as e:
            print(f"\n❌ {type(e).__name__}: {e}")
        print()


if __name__ == "__main__":
    sys.exit(main())
