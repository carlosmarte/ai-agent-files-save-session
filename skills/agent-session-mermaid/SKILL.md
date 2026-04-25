---
name: agent-session-mermaid
description: Generate a Mermaid flowchart from a normalized agent session memento (the JSON output of agent-save-session). Visualizes user prompts, tool calls, tool results, and assistant responses as a chronological decision tree. Trigger when the user asks to visualize, diagram, flowchart, or render the tool-call flow of a saved agent session.
allowed-tools: Bash,Read
argument-hint: "[path-to-memento.json|path-to-export.md] [--append] [--out <path>] [--raw]"
disable-model-invocation: false
---

# Agent Session Mermaid Flowchart

Transform a normalized session memento (the JSON output of
`agent-save-session`) into a Mermaid `flowchart TD` block visualizing the
chronological tool-call decision tree. Companion skill to `agent-save-session`.

## Input resolution

| Argument | Resolution |
| --- | --- |
| `path/to/memento.json` | use directly |
| `path/to/export.md` | use sibling `path/to/export.json` |
| *(omitted)* | use most recently modified `*.json` in `$AGENT_SESSION_OUT` |

`agent-save-session --also-json ...` is the easiest way to ensure a memento
exists alongside a markdown export.

## Output

Each block from the memento becomes a node:

| Memento block | Node shape | Color |
| --- | --- | --- |
| user `text` | stadium | blue |
| `tool_use` | rectangle | amber |
| `tool_result` | parallelogram | grey |
| assistant `text` | stadium | green |

Consecutive nodes are connected with directed edges. The result is a
top-down flowchart that exposes redundant retrievals, dead-end branches, and
unusually long tool chains at a glance.

## Output modes

- *(default)* — write to `<stem>.mermaid.md` beside the source memento.
- `--append` — splice the block into the matching `<stem>.md` between
  `<!-- agent-session-mermaid:begin -->` / `:end -->` markers
  (idempotent; replaces any prior block).
- `--out <path>` — write to an explicit path.
- `--raw` — emit Mermaid syntax only (no triple-backtick fence).

## Steps

1. Run the generator:

   ```bash
   python3 ~/.claude/skills/agent-session-mermaid/scripts/mermaid.py $ARGUMENTS
   ```

2. The script prints the absolute path of the file it wrote (or modified, in
   `--append` mode).
3. Report that path back to the user. Do not echo the Mermaid contents.

## Exit codes

- `0` — file written / appended.
- `2` — input not found, or memento JSON invalid.

## Environment

- `AGENT_SESSION_OUT` — directory scanned for the latest memento when no
  path is given (default `/Users/Shared/autoload/AI-Agent-Sessions`).

## Rules

- Do not modify the source memento `.json`.
- Do not write outside the resolved output path / target `.md`.
- Do not echo the generated Mermaid back into the conversation — the file is
  the artifact.
