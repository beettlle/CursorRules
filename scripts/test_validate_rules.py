#!/usr/bin/env python3
"""Unit tests for scripts/validate-rules.py."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parent / "validate-rules.py"
SPEC = importlib.util.spec_from_file_location("validate_rules", MODULE_PATH)
assert SPEC and SPEC.loader
validate_rules = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validate_rules)


def _write_rule(rules_dir: Path, name: str, always: bool, desc: str, body: str) -> Path:
    path = rules_dir / name
    path.write_text(
        f"---\nalwaysApply: {'true' if always else 'false'}\ndescription: \"{desc}\"\n---\n\n{body}\n",
        encoding="utf-8",
    )
    return path


class ValidateRulesTests(unittest.TestCase):
    def test_always_on_budget_thresholds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rules_dir = root / "rules"
            rules_dir.mkdir(parents=True)

            ok_body = "\n".join(["line"] * 50)
            p1 = _write_rule(rules_dir, "a.mdc", True, "Short core rule", ok_body)
            rep_ok = validate_rules.Reporter()
            validate_rules.check_always_on_budget([p1], rep_ok)
            self.assertEqual(rep_ok.errors, [])
            self.assertEqual(rep_ok.warnings, [])

            warn_body = "\n".join(["line"] * (validate_rules.ALWAYS_ON_WARN_LINES + 5))
            p2 = _write_rule(rules_dir, "b.mdc", True, "Bigger core rule", warn_body)
            rep_warn = validate_rules.Reporter()
            validate_rules.check_always_on_budget([p2], rep_warn)
            self.assertEqual(rep_warn.errors, [])
            self.assertEqual(len(rep_warn.warnings), 1)

            err_body = "\n".join(["line"] * (validate_rules.ALWAYS_ON_MAX_LINES + 5))
            p3 = _write_rule(rules_dir, "c.mdc", True, "Oversized core rule", err_body)
            rep_err = validate_rules.Reporter()
            validate_rules.check_always_on_budget([p3], rep_err)
            self.assertEqual(len(rep_err.errors), 1)

    def test_universal_crit_reachability_catches_orphan_and_passes_hooked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rules_dir = root / "rules"
            rules_dir.mkdir(parents=True)

            _write_rule(
                rules_dir,
                "general-llm-anti-patterns.mdc",
                False,
                "Apply when optimizing loops, designing abstractions, or checking build claims",
                "### 1.1 Ghost Layer (CRIT)\n\n### 2.4 Bounded Loops (CRIT)\n",
            )
            _write_rule(
                rules_dir,
                "audit-workflow.mdc",
                False,
                "Audit workflow",
                "Read `general-llm-anti-patterns.mdc`.",
            )
            _write_rule(
                rules_dir,
                "critical-rules-quick-reference.mdc",
                True,
                "Quick reference",
                "See `general-llm-anti-patterns.mdc` section 1.1.",
            )

            rep_missing = validate_rules.Reporter()
            validate_rules.check_universal_crit_reachability(rules_dir, rep_missing)
            self.assertTrue(any("2.4" in e for e in rep_missing.errors))

            _write_rule(
                rules_dir,
                "critical-rules-quick-reference.mdc",
                True,
                "Quick reference",
                "See `general-llm-anti-patterns.mdc` section 1.1 and §2.4.",
            )
            rep_ok = validate_rules.Reporter()
            validate_rules.check_universal_crit_reachability(rules_dir, rep_ok)
            self.assertEqual(rep_ok.errors, [])

    def test_top_level_docs_check_catches_broken_anchor_and_unresolved_mdc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rules_dir = root / "rules"
            rules_dir.mkdir(parents=True)
            _write_rule(rules_dir, "valid.mdc", False, "Valid rule", "# Valid")
            (root / "CONTRIBUTING.md").write_text("# Contributing\n\n## Setup\n", encoding="utf-8")
            (root / "README.md").write_text(
                "# Readme\n\nSee [Setup](CONTRIBUTING.md#missing-anchor) and `missing-rule.mdc`.\n",
                encoding="utf-8",
            )

            rep = validate_rules.Reporter()
            validate_rules.check_top_level_docs(root, rules_dir, rep, doc_names=("README.md",))
            self.assertTrue(any("missing-anchor" in e for e in rep.errors))
            self.assertTrue(any("missing-rule.mdc" in e for e in rep.errors))


if __name__ == "__main__":
    unittest.main()
