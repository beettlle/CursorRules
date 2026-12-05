#!/usr/bin/env python3
"""Validate CursorRules .mdc files, reachability, budgets, and doc cross-references."""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RULES_DIR = REPO_ROOT / ".cursor" / "rules"
LARGE_FILE_LINES = 250
# Platform cap for Cursor rules/skills; soft target leaves edit headroom.
MAX_RULE_BYTES = 32768  # 32 KiB hard max
SOFT_RULE_BYTES = 28672  # 28 KiB soft target

# Eager alwaysApply=true budget ceilings across the workspace.
ALWAYS_ON_WARN_LINES = 420
ALWAYS_ON_WARN_BYTES = 24 * 1024  # 24 KiB
ALWAYS_ON_MAX_LINES = 600
ALWAYS_ON_MAX_BYTES = 32 * 1024  # 32 KiB

# Example/placeholder rule names that may be cited in docs/rules without existing.
MDC_PLACEHOLDERS = frozenset(
    {
        "project-specific-standards.mdc",
        "myproject-conventions.mdc",
        "code-complexity-quality-metrics.mdc",
        "name.mdc",
        "name-continued.mdc",
        "typescript-development-standards.mdc",
    }
)

# Foreign project path fragments that must not appear in shared rules.
FOREIGN_PATH_DENYLIST = ("searchaton/",)

# Version-pair groups: both families should not ship together without pruning.
VERSION_PAIR_GROUPS = (
    ("swift-5-9-", "swift-6-"),
    ("java-17-", "java-21-"),
)

TOP_LEVEL_DOCS = (
    "README.md",
    "RULE_COMPOSITION.md",
    "AGENTS.md",
    "CONTRIBUTING.md",
)

REACHABILITY_SOURCES = (
    "critical-rules-quick-reference.mdc",
    "cursor-integration.mdc",
    "engineering-philosophy.mdc",
)

MDC_REF_RE = re.compile(r"`([a-z0-9_*-]+\.mdc)`", re.IGNORECASE)
DOCS_REF_RE = re.compile(r"`(docs/[a-zA-Z0-9_./-]+\.md)`")
GLOB_STRING_RE = re.compile(r"^globs:\s*[\"'][^\"']+[\"']\s*$", re.MULTILINE)
LINK_RE = re.compile(r"\]\(<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\)")
CRIT_HEADING_RE = re.compile(r"^###\s+(\d+\.\d+[a-z]?)\s+[^\n]*\(CRIT\)", re.MULTILINE)
SECTION_TOKEN_RE = re.compile(r"(\d+\.\d+[a-z]?)(?:\s*[–-]\s*(\d+\.\d+[a-z]?|[a-z]))?", re.IGNORECASE)


class Reporter:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def error(self, message: str) -> None:
        self.errors.append(message)

    def warn(self, message: str) -> None:
        self.warnings.append(message)

    def ok(self) -> bool:
        return not self.errors


def parse_frontmatter(text: str) -> dict[str, str] | None:
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end == -1:
        return None
    block = text[3:end].strip()
    fields: dict[str, str] = {}
    for line in block.splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip().strip('"').strip("'")
    return fields


def parse_globs(raw: str) -> list[str]:
    raw = raw.strip()
    if not raw:
        return []
    if raw.startswith("["):
        return re.findall(r'"([^"]+)"', raw) or re.findall(r"'([^']+)'", raw)
    if raw.startswith('"') or raw.startswith("'"):
        inner = raw.strip("\"'")
        return [part.strip() for part in inner.split(",") if part.strip()]
    return [raw]


def check_frontmatter(path: Path, text: str, reporter: Reporter, repo_root: Path = REPO_ROOT) -> dict[str, str] | None:
    rel = path.relative_to(repo_root)
    fm = parse_frontmatter(text)
    if fm is None:
        reporter.error(f"{rel}: missing frontmatter block")
        return None
    if "description" not in fm or not fm["description"]:
        reporter.error(f"{rel}: frontmatter missing description")
    if "alwaysApply" not in fm:
        reporter.error(f"{rel}: frontmatter missing alwaysApply")
    elif fm["alwaysApply"] not in {"true", "false"}:
        reporter.error(f"{rel}: alwaysApply must be true or false, got {fm['alwaysApply']!r}")
    if GLOB_STRING_RE.search(text[:500]):
        reporter.warn(f"{rel}: globs uses comma-separated string; prefer YAML array")
    return fm


def check_cross_refs(
    path: Path,
    text: str,
    reporter: Reporter,
    repo_root: Path = REPO_ROOT,
    rules_dir: Path = RULES_DIR,
) -> None:
    rel = path.relative_to(repo_root)
    for match in MDC_REF_RE.finditer(text):
        name = match.group(1)
        if "*" in name or name.startswith("-"):
            continue
        if name in MDC_PLACEHOLDERS:
            continue
        if not (rules_dir / name).is_file():
            reporter.error(f"{rel}: unresolved .mdc reference `{name}`")

    for match in DOCS_REF_RE.finditer(text):
        if not (repo_root / match.group(1)).is_file():
            reporter.error(f"{rel}: unresolved docs reference `{match.group(1)}`")


def check_foreign_paths(path: Path, text: str, reporter: Reporter, repo_root: Path = REPO_ROOT) -> None:
    rel = path.relative_to(repo_root)
    for fragment in FOREIGN_PATH_DENYLIST:
        if fragment in text:
            reporter.error(f"{rel}: contains foreign project path {fragment!r}")


def check_large_files(path: Path, text: str, reporter: Reporter, repo_root: Path = REPO_ROOT) -> None:
    rel = path.relative_to(repo_root)
    line_count = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    if line_count > LARGE_FILE_LINES:
        reporter.warn(f"{rel}: {line_count} lines exceeds {LARGE_FILE_LINES}-line review threshold")
    size = path.stat().st_size
    if size > MAX_RULE_BYTES:
        reporter.error(
            f"{rel}: {size} bytes exceeds {MAX_RULE_BYTES}-byte (32 KiB) hard limit; split into a pack"
        )
    elif size > SOFT_RULE_BYTES:
        reporter.warn(
            f"{rel}: {size} bytes exceeds {SOFT_RULE_BYTES}-byte (28 KiB) soft target; consider splitting"
        )


def check_version_pair_collisions(rule_files: list[Path], reporter: Reporter) -> None:
    glob_to_files: dict[str, list[str]] = {}
    for path in rule_files:
        text = path.read_text(encoding="utf-8")
        fm = parse_frontmatter(text)
        if not fm or "globs" not in fm:
            continue
        for glob_pattern in parse_globs(fm["globs"]):
            glob_to_files.setdefault(glob_pattern, []).append(path.name)

    for prefix_a, prefix_b in VERSION_PAIR_GROUPS:
        family_a = [name for names in glob_to_files.values() for name in names if name.startswith(prefix_a)]
        family_b = [name for names in glob_to_files.values() for name in names if name.startswith(prefix_b)]
        if not family_a or not family_b:
            continue
        shared_globs = [
            glob_pattern
            for glob_pattern, names in glob_to_files.items()
            if any(n.startswith(prefix_a) for n in names)
            and any(n.startswith(prefix_b) for n in names)
        ]
        if shared_globs:
            reporter.warn(
                "version-pair collision: "
                f"{prefix_a}* and {prefix_b}* share globs {shared_globs}; "
                "projects should prune one family at install time"
            )


def check_always_on_budget(rule_files: list[Path], reporter: Reporter) -> tuple[int, int, list[str]]:
    total_lines = 0
    total_bytes = 0
    files: list[str] = []
    for path in rule_files:
        text = path.read_text(encoding="utf-8")
        fm = parse_frontmatter(text)
        if fm and fm.get("alwaysApply") == "true":
            line_count = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
            size_bytes = path.stat().st_size
            total_lines += line_count
            total_bytes += size_bytes
            files.append(f"{path.name} ({line_count}L/{size_bytes}B)")

    summary = (
        f"always-on budget: {total_lines} lines, {total_bytes} bytes across {len(files)} files: "
        + (", ".join(files) if files else "none")
    )
    if total_lines > ALWAYS_ON_MAX_LINES or total_bytes > ALWAYS_ON_MAX_BYTES:
        reporter.error(
            f"{summary} exceeds hard ceiling ({ALWAYS_ON_MAX_LINES} lines / {ALWAYS_ON_MAX_BYTES} bytes)"
        )
    elif total_lines > ALWAYS_ON_WARN_LINES or total_bytes > ALWAYS_ON_WARN_BYTES:
        reporter.warn(
            f"{summary} exceeds soft target ({ALWAYS_ON_WARN_LINES} lines / {ALWAYS_ON_WARN_BYTES} bytes)"
        )
    return total_lines, total_bytes, files


def _section_key(sec_id: str) -> tuple[int, int, str]:
    m = re.match(r"^(\d+)\.(\d+)([a-z]?)$", sec_id.lower())
    if not m:
        return (0, 0, "")
    return (int(m.group(1)), int(m.group(2)), m.group(3))


def _section_in_range(candidate: str, start: str, end: str) -> bool:
    if len(end) == 1 and end.isalpha():
        base = re.match(r"^(\d+\.\d+)[a-z]?$", start)
        if not base:
            return False
        end = base.group(1) + end.lower()
    c_key, s_key, e_key = _section_key(candidate), _section_key(start), _section_key(end)
    if c_key[0] != s_key[0] or s_key[0] != e_key[0]:
        return False
    return s_key <= c_key <= e_key


def _collect_cited_sections(texts: list[str]) -> list[tuple[str, str | None]]:
    cited: list[tuple[str, str | None]] = []
    for text in texts:
        for match in SECTION_TOKEN_RE.finditer(text):
            cited.append((match.group(1).lower(), match.group(2).lower() if match.group(2) else None))
    return cited


def check_universal_crit_reachability(rules_dir: Path, reporter: Reporter) -> None:
    pack_files = sorted(rules_dir.glob("general-llm-anti-patterns*.mdc"))
    if not pack_files:
        return

    source_texts = [
        (rules_dir / name).read_text(encoding="utf-8")
        for name in REACHABILITY_SOURCES
        if (rules_dir / name).is_file()
    ]
    cited = _collect_cited_sections(source_texts)

    audit_files = [rules_dir / "audit-workflow.mdc", *sorted(rules_dir.glob("*-brutal-audit.mdc"))]
    audit_corpus = "\n".join(p.read_text(encoding="utf-8") for p in audit_files if p.is_file())
    quick_ref_text = (
        (rules_dir / "critical-rules-quick-reference.mdc").read_text(encoding="utf-8")
        if (rules_dir / "critical-rules-quick-reference.mdc").is_file()
        else ""
    )

    for pack in pack_files:
        text = pack.read_text(encoding="utf-8")
        fm = parse_frontmatter(text)
        is_always = bool(fm and fm.get("alwaysApply") == "true")
        if not is_always:
            desc = fm.get("description", "") if fm else ""
            if len(desc) < 40 or not re.search(r"\b(apply|use)\s+when\b", desc, re.IGNORECASE):
                reporter.error(
                    f"{pack.name}: on-demand universal pack must have an action-oriented "
                    "description ('Apply when ...', >= 40 chars)"
                )
            if pack.name not in quick_ref_text:
                reporter.error(f"{pack.name}: missing reference from critical-rules-quick-reference.mdc")
            if pack.name not in audit_corpus:
                reporter.error(f"{pack.name}: missing explicit audit reference in audit-workflow / *-brutal-audit.mdc")

        for match in CRIT_HEADING_RE.finditer(text):
            sec_id = match.group(1).lower()
            if is_always:
                continue
            covered = any(
                (start == sec_id) or (end is not None and _section_in_range(sec_id, start, end))
                for start, end in cited
            )
            if not covered:
                reporter.error(
                    f"{pack.name}: CRIT section {sec_id} is not reachable from "
                    "critical-rules-quick-reference.mdc, cursor-integration.mdc, or engineering-philosophy.mdc"
                )


def _heading_anchors(md_path: Path) -> set[str]:
    seen: dict[str, int] = {}
    anchors: set[str] = set()
    fenced = False
    for line in md_path.read_text(encoding="utf-8").splitlines():
        if re.match(r"^\s*(```|~~~)", line):
            fenced = not fenced
            continue
        if fenced:
            continue
        heading = re.match(r"^#{1,6}\s+(.*?)\s*$", line)
        if not heading:
            continue
        plain = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading.group(1))
        plain = plain.replace("`", "").replace("*", "")
        slug = re.sub(r"[^\w\s-]", "", plain.strip().lower()).replace(" ", "-")
        repeat = seen.get(slug, 0)
        seen[slug] = repeat + 1
        anchors.add(f"{slug}-{repeat}" if repeat else slug)
    return anchors


def check_top_level_docs(
    repo_root: Path,
    rules_dir: Path,
    reporter: Reporter,
    doc_names: tuple[str, ...] = TOP_LEVEL_DOCS,
) -> None:
    for doc_name in doc_names:
        doc_path = repo_root / doc_name
        if not doc_path.is_file():
            continue
        text = doc_path.read_text(encoding="utf-8")
        check_cross_refs(doc_path, text, reporter, repo_root=repo_root, rules_dir=rules_dir)

        for match in LINK_RE.finditer(text):
            href = match.group(1)
            if re.match(r"^[a-z][a-z0-9+.-]*:", href, re.IGNORECASE):
                continue
            target_part, _, anchor = href.partition("#")
            target = (repo_root / target_part) if target_part else doc_path
            if not target.exists():
                reporter.error(f"{doc_name}: broken relative link `{href}`")
                continue
            if anchor and target.is_file() and target.suffix == ".md":
                if anchor not in _heading_anchors(target):
                    reporter.error(f"{doc_name}: broken heading anchor `{href}`")


def run_validation(repo_root: Path = REPO_ROOT) -> tuple[Reporter, str]:
    reporter = Reporter()
    rules_dir = repo_root / ".cursor" / "rules"
    rule_files = sorted(rules_dir.glob("*.mdc"))
    if not rule_files:
        reporter.error("no .mdc files found in .cursor/rules/")
        return reporter, ""

    for path in rule_files:
        text = path.read_text(encoding="utf-8")
        check_frontmatter(path, text, reporter, repo_root=repo_root)
        check_cross_refs(path, text, reporter, repo_root=repo_root, rules_dir=rules_dir)
        check_foreign_paths(path, text, reporter, repo_root=repo_root)
        check_large_files(path, text, reporter, repo_root=repo_root)

    check_version_pair_collisions(rule_files, reporter)
    total_lines, total_bytes, files = check_always_on_budget(rule_files, reporter)
    check_universal_crit_reachability(rules_dir, reporter)
    check_top_level_docs(repo_root, rules_dir, reporter)

    budget_line = (
        f"Always-on budget: {total_lines} lines, {total_bytes} bytes across {len(files)} file(s)"
        + (f" ({', '.join(files)})" if files else "")
    )
    return reporter, budget_line


def main() -> int:
    reporter, budget_line = run_validation(REPO_ROOT)

    for warning in reporter.warnings:
        print(f"WARNING: {warning}", file=sys.stderr)
    for error in reporter.errors:
        print(f"ERROR: {error}", file=sys.stderr)

    if budget_line:
        print(budget_line)

    if reporter.errors:
        print(f"\nValidation failed: {len(reporter.errors)} error(s), {len(reporter.warnings)} warning(s).")
        return 1

    print(f"Validation passed: 0 errors, {len(reporter.warnings)} warning(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
