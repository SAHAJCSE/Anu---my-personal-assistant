"""File tools. Scoped to allowed folders. There is intentionally NO delete tool."""
from __future__ import annotations

import shutil
from collections import defaultdict
from pathlib import Path

from ..permissions import check_path
from . import tool

MAX_READ = 100_000
CATEGORIES = {
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"},
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".md", ".ppt", ".pptx", ".xls", ".xlsx", ".csv"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Code": {".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".html", ".css", ".json", ".sql", ".ipynb"},
    "Media": {".mp3", ".mp4", ".mkv", ".wav", ".mov"},
    "Installers": {".exe", ".msi", ".dmg", ".pkg", ".deb"},
}


def _ok(ctx, path):
    return check_path(path, ctx.settings.allowed_dirs)


@tool("list_dir", "List files and folders in an allowed directory.",
      {"path": {"type": "string"}}, ["path"])
def list_dir(ctx, path: str) -> str:
    p, why = _ok(ctx, path)
    if not p:
        return f"BLOCKED: {why}"
    if not p.is_dir():
        return f"ERROR: {p} is not a directory"
    items = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:200]
    return "\n".join(("[dir]  " if i.is_dir() else "[file] ") + i.name for i in items) or "(empty)"


@tool("read_text_file", "Read a UTF-8 text/code file (max ~100KB) from an allowed folder.",
      {"path": {"type": "string"}}, ["path"])
def read_text_file(ctx, path: str) -> str:
    p, why = _ok(ctx, path)
    if not p:
        return f"BLOCKED: {why}"
    if not p.is_file():
        return f"ERROR: {p} is not a file"
    data = p.read_bytes()[:MAX_READ]
    return data.decode("utf-8", errors="replace")


@tool("write_text_file", "Create a text file in an allowed folder (asks first). Refuses to overwrite "
      "unless overwrite=true.",
      {"path": {"type": "string"}, "content": {"type": "string"}, "overwrite": {"type": "boolean"}},
      ["path", "content"])
def write_text_file(ctx, path: str, content: str, overwrite: bool = False) -> str:
    p, why = _ok(ctx, path)
    if not p:
        return f"BLOCKED: {why}"
    if p.exists() and not overwrite:
        return f"ERROR: {p} already exists (pass overwrite=true to replace it)"
    verb = "overwrite" if p.exists() else "create"
    if not ctx.gate.confirm("write_file", f"{verb} {p} ({len(content)} chars)", allow_always=False):
        return "DENIED by user"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".skydive-tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(p)
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise
    return f"Wrote {p}"


@tool("make_dir", "Create a folder inside an allowed directory (asks first).",
      {"path": {"type": "string"}}, ["path"])
def make_dir(ctx, path: str) -> str:
    p, why = _ok(ctx, path)
    if not p:
        return f"BLOCKED: {why}"
    if not ctx.gate.confirm("make_dir", f"create folder {p}"):
        return "DENIED by user"
    p.mkdir(parents=True, exist_ok=True)
    return f"Created {p}"


@tool("move_file", "Move/rename a file within allowed folders (asks first). Never overwrites.",
      {"src": {"type": "string"}, "dst": {"type": "string"}}, ["src", "dst"])
def move_file(ctx, src: str, dst: str) -> str:
    s, why = _ok(ctx, src)
    if not s:
        return f"BLOCKED: {why}"
    d, why = _ok(ctx, dst)
    if not d:
        return f"BLOCKED: {why}"
    if not s.exists():
        return f"ERROR: {s} does not exist"
    if d.exists():
        return f"ERROR: {d} already exists - not overwriting"
    if not ctx.gate.confirm("move_file", f"move {s} -> {d}", allow_always=False):
        return "DENIED by user"
    d.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(s), str(d))
    return f"Moved {s} -> {d}"


@tool("organize_folder", "Sort loose files in a folder into subfolders by type (Images, Documents, Code...). "
      "Defaults to dry_run=true (preview only). Applying asks first. Never deletes or overwrites.",
      {"path": {"type": "string"}, "dry_run": {"type": "boolean"}}, ["path"])
def organize_folder(ctx, path: str, dry_run: bool = True) -> str:
    p, why = _ok(ctx, path)
    if not p:
        return f"BLOCKED: {why}"
    if not p.is_dir():
        return f"ERROR: {p} is not a directory"
    plan: dict[str, list[Path]] = defaultdict(list)
    for f in p.iterdir():
        if not f.is_file() or f.name.startswith(".") or f.is_symlink():
            continue
        ok_f, _ = _ok(ctx, f)
        if not ok_f:
            continue
        for cat, exts in CATEGORIES.items():
            if f.suffix.lower() in exts:
                plan[cat].append(f)
                break
    if not plan:
        return "Nothing to organize."
    summary = "\n".join(f"{cat}: {len(fs)} file(s)" for cat, fs in plan.items())
    if dry_run:
        return f"PREVIEW (nothing moved):\n{summary}"
    if not ctx.gate.confirm("organize", f"organize {sum(map(len, plan.values()))} files in {p}", allow_always=False):
        return "DENIED by user"
    moved = skipped = 0
    for cat, fs in plan.items():
        (p / cat).mkdir(exist_ok=True)
        for f in fs:
            target = p / cat / f.name
            if target.exists():
                skipped += 1
                continue
            shutil.move(str(f), str(target))
            moved += 1
    return f"Moved {moved} file(s), skipped {skipped} (name clash).\n{summary}"
