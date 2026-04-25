---
name: agent-session-diffmem
description: Git-backed differential agent session memory. Maintains a single state.md + state.json inside a git repo and commits each invocation as a revision, replacing static-snapshot exports with diff-based history queryable via standard git tooling. Trigger when the user asks to track agent state over time, version session history, or replace per-turn snapshot files with diff-based memory.
allowed-tools: Bash,Read
argument-hint: "[slot-name] [--repo <dir>] [--source-json <path>] [--message <msg>]"
disable-model-invocation: false
---

# Agent Session DiffMem

Git-backed differential session memory. Replaces the `many-files-per-session`
persistence model (one growing `.md` per turn) with a `one-file + git history`
model: a single `state.md` + `state.json` per slot, committed as a revision
each time the skill runs.

Why: long-horizon agentic workflows accumulate massive duplicate context
across snapshot files. Versioning a single canonical state file lets git
itself store the deltas, and exposes history through `git log`, `git diff`,
and `git blame` — no separate vector index or summary table required.

## Repo layout

```
$AGENT_SESSION_DIFFMEM/                       (default: /Users/Shared/autoload/AI-Agent-DiffMem)
  README.md
  <slot-name>/
    state.md      # compact human-readable summary (latest user/assistant turn, tool sequence)
    state.json    # full normalized Memento (schema agent-session/v1)
```

Each invocation is one commit. The slot subdirectory lets multiple agents,
projects, or sessions share one repo without colliding.

## Behavior

1. Resolves the source memento — `--source-json <path>` if given, else the
   most recently modified `*.json` under `$AGENT_SESSION_OUT`.
2. Initializes the repo if missing (`git init` + a seed commit).
3. Renders `state.md` (compact summary: latest turns + tool call sequence)
   and `state.json` (full memento).
4. `git add` + `git commit`. If nothing changed in the index, exits 0
   without committing.

## Querying history

Standard git tooling on the repo path:

```bash
git -C $AGENT_SESSION_DIFFMEM log -- <slot>/state.md
git -C $AGENT_SESSION_DIFFMEM diff HEAD~5..HEAD -- <slot>/
git -C $AGENT_SESSION_DIFFMEM blame <slot>/state.md
```

## Steps

1. Run the differ:

   ```bash
   python3 ~/.claude/skills/agent-session-diffmem/scripts/diffmem.py $ARGUMENTS
   ```

2. The script either prints the new commit short-SHA + slot path, or
   `diffmem: no changes` if the state was already current.
3. Report that line back to the user. Do not echo the state file contents.

## Exit codes

- `0` — committed successfully, or no changes detected.
- `2` — source memento not found, or invalid JSON.
- `3` — git operation failed.

## Environment

- `AGENT_SESSION_DIFFMEM` — repo root (default
  `/Users/Shared/autoload/AI-Agent-DiffMem`).
- `AGENT_SESSION_OUT` — fallback source directory for the latest memento
  (default `/Users/Shared/autoload/AI-Agent-Sessions`).

## Composition

- Run `agent-save-session ... --also-json` first to ensure a memento exists.
- Run this skill to track state over time.
- Run `agent-session-mermaid` against the same memento for visualization.

## Rules

- Do not modify files inside the repo outside the slot directory.
- Do not push the repo to a remote unless the user explicitly asks.
- Do not echo commit diffs or state contents back into the conversation.
