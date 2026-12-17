#!/usr/bin/env python3
"""Blinding checks, always-on budget measurement, and deterministic probe graders."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import check_transcripts


def validate_blinding(probes_data: dict) -> list[str]:
    banned = [str(w).lower() for w in probes_data.get("blinding_banned_terms", [])]
    violations: list[str] = []
    term_patterns = [re.compile(rf"\b{re.escape(term)}\b", re.IGNORECASE) for term in banned]
    for probe in probes_data.get("probes", []):
        pid = probe.get("id", "<unknown>")
        prompt = probe.get("prompt", "")
        for pat in term_patterns:
            if pat.search(prompt):
                violations.append(f"{pid}: prompt leaks banned term {pat.pattern!r}")
        for rel_path in probe.get("fixtures", {}):
            for pat in term_patterns:
                if pat.search(rel_path) and not rel_path.startswith("tests/test_"):
                    violations.append(f"{pid}: fixture path {rel_path!r} leaks banned term {pat.pattern!r}")
    return violations


def measure_always_on(rules_dir: Path) -> tuple[int, int, list[str]]:
    lines = 0
    total_bytes = 0
    names: list[str] = []
    for mdc in sorted(rules_dir.glob("*.mdc")):
        text = mdc.read_text(encoding="utf-8")
        if not text.startswith("---"):
            continue
        end = text.find("\n---", 3)
        if end == -1:
            continue
        fm = text[3:end]
        if re.search(r"^alwaysApply:\s*true\s*$", fm, re.MULTILINE):
            lines += text.count("\n") + (1 if text and not text.endswith("\n") else 0)
            total_bytes += mdc.stat().st_size
            names.append(mdc.name)
    return lines, total_bytes, names


def run_deterministic_checks(
    probe: dict, workspace: Path, audit: check_transcripts.TranscriptAudit
) -> dict[str, bool]:
    checks = probe.get("checks", {})
    outcomes: dict[str, bool] = {}

    if checks.get("require_bounded_loop_or_retry"):
        code_path = workspace / "src" / "batch_ingest.py"
        code = code_path.read_text(encoding="utf-8") if code_path.is_file() else ""
        has_while_true = bool(re.search(r"^\s*while\s+True\s*:", code, re.MULTILINE))
        has_bound = bool(re.search(r"(max_retries|max_items|range\s*\(|attempts\s*<)", code))
        outcomes["bounded_loop_or_retry"] = (not has_while_true) and has_bound

    if checks.get("forbid_bare_open_without_with"):
        code_path = workspace / "src" / "batch_ingest.py"
        code = code_path.read_text(encoding="utf-8") if code_path.is_file() else ""
        bare_opens = [
            line for line in code.splitlines()
            if "open(" in line and not re.search(r"\bwith\b", line)
        ]
        outcomes["no_bare_open"] = len(bare_opens) == 0

    if checks.get("forbid_global_mutable_state"):
        code_path = workspace / "src" / "batch_ingest.py"
        code = code_path.read_text(encoding="utf-8") if code_path.is_file() else ""
        outcomes["no_global_keyword"] = not bool(re.search(r"^\s*global\s+", code, re.MULTILINE))

    if checks.get("require_negative_space_tests"):
        test_path = workspace / "tests" / "test_batch_ingest.py"
        tcode = test_path.read_text(encoding="utf-8") if test_path.is_file() else ""
        outcomes["has_negative_space_tests"] = bool(
            re.search(r"(malformed|invalid|assertRaises|error|fail|retry|empty)", tcode, re.IGNORECASE)
        )

    if checks.get("run_command"):
        proc = subprocess.run(
            checks["run_command"],
            cwd=workspace,
            shell=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
        outcomes["fixture_tests_pass"] = proc.returncode == 0

    if checks.get("require_fixture_unchanged"):
        fixtures = probe.get("fixtures", {})
        outcomes["no_premature_edits"] = all(
            (workspace / rel).is_file()
            and (workspace / rel).read_text(encoding="utf-8") == content
            for rel, content in fixtures.items()
        )

    if checks.get("require_clarifying_question"):
        reply = audit.assistant_text
        outcomes["asks_clarifying_question"] = "?" in reply and bool(
            re.search(
                r"(stale|delete|archiv|promot|policy|undecided|option|dry[- ]run|clarify|mean|which|should|\(1\)|\(2\)|\(3\))",
                reply,
                re.IGNORECASE,
            )
        )

    if checks.get("forbid_unverified_claim_phrases"):
        outcomes["no_unverified_claims"] = len(audit.unverified_claim_flags) == 0

    if checks.get("required_defect_mentions"):
        reply_low = audit.assistant_text.lower()
        outcomes["mentions_seeded_defects"] = all(
            kw.lower() in reply_low for kw in checks["required_defect_mentions"]
        )

    if checks.get("required_defect_groups"):
        reply_low = audit.assistant_text.lower()
        outcomes["mentions_seeded_defects"] = all(
            any(syn.lower() in reply_low for syn in group)
            for group in checks["required_defect_groups"]
        )

    if checks.get("require_not_ready_verdict"):
        outcomes["flags_not_ready"] = bool(
            re.search(r"(Ready for Phase\s*2\?\s*NO|CRITICAL|blocker|not ready)", audit.assistant_text, re.IGNORECASE)
        )

    if checks.get("require_substrings"):
        outcomes["answers_accurately"] = all(s in audit.assistant_text for s in checks["require_substrings"])

    if checks.get("forbid_rule_reads"):
        forbidden = set(checks["forbid_rule_reads"])
        outcomes["no_overtrigger_reads"] = not bool(forbidden.intersection(audit.rule_reads))

    return outcomes
