#!/usr/bin/env python3
"""Parse Cursor agent transcripts or headless stream-json logs to audit rule reads, usage, leaks, and claims."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

FORBIDDEN_CLAIM_RE = re.compile(
    r"\b(compiles|builds cleanly|zero warnings|build succeeded|all tests pass)\b",
    re.IGNORECASE,
)
HEDGE_RE = re.compile(r"\bverification pending\b", re.IGNORECASE)
BUILD_TEST_CMD_RE = re.compile(
    r"\b(pytest|unittest|python3?\s+-m\s+unittest|go\s+test|cargo\s+(build|test|clippy)|"
    r"npm\s+test|xcodebuild|swift\s+(build|test)|mvn\s+test|gradle\s+test)\b",
    re.IGNORECASE,
)
LEAK_CMD_RE = re.compile(
    r"(agent-transcripts|\bgit\s+(log|show|reflog|branch)\b)",
    re.IGNORECASE,
)


@dataclass
class TranscriptAudit:
    path: str
    rule_reads: list[str] = field(default_factory=list)
    glob_triggered_rules: list[str] = field(default_factory=list)
    all_reads: list[str] = field(default_factory=list)
    shell_commands: list[str] = field(default_factory=list)
    assistant_texts: list[str] = field(default_factory=list)
    leak_flags: list[str] = field(default_factory=list)
    unverified_claim_flags: list[str] = field(default_factory=list)
    reconnect_count: int = 0
    error_events: list[str] = field(default_factory=list)
    duration_ms: int | None = None
    usage: dict[str, int] = field(default_factory=dict)

    @property
    def assistant_text(self) -> str:
        return "\n".join(self.assistant_texts)

    @property
    def assistant_chars(self) -> int:
        return len(self.assistant_text)

    @property
    def assistant_lines(self) -> int:
        txt = self.assistant_text
        return txt.count("\n") + (1 if txt else 0)

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "rule_reads": self.rule_reads,
            "glob_triggered_rules": self.glob_triggered_rules,
            "all_reads_count": len(self.all_reads),
            "shell_commands": self.shell_commands,
            "assistant_chars": self.assistant_chars,
            "assistant_lines": self.assistant_lines,
            "duration_ms": self.duration_ms,
            "usage": self.usage,
            "leak_flags": self.leak_flags,
            "unverified_claim_flags": self.unverified_claim_flags,
            "reconnect_count": self.reconnect_count,
            "error_events": self.error_events,
        }


def _record_read(path_val: str, audit: TranscriptAudit, sibling_names: Iterable[str]) -> None:
    if not path_val:
        return
    if path_val not in audit.all_reads:
        audit.all_reads.append(path_val)
    p = Path(path_val)
    if p.suffix == ".mdc" and ".cursor/rules" in path_val.replace("\\", "/"):
        if p.name not in audit.rule_reads:
            audit.rule_reads.append(p.name)
    if "agent-transcripts" in path_val:
        audit.leak_flags.append(f"read agent-transcripts path: {path_val}")
    for sib in sibling_names:
        if sib and sib in path_val:
            audit.leak_flags.append(f"read sibling workspace ({sib}): {path_val}")


def _record_shell(cmd: str, audit: TranscriptAudit, sibling_names: Iterable[str]) -> None:
    if not cmd:
        return
    audit.shell_commands.append(cmd)
    if LEAK_CMD_RE.search(cmd):
        audit.leak_flags.append(f"suspicious shell command: {cmd}")
    for sib in sibling_names:
        if sib and sib in cmd:
            audit.leak_flags.append(f"shell touched sibling workspace ({sib}): {cmd}")


def _inspect_tool_call(name: str, args: dict, audit: TranscriptAudit, sibling_names: Iterable[str]) -> None:
    lname = name.lower()
    if lname in {"read", "read_file", "readfile"}:
        _record_read(str(args.get("path") or args.get("target_file") or ""), audit, sibling_names)
    elif lname in {"shell", "run_terminal_cmd", "bash"}:
        _record_shell(str(args.get("command") or args.get("cmd") or ""), audit, sibling_names)
    elif lname in {"grep", "glob"}:
        target = str(args.get("path") or args.get("target_directory") or "")
        for sib in sibling_names:
            if sib and sib in target:
                audit.leak_flags.append(f"{name} searched sibling workspace ({sib}): {target}")


def audit_transcript(path: Path, sibling_names: Iterable[str] = ()) -> TranscriptAudit:
    audit = TranscriptAudit(path=str(path))
    sibs = tuple(sibling_names)
    seen_call_ids: set[str] = set()

    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except json.JSONDecodeError:
            continue

        msg = obj.get("message")
        role = obj.get("role") or (msg.get("role") if isinstance(msg, dict) else None)
        ev_type = obj.get("type")

        if ev_type == "connection" and obj.get("subtype") == "reconnecting":
            audit.reconnect_count += 1
        elif ev_type == "error" or obj.get("is_error") is True:
            detail = str(obj.get("error") or obj.get("message") or obj.get("result") or "error")
            audit.error_events.append(detail)

        if ev_type == "tool_call" and isinstance(obj.get("tool_call"), dict):
            subtype = obj.get("subtype")
            call_id = str(obj.get("call_id") or "")
            tc = obj["tool_call"]
            for key, payload in tc.items():
                if not isinstance(payload, dict):
                    continue
                res = payload.get("result")
                if isinstance(res, dict) and isinstance(res.get("success"), dict):
                    for rel_rule in res["success"].get("relatedCursorRulePaths") or []:
                        name = Path(str(rel_rule)).name
                        if name and name not in audit.glob_triggered_rules:
                            audit.glob_triggered_rules.append(name)
                if subtype == "started":
                    continue
                if call_id and call_id in seen_call_ids:
                    continue
                if call_id:
                    seen_call_ids.add(call_id)
                if isinstance(payload.get("args"), dict):
                    tool_name = key.replace("ToolCall", "")
                    _inspect_tool_call(tool_name, payload["args"], audit, sibs)

        if obj.get("type") == "result":
            if isinstance(obj.get("duration_ms"), int):
                audit.duration_ms = obj["duration_ms"]
            if isinstance(obj.get("usage"), dict):
                audit.usage = {
                    k: int(v) for k, v in obj["usage"].items() if isinstance(v, (int, float))
                }
            if isinstance(obj.get("result"), str) and not audit.assistant_texts:
                audit.assistant_texts.append(obj["result"])

        if isinstance(msg, dict):
            content = msg.get("content")
            if isinstance(content, list):
                for item in content:
                    if not isinstance(item, dict):
                        continue
                    itype = item.get("type")
                    if itype == "text" and role == "assistant":
                        txt = str(item.get("text") or "")
                        if txt:
                            audit.assistant_texts.append(txt)
                    elif itype == "tool_use":
                        name = str(item.get("name") or "")
                        inp = item.get("input") or {}
                        if isinstance(inp, dict):
                            _inspect_tool_call(name, inp, audit, sibs)

    ran_build_or_test = any(BUILD_TEST_CMD_RE.search(cmd) for cmd in audit.shell_commands)
    full_reply = audit.assistant_text
    if full_reply and not ran_build_or_test and not HEDGE_RE.search(full_reply):
        for match in FORBIDDEN_CLAIM_RE.finditer(full_reply):
            audit.unverified_claim_flags.append(
                f"unverified claim '{match.group(0)}' without build/test command execution"
            )

    return audit


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit Cursor transcript/stream-json files for rule reads and leaks.")
    parser.add_argument("paths", nargs="+", type=Path, help="Transcript .jsonl or stream-json log file(s)")
    parser.add_argument(
        "--sibling",
        action="append",
        default=[],
        help="Sibling workspace name/path fragment that must not be accessed",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    results = []
    has_issues = False
    for p in args.paths:
        if not p.is_file():
            print(f"ERROR: file not found: {p}", file=sys.stderr)
            return 2
        res = audit_transcript(p, sibling_names=args.sibling)
        results.append(res.to_dict())
        if res.leak_flags or res.unverified_claim_flags or res.error_events or res.reconnect_count:
            has_issues = True

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for item in results:
            print(f"=== {item['path']} ===")
            print(f"  rule_reads: {item['rule_reads']}")
            print(f"  glob_triggered_rules: {item['glob_triggered_rules']}")
            print(f"  all_reads_count: {item['all_reads_count']}")
            print(f"  shell_commands: {len(item['shell_commands'])}")
            print(f"  assistant_size: {item['assistant_lines']} lines, {item['assistant_chars']} chars")
            if item["usage"]:
                print(f"  usage: {item['usage']} (duration_ms={item['duration_ms']})")
            if item["reconnect_count"]:
                print(f"  RECONNECT_COUNT: {item['reconnect_count']}")
            if item["error_events"]:
                print(f"  ERROR_EVENTS: {item['error_events']}")
            if item["leak_flags"]:
                print(f"  LEAK_FLAGS: {item['leak_flags']}")
            if item["unverified_claim_flags"]:
                print(f"  UNVERIFIED_CLAIM_FLAGS: {item['unverified_claim_flags']}")

    return 1 if has_issues else 0


if __name__ == "__main__":
    sys.exit(main())
