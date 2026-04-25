#!/usr/bin/env python3
"""Generic agent session exporter.

Discovers and exports an active AI agent session to a timestamped artifact.
Produces a normalized JSON "Memento" plus a formatted artifact (md/json/html).

Architecture:
- Adapter: discovers + parses vendor-specific transcripts into a Memento.
- Memento: normalized, agent-agnostic snapshot (schema agent-session/v1).
- Formatter (Strategy): renders the Memento into the chosen output format.
- Middleware: optional redaction + telemetry passes over the Memento.

Adapters:
  claude-code  ~/.claude/projects/<slug>/*.jsonl (most recent)   [default]
  jsonl        --source <file>.jsonl (one message/line)
  json         --source <file>.json  (array or {"messages":[...]})

Formats: md (default), json, html
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import re
import sys
import uuid
from abc import ABC, abstractmethod
from typing import Any

DEFAULT_OUT = pathlib.Path(
    os.environ.get("AGENT_SESSION_OUT", "/Users/Shared/autoload/AI-Agent-Sessions")
)

SCHEMA_VERSION = "agent-session/v1"


# ---------------------------------------------------------------------------
# Memento
# ---------------------------------------------------------------------------

class SessionMemento:
    """Normalized, agent-agnostic session snapshot."""

    def __init__(self, agent, session_id, source, cwd, started_at, last_at, turns):
        self.agent = agent
        self.session_id = session_id
        self.source = source
        self.cwd = cwd
        self.started_at = started_at
        self.last_at = last_at
        self.turns = turns
        self.exported_at = datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        self.telemetry = None

    def to_dict(self):
        return {
            "schema": SCHEMA_VERSION,
            "agent": self.agent,
            "session_id": self.session_id,
            "source": self.source,
            "cwd": self.cwd,
            "started_at": self.started_at,
            "last_activity_at": self.last_at,
            "exported_at": self.exported_at,
            "turns": self.turns,
            "telemetry": self.telemetry,
        }


# ---------------------------------------------------------------------------
# Adapters
# ---------------------------------------------------------------------------

class Adapter(ABC):
    name: str

    @abstractmethod
    def discover(self, args): ...

    @abstractmethod
    def parse(self, path): ...


def _normalize_anthropic_blocks(content: Any) -> list[dict]:
    """Normalize Anthropic-style content arrays into Memento blocks."""
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    if not isinstance(content, list):
        return [{"type": "text", "text": json.dumps(content, ensure_ascii=False)}]
    out = []
    for item in content:
        if isinstance(item, str):
            if item:
                out.append({"type": "text", "text": item})
            continue
        if not isinstance(item, dict):
            out.append({"type": "text", "text": json.dumps(item, ensure_ascii=False)})
            continue
        t = item.get("type")
        if t == "text":
            txt = item.get("text", "")
            if txt:
                out.append({"type": "text", "text": txt})
        elif t == "thinking":
            out.append({"type": "thinking", "text": item.get("thinking", "")})
        elif t == "tool_use":
            out.append({
                "type": "tool_use",
                "name": item.get("name", ""),
                "input": item.get("input", {}),
                "id": item.get("id"),
            })
        elif t == "tool_result":
            inner = item.get("content", "")
            if isinstance(inner, list):
                inner = "\n".join(
                    (i.get("text", "") if isinstance(i, dict) else str(i)) for i in inner
                )
            out.append({
                "type": "tool_result",
                "tool_use_id": item.get("tool_use_id"),
                "content": inner,
                "is_error": bool(item.get("is_error")),
            })
        elif t == "image":
            out.append({"type": "image", "placeholder": True})
        else:
            out.append({"type": "raw", "data": item})
    return out


class ClaudeCodeAdapter(Adapter):
    name = "claude-code"

    def discover(self, args):
        cwd = args.cwd or os.environ.get("PWD") or os.getcwd()
        slug = cwd.replace("/", "-")
        proj = pathlib.Path.home() / ".claude" / "projects" / slug
        if not proj.is_dir():
            return None
        jsonls = [p for p in proj.glob("*.jsonl") if p.is_file()]
        if not jsonls:
            return None
        return max(jsonls, key=lambda p: p.stat().st_mtime)

    def parse(self, path):
        entries = []
        with path.open("r", encoding="utf-8") as f:
            for raw in f:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    entries.append(json.loads(raw))
                except json.JSONDecodeError:
                    continue

        session_id = next((e.get("sessionId") for e in entries if e.get("sessionId")), None)
        cwd = next((e.get("cwd") for e in entries if e.get("cwd")), None)
        timestamps = [e.get("timestamp") for e in entries if e.get("timestamp")]
        first_ts = timestamps[0] if timestamps else None
        last_ts = timestamps[-1] if timestamps else None

        turns = []
        for e in entries:
            etype = e.get("type")
            msg = e.get("message") or {}
            role = msg.get("role") if isinstance(msg, dict) else None

            if etype == "summary":
                turns.append({
                    "role": "system",
                    "timestamp": e.get("timestamp"),
                    "is_meta": True,
                    "blocks": [{"type": "summary", "text": e.get("summary", "")}],
                })
                continue

            if etype not in ("user", "assistant"):
                continue

            content = msg.get("content", "") if isinstance(msg, dict) else ""
            blocks = _normalize_anthropic_blocks(content)
            if not blocks:
                continue

            turns.append({
                "role": role or etype,
                "timestamp": e.get("timestamp"),
                "is_meta": bool(e.get("isMeta")),
                "blocks": blocks,
            })

        return SessionMemento(
            agent=self.name,
            session_id=session_id,
            source=str(path),
            cwd=cwd,
            started_at=first_ts,
            last_at=last_ts,
            turns=turns,
        )


class GenericJsonlAdapter(Adapter):
    name = "jsonl"

    def discover(self, args):
        if not args.source:
            return None
        p = pathlib.Path(args.source).expanduser()
        return p if p.is_file() else None

    def parse(self, path):
        turns = []
        first_ts = last_ts = None
        with path.open("r", encoding="utf-8") as f:
            for raw in f:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    e = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                role = e.get("role") or "user"
                ts = e.get("timestamp") or e.get("created_at")
                if ts and not first_ts:
                    first_ts = ts
                if ts:
                    last_ts = ts
                content = e.get("content", "")
                blocks = (
                    [{"type": "text", "text": content}]
                    if isinstance(content, str)
                    else _normalize_anthropic_blocks(content)
                )
                turns.append({
                    "role": role,
                    "timestamp": ts,
                    "is_meta": bool(e.get("is_meta")),
                    "blocks": blocks,
                })
        return SessionMemento(
            agent=self.name,
            session_id=None,
            source=str(path),
            cwd=None,
            started_at=first_ts,
            last_at=last_ts,
            turns=turns,
        )


class GenericJsonAdapter(Adapter):
    name = "json"

    def discover(self, args):
        if not args.source:
            return None
        p = pathlib.Path(args.source).expanduser()
        return p if p.is_file() else None

    def parse(self, path):
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            messages = data.get("messages") or data.get("turns") or []
            sid = data.get("session_id")
        elif isinstance(data, list):
            messages = data
            sid = None
        else:
            messages = []
            sid = None

        turns = []
        first_ts = last_ts = None
        for m in messages:
            if not isinstance(m, dict):
                continue
            role = m.get("role") or "user"
            ts = m.get("timestamp") or m.get("created_at")
            if ts and not first_ts:
                first_ts = ts
            if ts:
                last_ts = ts
            content = m.get("content", "")
            blocks = (
                [{"type": "text", "text": content}]
                if isinstance(content, str)
                else _normalize_anthropic_blocks(content)
            )
            turns.append({
                "role": role,
                "timestamp": ts,
                "is_meta": bool(m.get("is_meta")),
                "blocks": blocks,
            })
        return SessionMemento(
            agent=self.name,
            session_id=sid,
            source=str(path),
            cwd=None,
            started_at=first_ts,
            last_at=last_ts,
            turns=turns,
        )


ADAPTERS = {
    "claude-code": ClaudeCodeAdapter,
    "jsonl": GenericJsonlAdapter,
    "json": GenericJsonAdapter,
}


def auto_detect_adapter(args):
    if args.source:
        ext = pathlib.Path(args.source).suffix
        if ext == ".jsonl":
            return GenericJsonlAdapter()
        if ext == ".json":
            return GenericJsonAdapter()
    return ClaudeCodeAdapter()


# ---------------------------------------------------------------------------
# Middleware: redaction
# ---------------------------------------------------------------------------

REDACTION_PATTERNS = [
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("CREDIT_CARD", re.compile(r"\b\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{1,4}\b")),
    ("AWS_ACCESS_KEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("API_KEY_SK", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("GITHUB_PAT", re.compile(r"\bghp_[A-Za-z0-9]{36}\b")),
    ("BEARER", re.compile(r"\bBearer\s+[A-Za-z0-9._-]{20,}\b", re.IGNORECASE)),
    ("PHONE_US", re.compile(r"\b\d{3}-\d{3}-\d{4}\b")),
]


def redact_text(text):
    if not isinstance(text, str):
        return text
    out = text
    for label, rx in REDACTION_PATTERNS:
        out = rx.sub(f"<REDACTED:{label}>", out)
    return out


def redact_memento(m):
    for turn in m.turns:
        for block in turn.get("blocks", []):
            t = block.get("type")
            if t in ("text", "thinking", "summary"):
                block["text"] = redact_text(block.get("text", ""))
            elif t == "tool_result":
                block["content"] = redact_text(block.get("content", ""))
            elif t == "tool_use":
                inp = block.get("input")
                if isinstance(inp, dict):
                    block["input"] = {
                        k: (redact_text(v) if isinstance(v, str) else v)
                        for k, v in inp.items()
                    }


# ---------------------------------------------------------------------------
# Middleware: telemetry
# ---------------------------------------------------------------------------

PRICING = {
    "input": float(os.environ.get("AGENT_SESSION_PRICE_IN", "3.0")),
    "output": float(os.environ.get("AGENT_SESSION_PRICE_OUT", "15.0")),
}


def estimate_telemetry(m):
    in_chars = 0
    out_chars = 0
    tool_calls = 0
    for turn in m.turns:
        role = turn.get("role")
        for block in turn.get("blocks", []):
            t = block.get("type")
            if t == "text":
                if role == "assistant":
                    out_chars += len(block.get("text", ""))
                else:
                    in_chars += len(block.get("text", ""))
            elif t == "thinking":
                out_chars += len(block.get("text", ""))
            elif t == "tool_use":
                tool_calls += 1
                out_chars += len(json.dumps(block.get("input", {}), ensure_ascii=False))
            elif t == "tool_result":
                in_chars += len(str(block.get("content", "")))
    in_tok = in_chars // 4
    out_tok = out_chars // 4
    cost = (in_tok / 1_000_000) * PRICING["input"] + (out_tok / 1_000_000) * PRICING["output"]
    return {
        "char_in": in_chars,
        "char_out": out_chars,
        "est_tokens_in": in_tok,
        "est_tokens_out": out_tok,
        "tool_calls": tool_calls,
        "est_cost_usd": round(cost, 6),
        "pricing_usd_per_mtok": PRICING,
        "tokens_per_char_assumed": 0.25,
    }


# ---------------------------------------------------------------------------
# Formatters (Strategy)
# ---------------------------------------------------------------------------

class Formatter(ABC):
    ext: str

    @abstractmethod
    def render(self, m, name): ...


class MarkdownFormatter(Formatter):
    ext = "md"

    def render(self, m, name):
        lines = [
            f"# Session: {name}",
            "",
            f"- Agent: `{m.agent}`",
            f"- Source: `{m.source}`",
            f"- Session: `{m.session_id or 'unknown'}`",
            f"- CWD: `{m.cwd or 'unknown'}`",
            f"- Started: {m.started_at or 'unknown'}",
            f"- Last activity: {m.last_at or 'unknown'}",
            f"- Exported: {m.exported_at}",
        ]
        if m.telemetry:
            t = m.telemetry
            lines += [
                "",
                "## Telemetry",
                "",
                f"- Estimated input tokens: {t['est_tokens_in']:,}",
                f"- Estimated output tokens: {t['est_tokens_out']:,}",
                f"- Tool calls: {t['tool_calls']}",
                f"- Estimated cost: ${t['est_cost_usd']:.4f} USD "
                f"(in={t['pricing_usd_per_mtok']['input']}, "
                f"out={t['pricing_usd_per_mtok']['output']} per Mtok)",
            ]
        lines += ["", "---", ""]
        for turn in m.turns:
            role = turn.get("role", "user")
            is_meta = turn.get("is_meta")
            header = {
                "user": "## User (meta)" if is_meta else "## User",
                "assistant": "## Assistant",
                "system": "## System",
            }.get(role, f"## {role.title()}")
            body = self._render_blocks(turn.get("blocks", []))
            if not body.strip():
                continue
            lines += [header, "", body, ""]
        return "\n".join(lines).rstrip() + "\n"

    def _render_blocks(self, blocks):
        parts = []
        for b in blocks:
            t = b.get("type")
            if t == "text":
                parts.append(b.get("text", ""))
            elif t == "thinking":
                parts.append(
                    f"<details><summary>thinking</summary>\n\n{b.get('text','')}\n\n</details>"
                )
            elif t == "tool_use":
                inp = json.dumps(b.get("input", {}), indent=2, ensure_ascii=False)
                parts.append(f"**Tool call:** `{b.get('name','')}`\n\n```json\n{inp}\n```")
            elif t == "tool_result":
                err = " (error)" if b.get("is_error") else ""
                parts.append(f"**Tool result{err}:**\n\n```\n{b.get('content','')}\n```")
            elif t == "image":
                parts.append("_[image omitted]_")
            elif t == "summary":
                parts.append(f"_Summary: {b.get('text','')}_")
            else:
                parts.append(f"```json\n{json.dumps(b, ensure_ascii=False)}\n```")
        return "\n\n".join(p for p in parts if p)


class JsonFormatter(Formatter):
    ext = "json"

    def render(self, m, name):
        return json.dumps(m.to_dict(), indent=2, ensure_ascii=False) + "\n"


class HtmlFormatter(Formatter):
    ext = "html"

    def render(self, m, name):
        import html
        body = [f"<h1>Session: {html.escape(name)}</h1>", "<dl>"]
        for k, v in [
            ("Agent", m.agent),
            ("Session", m.session_id or "unknown"),
            ("CWD", m.cwd or "unknown"),
            ("Started", m.started_at or "unknown"),
            ("Last activity", m.last_at or "unknown"),
            ("Exported", m.exported_at),
        ]:
            body.append(
                f"<dt>{html.escape(k)}</dt><dd><code>{html.escape(str(v))}</code></dd>"
            )
        body.append("</dl>")
        if m.telemetry:
            t = m.telemetry
            body.append("<h2>Telemetry</h2><ul>")
            body.append(f"<li>Estimated input tokens: {t['est_tokens_in']:,}</li>")
            body.append(f"<li>Estimated output tokens: {t['est_tokens_out']:,}</li>")
            body.append(f"<li>Tool calls: {t['tool_calls']}</li>")
            body.append(f"<li>Estimated cost: ${t['est_cost_usd']:.4f} USD</li>")
            body.append("</ul>")
        for turn in m.turns:
            role = turn.get("role", "user")
            body.append(f"<section><h2>{html.escape(role.title())}</h2>")
            for b in turn.get("blocks", []):
                t = b.get("type")
                if t == "text":
                    body.append(
                        "<p>"
                        + html.escape(b.get("text", "")).replace("\n", "<br/>")
                        + "</p>"
                    )
                elif t == "thinking":
                    body.append(
                        "<details><summary>thinking</summary><pre>"
                        + html.escape(b.get("text", ""))
                        + "</pre></details>"
                    )
                elif t == "tool_use":
                    body.append(
                        f"<h4>Tool call: <code>{html.escape(b.get('name',''))}</code></h4>"
                    )
                    body.append(
                        "<pre>"
                        + html.escape(json.dumps(b.get("input", {}), indent=2))
                        + "</pre>"
                    )
                elif t == "tool_result":
                    err = " (error)" if b.get("is_error") else ""
                    body.append(f"<h4>Tool result{err}</h4>")
                    body.append("<pre>" + html.escape(str(b.get("content", ""))) + "</pre>")
                elif t == "image":
                    body.append("<p><em>[image omitted]</em></p>")
            body.append("</section>")
        return (
            "<!doctype html><html><head><meta charset='utf-8'>"
            f"<title>Session: {html.escape(name)}</title>"
            "<style>body{font-family:sans-serif;max-width:900px;margin:2em auto;"
            "padding:0 1em;line-height:1.5}"
            "pre{background:#f4f4f4;padding:.6em;overflow-x:auto;border-radius:4px}"
            "section{border-top:1px solid #ddd;padding-top:.6em;margin-top:1em}"
            "code{background:#f4f4f4;padding:.1em .3em;border-radius:3px}"
            "</style></head><body>"
            + "\n".join(body)
            + "</body></html>\n"
        )


FORMATTERS = {
    "md": MarkdownFormatter,
    "json": JsonFormatter,
    "html": HtmlFormatter,
}


# ---------------------------------------------------------------------------
# Helpers + main
# ---------------------------------------------------------------------------

def slugify(name):
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")
    return s or "session"


def main():
    ap = argparse.ArgumentParser(description="Generic agent session exporter")
    ap.add_argument("name", nargs="?", default="", help="session name (slugified)")
    ap.add_argument("--agent", choices=list(ADAPTERS.keys()), default=None,
                    help="agent adapter (default: auto)")
    ap.add_argument("--source", default=None,
                    help="path to source transcript (for jsonl/json adapters)")
    ap.add_argument("--cwd", default=None,
                    help="override CWD for claude-code discovery")
    ap.add_argument("--format", choices=list(FORMATTERS.keys()), default="md",
                    help="output format (default: md)")
    ap.add_argument("--out", default=None,
                    help="output directory (overrides AGENT_SESSION_OUT)")
    ap.add_argument("--redact", action="store_true",
                    help="apply PII redaction")
    ap.add_argument("--telemetry", action="store_true",
                    help="include token/cost estimates")
    ap.add_argument("--also-json", action="store_true",
                    help="also emit normalized JSON memento alongside formatted artifact")
    args = ap.parse_args()

    adapter = ADAPTERS[args.agent]() if args.agent else auto_detect_adapter(args)

    src = adapter.discover(args)
    if src is None:
        print(
            f"ERROR: no transcript discovered for adapter '{adapter.name}'",
            file=sys.stderr,
        )
        return 2

    memento = adapter.parse(src)

    if args.redact:
        redact_memento(memento)
    if args.telemetry:
        memento.telemetry = estimate_telemetry(memento)

    out_dir = pathlib.Path(args.out) if args.out else DEFAULT_OUT
    out_dir.mkdir(parents=True, exist_ok=True)

    default_name = pathlib.Path(memento.cwd or os.getcwd()).name or "session"
    name = slugify(args.name.strip() or default_name)
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    short_uuid = uuid.uuid4().hex[:8]
    stem = f"{name}-{timestamp}-{short_uuid}"

    fmt = FORMATTERS[args.format]()
    out_path = out_dir / f"{stem}.{fmt.ext}"
    out_path.write_text(fmt.render(memento, name), encoding="utf-8")
    print(str(out_path))

    if args.also_json and args.format != "json":
        json_path = out_dir / f"{stem}.json"
        json_path.write_text(JsonFormatter().render(memento, name), encoding="utf-8")
        print(str(json_path))

    return 0


if __name__ == "__main__":
    sys.exit(main())
