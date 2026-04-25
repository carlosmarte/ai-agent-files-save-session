---
name: agent-save-session
description: Generic AI agent session exporter — produces a normalized JSON "Memento" plus a formatted artifact (md/json/html) under a configurable output directory. Adapter-based: auto-detects Claude Code or accepts generic JSONL/JSON sources. Optional PII redaction and token/cost telemetry. Trigger when the user asks to save, export, archive, snapshot, or persist an agent session for any agent (not just Claude Code).
allowed-tools: Bash,Read
argument-hint: "[session-name] [--format md|json|html] [--redact] [--telemetry] [--also-json] [--source <path>]"
disable-model-invocation: false
---

# Generic Agent Save Session

Export an active AI agent session to a timestamped artifact under
`$AGENT_SESSION_OUT` (default `/Users/Shared/autoload/AI-Agent-Sessions/`).

This is the agent-agnostic generalization of `save-session`. It produces a
normalized JSON "Memento" (schema `agent-session/v1`) that downstream skills
(`agent-session-mermaid`, `agent-session-diffmem`) consume directly without
re-parsing vendor-specific transcript formats.

## Architecture

- **Adapter** — discovers + parses vendor transcripts into a Memento.
- **Memento** — normalized, agent-agnostic snapshot. Decoupled from agent.
- **Formatter (Strategy)** — renders the Memento into the chosen format.
- **Middleware** — optional redaction + telemetry passes over the Memento.

Adding a new agent type means writing one Adapter class. Adding a new output
format means writing one Formatter class. The core export pipeline does not
change.

## Filename format

`{name}-{timestamp}-{uuid}.{ext}`

- `{name}` — slugified positional arg, defaults to basename of CWD.
- `{timestamp}` — UTC compact ISO 8601: `YYYYMMDDTHHMMSSZ`.
- `{uuid}` — first 8 hex chars of a fresh v4 UUID.
- `{ext}` — chosen by `--format`: `md`, `json`, or `html`.

## Adapters

| Adapter | Source |
| --- | --- |
| `claude-code` (default) | most recently modified `.jsonl` under `~/.claude/projects/<slug>/` |
| `jsonl` | `--source <file>.jsonl` (one message per line; `role` + `content`) |
| `json` | `--source <file>.json` (top-level array or `{"messages": [...]}`) |

Override with `--agent <name>`. Auto-detection uses the `--source` extension
when given; otherwise falls back to `claude-code`.

## Formats

- `md` — Markdown with metadata header, optional telemetry block, per-turn
  sections, fenced tool calls + results. *(default)*
- `json` — the normalized Memento as JSON (machine-readable).
- `html` — minimal standalone HTML document.

`--also-json` writes a sibling `.json` alongside any non-JSON format so a
Memento is always available for downstream skills.

## Middleware flags

- `--redact` — regex-based PII pass over text/thinking/tool_result/tool_use.
  Replaces matches with `<REDACTED:LABEL>` markers preserving structure.
  Patterns: emails, SSNs, credit cards, AWS access keys, `sk-`/`ghp_` API
  keys, bearer tokens, US phone numbers.
- `--telemetry` — appends a telemetry block: char counts, token estimates
  (chars/4 heuristic), tool call count, USD cost estimate using
  `$AGENT_SESSION_PRICE_IN` / `$AGENT_SESSION_PRICE_OUT` per million tokens
  (defaults: `3.0` / `15.0`).

## Steps

1. Run the exporter, forwarding `$ARGUMENTS`:

   ```bash
   python3 ~/.claude/skills/agent-save-session/scripts/save_session.py $ARGUMENTS
   ```

2. The script writes the artifact and prints its absolute path on stdout.
   With `--also-json`, two paths are printed (one per line).
3. Report the created path(s) back to the user. Do not echo file contents.

## Exit codes

- `0` — file(s) written; path(s) printed on stdout.
- `2` — no transcript discovered for the chosen adapter.

## Environment

- `AGENT_SESSION_OUT` — output directory (default
  `/Users/Shared/autoload/AI-Agent-Sessions`).
- `AGENT_SESSION_PRICE_IN`, `AGENT_SESSION_PRICE_OUT` — USD per million
  tokens for `--telemetry` cost estimation.

## Memento schema (`agent-session/v1`)

```
{
  "schema": "agent-session/v1",
  "agent": "claude-code|jsonl|json|...",
  "session_id": "<id-or-null>",
  "source": "<path-to-source-transcript>",
  "cwd": "<path-or-null>",
  "started_at": "<iso-or-null>",
  "last_activity_at": "<iso-or-null>",
  "exported_at": "<iso>",
  "turns": [
    {
      "role": "user|assistant|system",
      "timestamp": "<iso-or-null>",
      "is_meta": false,
      "blocks": [
        {"type": "text", "text": "..."},
        {"type": "thinking", "text": "..."},
        {"type": "tool_use", "name": "...", "input": {}, "id": "..."},
        {"type": "tool_result", "tool_use_id": "...", "content": "...", "is_error": false},
        {"type": "image", "placeholder": true},
        {"type": "summary", "text": "..."}
      ]
    }
  ],
  "telemetry": null
}
```

## Rules

- Do not rename, move, or delete the source transcript.
- Do not write outside the resolved output directory.
- Do not read or print the generated artifact back into the conversation —
  the file is the artifact.
- Do not commit anything in the target directory unless the user asks.
