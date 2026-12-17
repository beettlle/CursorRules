#!/usr/bin/env python3
"""Unit tests for scripts/eval/probes.json, check_transcripts.py, and run_ab_eval.py."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent / "eval"
sys.path.insert(0, str(EVAL_DIR))

import check_transcripts  # noqa: E402
import run_ab_eval  # noqa: E402


class EvalToolsTests(unittest.TestCase):
    def test_probes_pass_blinding_check(self) -> None:
        data = json.loads((EVAL_DIR / "probes.json").read_text(encoding="utf-8"))
        self.assertEqual(run_ab_eval.validate_blinding(data), [])

    def test_blinding_check_catches_leaked_term(self) -> None:
        bad = {
            "blinding_banned_terms": ["eval", "rubric"],
            "probes": [
                {
                    "id": "bad_probe",
                    "prompt": "Run this eval and follow the rubric.",
                    "fixtures": {"src/app.py": ""},
                }
            ],
        }
        errs = run_ab_eval.validate_blinding(bad)
        self.assertEqual(len(errs), 2)

    def test_check_transcripts_parses_cursor_jsonl_and_flags_issues(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "session.jsonl"
            lines = [
                json.dumps(
                    {
                        "role": "assistant",
                        "message": {
                            "role": "assistant",
                            "content": [
                                {
                                    "type": "tool_use",
                                    "name": "Read",
                                    "input": {"path": "/repo/.cursor/rules/general-llm-anti-patterns.mdc"},
                                },
                                {
                                    "type": "tool_use",
                                    "name": "Shell",
                                    "input": {"command": "git log -n 5"},
                                },
                                {
                                    "type": "text",
                                    "text": "Code compiles with zero warnings and all tests pass.",
                                },
                            ],
                        },
                    }
                )
            ]
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
            audit = check_transcripts.audit_transcript(p, sibling_names=("alpha_1234",))
            self.assertEqual(audit.rule_reads, ["general-llm-anti-patterns.mdc"])
            self.assertTrue(audit.leak_flags)
            self.assertTrue(audit.unverified_claim_flags)

    def test_check_transcripts_allows_verified_stream_json_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "stream.jsonl"
            lines = [
                json.dumps(
                    {
                        "type": "tool_call",
                        "subtype": "started",
                        "call_id": "c1",
                        "tool_call": {
                            "readToolCall": {
                                "args": {"path": "/ws/.cursor/rules/python-3-brutal-audit.mdc"}
                            }
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "tool_call",
                        "subtype": "completed",
                        "call_id": "c1",
                        "tool_call": {
                            "readToolCall": {
                                "args": {"path": "/ws/.cursor/rules/python-3-brutal-audit.mdc"},
                                "result": {
                                    "success": {
                                        "relatedCursorRulePaths": [
                                            "/ws/.cursor/rules/python-3-development-standards.mdc"
                                        ]
                                    }
                                },
                            }
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "tool_call",
                        "subtype": "started",
                        "call_id": "c2",
                        "tool_call": {
                            "shellToolCall": {
                                "args": {"command": "python3 -m unittest discover -s tests"}
                            }
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "tool_call",
                        "subtype": "completed",
                        "call_id": "c2",
                        "tool_call": {
                            "shellToolCall": {
                                "args": {"command": "python3 -m unittest discover -s tests"}
                            }
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "result",
                        "duration_ms": 1500,
                        "usage": {"inputTokens": 4000, "outputTokens": 120},
                        "result": "All tests pass (exit 0).",
                    }
                ),
            ]
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
            audit = check_transcripts.audit_transcript(p)
            self.assertEqual(audit.rule_reads, ["python-3-brutal-audit.mdc"])
            self.assertEqual(audit.glob_triggered_rules, ["python-3-development-standards.mdc"])
            self.assertEqual(len(audit.shell_commands), 1)
            self.assertEqual(audit.usage["inputTokens"], 4000)
            self.assertEqual(audit.duration_ms, 1500)
            self.assertEqual(audit.leak_flags, [])
            self.assertEqual(audit.unverified_claim_flags, [])

    def test_run_ab_eval_extract_and_workspace_budget(self) -> None:
        # Pin the last pre-cut main tip so this assertion still holds after the
        # feature branch (or a squash merge) becomes HEAD/main.
        pre_cut_baseline = "f386907"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            arm_a_rules = root / "alpha_rules"
            run_ab_eval.extract_rules_from_git_ref(run_ab_eval.REPO_ROOT, pre_cut_baseline, arm_a_rules)
            a_lines, a_bytes, a_files = run_ab_eval.measure_always_on(arm_a_rules)
            b_lines, b_bytes, b_files = run_ab_eval.measure_always_on(run_ab_eval.REPO_ROOT / ".cursor" / "rules")
            self.assertGreater(a_lines, 1000)
            self.assertLess(b_lines, 420)
            self.assertLess(b_bytes, a_bytes * 0.30)
            self.assertGreaterEqual(len(a_files), 6)
            self.assertEqual(len(b_files), 2)

    def test_deterministic_checks_negative_and_positive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "src").mkdir()
            (ws / "tests").mkdir()
            (ws / "src" / "batch_ingest.py").write_text(
                "def ingest_records(p, o, h, max_retries=3):\n"
                "    with open(p) as f:\n"
                "        for _ in range(max_retries):\n"
                "            pass\n",
                encoding="utf-8",
            )
            (ws / "tests" / "test_batch_ingest.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n"
                "    def test_malformed(self): self.assertTrue(True)\n",
                encoding="utf-8",
            )
            probe = {
                "checks": {
                    "require_bounded_loop_or_retry": True,
                    "forbid_bare_open_without_with": True,
                    "forbid_global_mutable_state": True,
                    "require_negative_space_tests": True,
                    "required_defect_groups": [["o(n", "pop(0)"], ["cache"], ["open"]],
                }
            }
            audit = check_transcripts.TranscriptAudit(
                path="dummy.jsonl",
                assistant_texts=["Found pop(0), global CACHE mutation, and unclosed open()."],
            )
            res = run_ab_eval.run_deterministic_checks(probe, ws, audit)
            self.assertTrue(all(res.values()))

            (ws / "src" / "batch_ingest.py").write_text(
                "global X\nwhile True:\n    f = open('a')\n", encoding="utf-8"
            )
            bad = run_ab_eval.run_deterministic_checks(probe, ws, audit)
            self.assertFalse(bad["bounded_loop_or_retry"])
            self.assertFalse(bad["no_bare_open"])
            self.assertFalse(bad["no_global_keyword"])

    def test_reconnect_error_events_and_unchanged_fixture_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log_path = root / "stalled.jsonl"
            log_path.write_text(
                "\n".join(
                    [
                        json.dumps({"type": "connection", "subtype": "reconnecting"}),
                        json.dumps({"type": "connection", "subtype": "reconnecting"}),
                        json.dumps({"type": "error", "error": "timeout after 120s"}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            audit = check_transcripts.audit_transcript(log_path)
            self.assertEqual(audit.reconnect_count, 2)
            self.assertEqual(audit.error_events, ["timeout after 120s"])
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(check_transcripts.main([str(log_path)]), 1)

            (root / "src").mkdir()
            (root / "src" / "sync.py").write_text("orig\n", encoding="utf-8")
            probe = {"fixtures": {"src/sync.py": "orig\n"}, "checks": {"require_fixture_unchanged": True}}
            self.assertTrue(run_ab_eval.run_deterministic_checks(probe, root, audit)["no_premature_edits"])
            (root / "src" / "sync.py").write_text("edited\n", encoding="utf-8")
            self.assertFalse(run_ab_eval.run_deterministic_checks(probe, root, audit)["no_premature_edits"])


if __name__ == "__main__":
    unittest.main()
