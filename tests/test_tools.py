from skydive import tools

tools.load_all()


def run(ctx, tool_name, **kw):
    return tools.run(tool_name, ctx, kw)


def test_write_requires_approval_and_no_overwrite(ctx):
    f = ctx.allowed / "notes.txt"
    ctx.answers["reply"] = "n"
    assert "DENIED" in run(ctx, "write_text_file", path=str(f), content="hi")
    assert not f.exists()
    ctx.answers["reply"] = "y"
    assert "Wrote" in run(ctx, "write_text_file", path=str(f), content="hi")
    assert "already exists" in run(ctx, "write_text_file", path=str(f), content="x")
    assert f.read_text() == "hi"


def test_outside_allowed_blocked(ctx):
    assert "BLOCKED" in run(ctx, "read_text_file", path="/etc/hostname")
    assert "BLOCKED" in run(ctx, "run_command", command="git status", cwd="/")


def test_no_delete_tool():
    assert not any("delete" in n or "remove" in n for n in tools.REGISTRY)


def test_shell(ctx):
    assert "BLOCKED" in run(ctx, "run_command", command="rm -rf .", cwd=str(ctx.allowed))
    assert "hello" in run(ctx, "run_command", command="echo hello", cwd=str(ctx.allowed))
    ctx.answers["reply"] = "n"
    assert "DENIED" in run(ctx, "run_command", command="python -c 'print(1)'", cwd=str(ctx.allowed))


def test_organize_dry_run_then_apply(ctx):
    (ctx.allowed / "a.png").write_text("x"); (ctx.allowed / "b.py").write_text("x")
    assert "PREVIEW" in run(ctx, "organize_folder", path=str(ctx.allowed))
    assert (ctx.allowed / "a.png").exists()
    run(ctx, "organize_folder", path=str(ctx.allowed), dry_run=False)
    assert (ctx.allowed / "Images" / "a.png").exists() and (ctx.allowed / "Code" / "b.py").exists()


def test_open_app_allowlist(ctx):
    assert "not in the allow-list" in run(ctx, "open_app", name="rm")
    assert "only full http" in run(ctx, "open_url", url="file:///etc/passwd")


def test_memory_tools_refuse_secrets(ctx):
    assert "REFUSED" in run(ctx, "remember_fact", category="x", content="password is abc")
    assert "Saved" in run(ctx, "remember_fact", category="goal", content="learn Kafka")
    assert "Kafka" in run(ctx, "recall_facts", query="Kafka")


def test_project_scan(ctx):
    (ctx.allowed / "package.json").write_text('{"scripts":{"dev":"vite"},"dependencies":{"react":"18"}}')
    out = run(ctx, "project_scan", path=str(ctx.allowed))
    assert "dev" in out and "react" in out
