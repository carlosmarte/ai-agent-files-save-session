#!/usr/bin/env python3
"""Generate a Mermaid flowchart from a normalized session JSON memento.

Reads a JSON file produced by `agent-save-session` (with --format json or
--also-json) and emits a Mermaid `flowchart TD` block representing the
chronological flow: user prompts -> tool calls -> tool results ->
assistant responses.

Usage:
  mermaid.py [path]                          # explicit memento path
  mermaid.py [path-to-export.md]             # finds sibling .json
  mermaid.py                                 # latest .json in AGENT_SESSION_OUT
  mermaid.py --append                        # append the block to the matching .md
  mermaid.py --out <path>                    # write to a specific path
  mermaid.py --raw                           # print mermaid only (no fences)
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys

DEFAULT_SOURCE_DIR = pathlib.Path(
    os.environ.get("AGENT_SESSION_OUT", "/Users/Shared/autoload/AI-Agent-Sessions")
)


def resolve_input(arg: str | None) -> pathlib.Path:
    if arg:
        p = pathlib.Path(arg).expanduser()
        if p.suffix == ".md":
            j = p.with_suffix(".json")
            if not j.is_file():
                raise FileNotFoundError(
                    f"no sibling .json memento for {p} (expected {j})"
                )
            return j
        if not p.is_file():
            raise FileNotFoundError(f"memento not found: {p}")
        return p
    if not DEFAULT_SOURCE_DIR.is_dir():
        raise FileNotFoundError(f"output dir does not exist: {DEFAULT_SOURCE_DIR}")
    js = [p for p in DEFAULT_SOURCE_DIR.glob("*.json") if p.is_file()]
    if not js:
        raise FileNotFoundError(f"no .json memento in {DEFAULT_SOURCE_DIR}")
    return max(js, key=lambda p: p.stat().st_mtime)


def _trim(s: str, n: int) -> str:
    s = (s or "").replace("\n", " ").strip()
    if len(s) > n:
        s = s[: n - 1] + "…"
    # Mermaid label-safe: drop pipes/quotes
    return s.replace("|", "/").replace('"', "'")


def _summarize_args(d) -> str:
    if not isinstance(d, dict) or not d:
        return ""
    items = list(d.items())[:2]
    return "; ".join(f"{k}: {_trim(str(v), 30)}" for k, v in items)


def build_mermaid(memento: dict) -> str:
    nodes: list[tuple[str, str, str]] = []
    edges: list[tuple[str, str]] = []

    def add(label: str, kind: str) -> str:
        nid = f"N{len(nodes)}"
        nodes.append((nid, label, kind))
        return nid

    prev = None
    for turn in memento.get("turns", []):
        role = turn.get("role")
        for b in turn.get("blocks", []):
            t = b.get("type")
            nid = None
            if t == "text" and role == "user":
                nid = add(f"User: {_trim(b.get('text', ''), 60)}", "user")
            elif t == "text" and role == "assistant":
                nid = add(f"Assistant: {_trim(b.get('text', ''), 60)}", "assistant")
            elif t == "tool_use":
                argstr = _summarize_args(b.get("input", {}))
                label = f"Tool: {b.get('name', '?')}"
                if argstr:
                    label += f"<br/>{argstr}"
                nid = add(label, "tool")
            elif t == "tool_result":
                err = "ERROR: " if b.get("is_error") else ""
                nid = add(
                    f"Result: {err}{_trim(str(b.get('content', '')), 60)}",
                    "result",
                )
            else:
                continue
            if prev is not None:
                edges.append((prev, nid))
            prev = nid

    lines = ["flowchart TD"]
    shapes = {
        "user": ("([", "])"),
        "assistant": ("([", "])"),
        "tool": ("[", "]"),
        "result": ("[/", "/]"),
    }
    for nid, label, kind in nodes:
        l, r = shapes.get(kind, ("[", "]"))
        lines.append(f'    {nid}{l}"{label}"{r}')
    for a, b in edges:
        lines.append(f"    {a} --> {b}")

    classes = {
        "user": "fill:#e0f2fe,stroke:#0284c7",
        "assistant": "fill:#f0fdf4,stroke:#16a34a",
        "tool": "fill:#fef3c7,stroke:#d97706",
        "result": "fill:#f5f5f5,stroke:#525252",
    }
    for kind, style in classes.items():
        ids = [nid for nid, _, k in nodes if k == kind]
        if ids:
            lines.append(f"    classDef {kind} {style};")
            lines.append(f"    class {','.join(ids)} {kind};")

    return "\n".join(lines) + "\n"


def fenced(mermaid: str) -> str:
    return "```mermaid\n" + mermaid + "```\n"


MARKER_BEGIN = "<!-- agent-session-mermaid:begin -->"
MARKER_END = "<!-- agent-session-mermaid:end -->"


def append_to_md(md_path: pathlib.Path, block: str) -> None:
    text = md_path.read_text(encoding="utf-8")
    new_block = (
        f"\n{MARKER_BEGIN}\n## Tool flow\n\n{block}\n{MARKER_END}\n"
    )
    if MARKER_BEGIN in text and MARKER_END in text:
        before, _, rest = text.partition(MARKER_BEGIN)
        _, _, after = rest.partition(MARKER_END)
        text = before.rstrip() + new_block + after.lstrip("\n")
    else:
        text = text.rstrip() + "\n" + new_block
    md_path.write_text(text, encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="Mermaid flowchart from a session memento")
    ap.add_argument("path", nargs="?", default=None,
                    help="path to memento .json or matching .md (default: latest)")
    ap.add_argument("--append", action="store_true",
                    help="append the mermaid block to the matching .md file")
    ap.add_argument("--out", default=None,
                    help="explicit output path (default: <stem>.mermaid.md beside source)")
    ap.add_argument("--raw", action="store_true",
                    help="print mermaid syntax only (no code fence)")
    args = ap.parse_args()

    try:
        src = resolve_input(args.path)
    except FileNotFoundError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    try:
        memento = json.loads(src.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        print(f"ERROR: invalid memento JSON ({src}): {e}", file=sys.stderr)
        return 2

    mermaid = build_mermaid(memento)
    block = mermaid if args.raw else fenced(mermaid)

    if args.append:
        md = src.with_suffix(".md")
        if not md.is_file():
            print(f"ERROR: no matching .md for {src}", file=sys.stderr)
            return 2
        append_to_md(md, fenced(mermaid))
        print(str(md))
        return 0

    if args.out:
        out = pathlib.Path(args.out).expanduser()
    else:
        out = src.with_suffix(".mermaid.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(block, encoding="utf-8")
    print(str(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
