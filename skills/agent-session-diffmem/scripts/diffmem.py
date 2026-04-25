#!/usr/bin/env python3
"""Git-backed differential session memory.

Replaces the static-snapshot persistence model with a diff-based one:
maintains a single `state.md` (human-readable) + `state.json` (Memento)
inside a git repo, committing each invocation as a new revision. History is
queryable via standard `git log`, `git diff`, `git blame` — no separate
vector DB or summary index required.

Repo layout:
  $AGENT_SESSION_DIFFMEM/
    <slot>/
      state.md
      state.json

Each invocation:
  1. Resolves the source memento (latest .json in AGENT_SESSION_OUT, or --source-json).
  2. Renders state.md (compact summary) + state.json (full memento).
  3. git add + git commit. No-ops cleanly if nothing changed.

Usage:
  diffmem.py [slot-name]
              [--repo <dir>]
              [--source-json <path>]
              [--message <msg>]
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys

DEFAULT_REPO = pathlib.Path(
    os.environ.get("AGENT_SESSION_DIFFMEM", "/Users/Shared/autoload/AI-Agent-DiffMem")
)
DEFAULT_SOURCE_DIR = pathlib.Path(
    os.environ.get("AGENT_SESSION_OUT", "/Users/Shared/autoload/AI-Agent-Sessions")
)


def slugify(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")
    return s or "agent"


def latest_json(d: pathlib.Path):
    if not d.is_dir():
        return None
    js = [p for p in d.glob("*.json") if p.is_file()]
    return max(js, key=lambda p: p.stat().st_mtime) if js else None


def git(repo: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, check=False,
    )


def ensure_repo(repo: pathlib.Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    if not (repo / ".git").is_dir():
        r = git(repo, "init", "-q")
        if r.returncode != 0:
            raise RuntimeError(f"git init failed: {r.stderr.strip()}")
        # seed an initial commit so subsequent commits work cleanly
        readme = repo / "README.md"
        if not readme.exists():
            readme.write_text(
                "# Agent DiffMem\n\nGit-backed differential agent session memory.\n",
                encoding="utf-8",
            )
            git(repo, "add", "README.md")
            git(repo, "commit", "-q", "-m", "diffmem: init")


def _flatten_text(turn: dict) -> str:
    parts = []
    for b in turn.get("blocks", []):
        if b.get("type") == "text":
            parts.append(b.get("text", ""))
    return "\n\n".join(p for p in parts if p)


def render_state_md(memento: dict) -> str:
    turns = memento.get("turns", [])
    lines = [
        "# Agent State",
        "",
        f"- Agent: `{memento.get('agent', 'unknown')}`",
        f"- Session: `{memento.get('session_id') or 'unknown'}`",
        f"- CWD: `{memento.get('cwd') or 'unknown'}`",
        f"- Started: {memento.get('started_at') or 'unknown'}",
        f"- Last activity: {memento.get('last_activity_at') or 'unknown'}",
        f"- Exported: {memento.get('exported_at') or 'unknown'}",
        f"- Turns: {len(turns)}",
    ]

    telemetry = memento.get("telemetry")
    if telemetry:
        lines += [
            f"- Est tokens in/out: {telemetry.get('est_tokens_in', 0):,} / "
            f"{telemetry.get('est_tokens_out', 0):,}",
            f"- Est cost: ${telemetry.get('est_cost_usd', 0):.4f} USD",
        ]

    def has_text(turn):
        return any(
            b.get("type") == "text" and b.get("text")
            for b in turn.get("blocks", [])
        )

    last_user = next(
        (t for t in reversed(turns)
         if t.get("role") == "user" and not t.get("is_meta") and has_text(t)),
        None,
    )
    last_asst = next(
        (t for t in reversed(turns) if t.get("role") == "assistant" and has_text(t)),
        None,
    )

    lines += [""]
    if last_user:
        lines += [
            "## Latest user turn",
            "",
            _flatten_text(last_user) or "_(no text)_",
            "",
        ]
    if last_asst:
        lines += [
            "## Latest assistant turn",
            "",
            _flatten_text(last_asst) or "_(no text)_",
            "",
        ]

    tool_calls = []
    for t in turns:
        for b in t.get("blocks", []):
            if b.get("type") == "tool_use":
                tool_calls.append(b.get("name", "?"))
    if tool_calls:
        lines += ["## Tool call sequence", ""]
        lines += [f"{i + 1}. `{n}`" for i, n in enumerate(tool_calls)]
        lines += [""]

    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Git-backed differential session memory")
    ap.add_argument("name", nargs="?", default="agent",
                    help="slot name (subdir under repo); default 'agent'")
    ap.add_argument("--repo", default=None,
                    help="repo path (overrides AGENT_SESSION_DIFFMEM)")
    ap.add_argument("--source-json", default=None,
                    help="memento JSON path (default: latest in AGENT_SESSION_OUT)")
    ap.add_argument("--message", default=None,
                    help="commit message (default: <slot>: <session-id> @ <iso>)")
    args = ap.parse_args()

    repo = pathlib.Path(args.repo) if args.repo else DEFAULT_REPO

    if args.source_json:
        src = pathlib.Path(args.source_json).expanduser()
        if not src.is_file():
            print(f"ERROR: --source-json not found: {src}", file=sys.stderr)
            return 2
    else:
        src = latest_json(DEFAULT_SOURCE_DIR)
        if src is None:
            print(f"ERROR: no memento JSON in {DEFAULT_SOURCE_DIR}", file=sys.stderr)
            return 2

    try:
        memento = json.loads(src.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        print(f"ERROR: invalid memento JSON ({src}): {e}", file=sys.stderr)
        return 2

    try:
        ensure_repo(repo)
    except RuntimeError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 3

    slot_name = slugify(args.name)
    slot = repo / slot_name
    slot.mkdir(parents=True, exist_ok=True)

    state_md = slot / "state.md"
    state_json = slot / "state.json"
    state_md.write_text(render_state_md(memento), encoding="utf-8")
    state_json.write_text(
        json.dumps(memento, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    rel_md = state_md.relative_to(repo)
    rel_json = state_json.relative_to(repo)
    git(repo, "add", str(rel_md), str(rel_json))

    # check whether anything changed in the index
    diff = git(repo, "diff", "--cached", "--quiet")
    if diff.returncode == 0:
        print(f"diffmem: no changes ({slot})")
        return 0

    if args.message:
        msg = args.message
    else:
        sid = memento.get("session_id") or "unknown"
        ts = memento.get("exported_at") or datetime.datetime.now(
            datetime.timezone.utc
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        msg = f"{slot_name}: {sid} @ {ts}"

    r = git(repo, "commit", "-q", "-m", msg)
    if r.returncode != 0:
        print(f"ERROR: git commit failed: {r.stderr.strip()}", file=sys.stderr)
        return 3

    head = git(repo, "rev-parse", "--short", "HEAD").stdout.strip()
    print(f"diffmem: committed {head} -> {slot}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
