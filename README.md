# ai-agent-files-save-session

Three composable, agent-agnostic skills for AI session persistence. Generic
generalization of [`save-session`](~/.claude/skills/save-session/SKILL.md) —
applies the architectural patterns (Memento + Strategy), pluggable agent
adapters, optional PII redaction + cost telemetry, Mermaid flowchart
generation, and git-backed differential memory.

| Skill | Purpose |
| --- | --- |
| [`agent-save-session`](skills/agent-save-session/SKILL.md) | core exporter — Adapter + Strategy + Memento. Outputs md / json / html with optional `--redact` + `--telemetry`. |
| [`agent-session-mermaid`](skills/agent-session-mermaid/SKILL.md) | Mermaid `flowchart TD` from a memento JSON. Visualizes user/tool/result/assistant chains. |
| [`agent-session-diffmem`](skills/agent-session-diffmem/SKILL.md) | git-backed differential memory — single `state.md` + `state.json` per slot, one commit per invocation. |

## Install

```bash
./install.sh
```

Creates symlinks `~/.claude/skills/agent-save-session`,
`~/.claude/skills/agent-session-mermaid`,
`~/.claude/skills/agent-session-diffmem` pointing into this repo. Idempotent.

## Architecture

The three skills compose around a shared **normalized JSON memento**
(schema `agent-session/v1`). `agent-save-session` produces it; the other two
consume it directly without re-parsing vendor transcript formats.

```
                 +---------------------+
   transcript ---> agent-save-session  ---> {stem}.md  + {stem}.json
                 +---------------------+
                          |
                          | (memento JSON)
                          v
                 +---------------------+    +-------------------------+
                 | agent-session-mermaid |  | agent-session-diffmem  |
                 +---------------------+    +-------------------------+
                          |                          |
                          v                          v
                 {stem}.mermaid.md          $DIFFMEM/<slot>/state.{md,json}
                 (or appended to .md)       + git commit
```

### Adapters (Strategy at the input boundary)

| Adapter | Source |
| --- | --- |
| `claude-code` *(default)* | most-recent `.jsonl` under `~/.claude/projects/<slug>/` |
| `jsonl` | `--source <file>.jsonl` (one message/line) |
| `json` | `--source <file>.json` (array or `{"messages":[...]}`) |

Adding a new agent type = one new Adapter class. No core changes.

### Formatters (Strategy at the output boundary)

`md` (default) / `json` / `html`. Same pattern: one class per format.

### Middleware

- `--redact` — regex pass over text/thinking/tool_result/tool_use:
  emails, SSNs, credit cards, AWS keys, `sk-`/`ghp_` API keys, bearer
  tokens, US phones. Replaces with `<REDACTED:LABEL>` markers.
- `--telemetry` — char + token estimates (chars/4), tool call count, USD
  cost via `$AGENT_SESSION_PRICE_IN` / `$AGENT_SESSION_PRICE_OUT` per Mtok.

## Common workflows

```bash
# Save current Claude Code session as md + json
~/.claude/skills/agent-save-session/scripts/save_session.py my-session --also-json

# Add a Mermaid flowchart appended to the existing .md
~/.claude/skills/agent-session-mermaid/scripts/mermaid.py --append

# Track state over time in git-backed memory
~/.claude/skills/agent-session-diffmem/scripts/diffmem.py my-session

# Privacy-first export (redacted, machine-readable, with cost estimate)
~/.claude/skills/agent-save-session/scripts/save_session.py audit \
    --format json --redact --telemetry

# Export a non-Claude session (any provider that emits JSONL/JSON conversations)
~/.claude/skills/agent-save-session/scripts/save_session.py demo \
    --agent jsonl --source ./conversation.jsonl
```

## Environment

| Variable | Default | Purpose |
| --- | --- | --- |
| `AGENT_SESSION_OUT` | `/Users/Shared/autoload/AI-Agent-Sessions` | output directory for `agent-save-session`; default scan root for the others |
| `AGENT_SESSION_DIFFMEM` | `/Users/Shared/autoload/AI-Agent-DiffMem` | repo root for `agent-session-diffmem` |
| `AGENT_SESSION_PRICE_IN` | `3.0` | USD per million input tokens |
| `AGENT_SESSION_PRICE_OUT` | `15.0` | USD per million output tokens |

## Memento schema (`agent-session/v1`)

```jsonc
{
  "schema": "agent-session/v1",
  "agent": "claude-code|jsonl|json|...",
  "session_id": "...",
  "source": "...",
  "cwd": "...",
  "started_at": "...",
  "last_activity_at": "...",
  "exported_at": "...",
  "turns": [
    {
      "role": "user|assistant|system",
      "timestamp": "...",
      "is_meta": false,
      "blocks": [
        { "type": "text",        "text": "..." },
        { "type": "thinking",    "text": "..." },
        { "type": "tool_use",    "name": "...", "input": {}, "id": "..." },
        { "type": "tool_result", "tool_use_id": "...", "content": "...", "is_error": false },
        { "type": "image",       "placeholder": true },
        { "type": "summary",     "text": "..." }
      ]
    }
  ],
  "telemetry": null
}
```

## Out of scope

- Polyglot rewrites (Go / Rust / C#).
- RAG / vector indexing of the export directory.
- PDF rendering.
- Full session restore — requires agent cooperation, not just file reads.

The Memento format is intentionally simple so any of the above can be added
externally without touching these skills.
