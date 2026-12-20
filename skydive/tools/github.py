"""Read-only GitHub helpers using the public REST API (token optional)."""
from __future__ import annotations

import base64
import re

import requests

from . import tool

API = "https://api.github.com"
_GH_USER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_GH_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


def _validate_user(user: str) -> str:
    u = (user or "").strip()
    if not _GH_USER_RE.fullmatch(u):
        raise ValueError(f"invalid GitHub username: {user!r}")
    return u


def _validate_repo(ctx, repo: str) -> str:
    r = (repo or "").strip()
    if "/" in r:
        parts = r.split("/")
        if len(parts) != 2 or not _GH_USER_RE.fullmatch(parts[0]) or not _GH_REPO_RE.fullmatch(parts[1]):
            raise ValueError(f"invalid GitHub repo: {repo!r}")
        if parts[1] in (".", ".."):
            raise ValueError(f"invalid GitHub repo: {repo!r}")
        return f"{parts[0]}/{parts[1]}"
    owner = _validate_user(ctx.settings.github_user)
    if not _GH_REPO_RE.fullmatch(r) or r in (".", ".."):
        raise ValueError(f"invalid GitHub repo: {repo!r}")
    return f"{owner}/{r}"


def _get(ctx, path: str, **params):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "skydive-assistant"}
    if ctx.settings.github_token:
        headers["Authorization"] = f"Bearer {ctx.settings.github_token}"
    r = requests.get(f"{API}{path}", headers=headers, params=params, timeout=15)
    if r.status_code == 404:
        raise ValueError("not found (or private - set GITHUB_TOKEN)")
    if r.status_code == 403:
        raise ValueError("GitHub rate limit hit - set GITHUB_TOKEN in .env")
    r.raise_for_status()
    return r.json()


@tool("github_list_repos", "List the user's GitHub repositories (most recently updated first).",
      {"user": {"type": "string", "description": "defaults to the configured GitHub user"}})
def github_list_repos(ctx, user: str | None = None) -> str:
    u = _validate_user(user or ctx.settings.github_user)
    repos = _get(ctx, f"/users/{u}/repos", sort="updated", per_page=30)
    return "\n".join(f"- {r['name']} ({r['language'] or '?'}) ★{r['stargazers_count']} "
                     f"updated {r['pushed_at'][:10]} - {r['description'] or ''}" for r in repos) or "No repos."


@tool("github_repo_summary", "Summarize a repo: description, languages, open issues, README start.",
      {"repo": {"type": "string", "description": "owner/name or just name for the configured user"}}, ["repo"])
def github_repo_summary(ctx, repo: str) -> str:
    full = _validate_repo(ctx, repo)
    info = _get(ctx, f"/repos/{full}")
    langs = _get(ctx, f"/repos/{full}/languages")
    try:
        readme = base64.b64decode(_get(ctx, f"/repos/{full}/readme")["content"]).decode("utf-8", "replace")[:2500]
    except Exception:
        readme = "(no README)"
    return (f"{info['full_name']}: {info['description']}\nlanguages: {', '.join(langs)}\n"
            f"open issues: {info['open_issues_count']}, last push {info['pushed_at'][:10]}\n\nREADME:\n{readme}")


@tool("github_recent_commits", "Latest commits of a repo.",
      {"repo": {"type": "string"}, "count": {"type": "integer"}}, ["repo"])
def github_recent_commits(ctx, repo: str, count: int = 8) -> str:
    full = _validate_repo(ctx, repo)
    commits = _get(ctx, f"/repos/{full}/commits", per_page=max(1, min(int(count), 20)))
    return "\n".join(f"{c['sha'][:7]} {c['commit']['author']['date'][:10]} {c['commit']['message'].splitlines()[0]}"
                     for c in commits)
