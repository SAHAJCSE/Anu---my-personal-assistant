"""Read-only developer helpers."""
from __future__ import annotations

import json
from collections import Counter

from ..permissions import check_path
from . import tool

SKIP = {"node_modules", ".git", "dist", "build", "__pycache__", ".venv", "venv", "target", ".next"}
MARKERS = {
    "package.json": "Node/JS (React/Vite if vite/react in deps)", "pom.xml": "Java (Maven)",
    "build.gradle": "Java/Kotlin (Gradle)", "requirements.txt": "Python", "pyproject.toml": "Python",
    "vite.config.js": "Vite", "vite.config.ts": "Vite", "docker-compose.yml": "Docker Compose",
    "Dockerfile": "Docker", "vercel.json": "Vercel", "supabase": "Supabase",
}


@tool("project_scan", "Inspect a local project folder: detected stack, npm scripts, file-type counts, "
      "top-level layout. Read-only.", {"path": {"type": "string"}}, ["path"])
def project_scan(ctx, path: str) -> str:
    p, why = check_path(path, ctx.settings.allowed_dirs)
    if not p:
        return f"BLOCKED: {why}"
    if not p.is_dir():
        return f"ERROR: {p} is not a directory"
    stack = [label for name, label in MARKERS.items() if (p / name).exists()]
    scripts = ""
    pkg = p / "package.json"
    if pkg.exists() and not pkg.is_symlink():
        ok_pkg, _ = check_path(pkg, ctx.settings.allowed_dirs)
        if ok_pkg:
            try:
                data = json.loads(pkg.read_bytes()[:200_000].decode("utf-8", errors="replace"))
                deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
                scripts = f"\nnpm scripts: {', '.join(data.get('scripts', {}))}\nkey deps: {', '.join(list(deps)[:15])}"
            except Exception:
                scripts = "\n(package.json unreadable)"
    counts: Counter = Counter()
    seen = 0
    for f in p.rglob("*"):
        seen += 1
        if seen > 10_000:
            break
        if any(part in SKIP for part in f.relative_to(p).parts):
            continue
        if f.is_file() and not f.is_symlink():
            counts[f.suffix.lower() or "(none)"] += 1
    top = sorted(x.name + ("/" if x.is_dir() else "") for x in p.iterdir() if x.name not in SKIP)[:40]
    return (f"{p}\nstack: {', '.join(stack) or 'unknown'}{scripts}\n"
            f"file types: {', '.join(f'{k}:{v}' for k, v in counts.most_common(8))}\ntop level: {', '.join(top)}")
