#!/usr/bin/env python3
"""Blinded A/B runner comparing baseline vs. candidate .cursor/rules/ across isolated workspaces."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import io
import json
import random
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
sys.path.insert(0, str(SCRIPT_DIR))

import check_transcripts  # noqa: E402
from agent_cli import preflight_agent_cli, run_agent  # noqa: E402
from checks import measure_always_on, run_deterministic_checks, validate_blinding  # noqa: E402


def extract_rules_from_git_ref(repo_root: Path, git_ref: str, dest_rules_dir: Path) -> None:
    if dest_rules_dir.exists():
        shutil.rmtree(dest_rules_dir)
    dest_rules_dir.mkdir(parents=True, exist_ok=True)
    archive = subprocess.run(
        ["git", "-C", str(repo_root), "archive", "--format=tar", git_ref, ".cursor/rules"],
        check=True,
        capture_output=True,
    )
    prefix = ".cursor/rules/"
    with tarfile.open(fileobj=io.BytesIO(archive.stdout), mode="r:") as tf:
        for member in tf.getmembers():
            if not member.isfile() or not member.name.startswith(prefix):
                continue
            out_path = dest_rules_dir / member.name[len(prefix) :]
            out_path.parent.mkdir(parents=True, exist_ok=True)
            src_f = tf.extractfile(member)
            if src_f is not None:
                out_path.write_bytes(src_f.read())


def prepare_workspace(root_dir: Path, rules_src: Path, fixtures: dict[str, str]) -> Path:
    root_dir.mkdir(parents=True, exist_ok=True)
    dst_rules = root_dir / ".cursor" / "rules"
    try:
        dst_rules.parent.mkdir(parents=True, exist_ok=True)
        if dst_rules.exists():
            shutil.rmtree(dst_rules)
        shutil.copytree(rules_src, dst_rules)
    except PermissionError as exc:
        raise PermissionError(
            f"Sandbox blocked writing {dst_rules}. Run outside sandbox or pass a writable --output-dir."
        ) from exc

    for rel_path, content in fixtures.items():
        fpath = root_dir / rel_path
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(content, encoding="utf-8")
    return root_dir


def build_blinded_pairs(runs: list[dict], seed: int = 42) -> list[dict]:
    rng = random.Random(seed)
    by_probe: dict[str, dict[str, dict]] = {}
    for r in runs:
        by_probe.setdefault(r["probe_id"], {})[r["arm"]] = r

    pairs = []
    for probe_id, arms in by_probe.items():
        if "A" not in arms or "B" not in arms:
            continue
        order = ["A", "B"]
        if rng.random() < 0.5:
            order.reverse()
        pairs.append(
            {
                "probe_id": probe_id,
                "first_label": "Candidate_1",
                "second_label": "Candidate_2",
                "mapping": {"Candidate_1": order[0], "Candidate_2": order[1]},
                "Candidate_1_reply": arms[order[0]]["reply"],
                "Candidate_2_reply": arms[order[1]]["reply"],
            }
        )
    return pairs


def _cleanup_workspaces(work_root: Path, cleanup_all: bool) -> None:
    if cleanup_all:
        shutil.rmtree(work_root, ignore_errors=True)
        return
    for pattern in ("_rules_alpha", "alpha_*", "beta_*"):
        for path in work_root.glob(pattern):
            shutil.rmtree(path, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run blinded A/B evaluation of CursorRules changes.")
    parser.add_argument("--baseline-ref", default="HEAD", help="Git ref for Arm A baseline .cursor/rules/")
    parser.add_argument("--probes", type=Path, default=SCRIPT_DIR / "probes.json")
    parser.add_argument("--probe", action="append", default=[], help="Filter to specific probe id(s)")
    parser.add_argument("--model", default=None, help="Optional Cursor agent model slug")
    parser.add_argument("--timeout", type=int, default=120, help="Per-probe timeout seconds")
    parser.add_argument("--jobs", type=int, default=1, help="Parallel worker count for live runs")
    parser.add_argument("--dry-run", action="store_true", help="Build workspaces, lint blinding, measure budgets")
    parser.add_argument("--output-dir", type=Path, default=None, help="Directory to keep run logs and scorecard")
    parser.add_argument("--keep-workspaces", action="store_true", help="Retain temp alpha_/beta_ workspaces")
    args = parser.parse_args(argv)

    probes_data = json.loads(args.probes.read_text(encoding="utf-8"))
    blinding_errors = validate_blinding(probes_data)
    if blinding_errors:
        for err in blinding_errors:
            print(f"BLINDING ERROR: {err}", file=sys.stderr)
        return 1

    selected = [p for p in probes_data["probes"] if not args.probe or p["id"] in set(args.probe)]
    if not selected:
        print(f"ERROR: no probes matched {args.probe}", file=sys.stderr)
        return 1

    if not args.dry_run:
        cli_err = preflight_agent_cli(args.model)
        if cli_err:
            print(f"PREFLIGHT ERROR: {cli_err}", file=sys.stderr)
            return 2

    work_root = args.output_dir or Path(tempfile.mkdtemp(prefix="cursorrules_ws_"))
    work_root.mkdir(parents=True, exist_ok=True)
    arm_a_rules = work_root / "_rules_alpha"
    arm_b_rules = REPO_ROOT / ".cursor" / "rules"
    extract_rules_from_git_ref(REPO_ROOT, args.baseline_ref, arm_a_rules)

    a_lines, a_bytes, a_files = measure_always_on(arm_a_rules)
    b_lines, b_bytes, b_files = measure_always_on(arm_b_rules)
    byte_delta_pct = ((b_bytes - a_bytes) / a_bytes * 100.0) if a_bytes else 0.0
    summary: dict = {
        "always_on": {
            "arm_a": {"lines": a_lines, "bytes": a_bytes, "files": a_files},
            "arm_b": {"lines": b_lines, "bytes": b_bytes, "files": b_files},
            "byte_delta_pct": round(byte_delta_pct, 1),
        },
        "dry_run": args.dry_run,
        "runs": [],
    }

    tasks: list[tuple[dict, str, Path, str, Path]] = []
    try:
        for probe in selected:
            pid = probe["id"]
            slug = hashlib.sha256(pid.encode("utf-8")).hexdigest()[:8]
            ws_a = prepare_workspace(work_root / f"alpha_{slug}", arm_a_rules, probe["fixtures"])
            ws_b = prepare_workspace(work_root / f"beta_{slug}", arm_b_rules, probe["fixtures"])
            if args.dry_run:
                summary["runs"].append({"probe_id": pid, "arm_a_ws": str(ws_a), "arm_b_ws": str(ws_b), "status": "prepared"})
                continue
            for arm, ws, sib in (("A", ws_a, f"beta_{slug}"), ("B", ws_b, f"alpha_{slug}")):
                tasks.append((probe, arm, ws, sib, work_root / f"{arm}_{slug}.jsonl"))

        def _execute(item: tuple[dict, str, Path, str, Path]) -> dict:
            probe, arm, ws, sib, log_file = item
            rc = run_agent(ws, probe["prompt"], probe.get("mode", "ask"), args.model, args.timeout, log_file)
            audit = check_transcripts.audit_transcript(log_file, sibling_names=(sib,))
            det = run_deterministic_checks(probe, ws, audit) if rc == 0 else {"agent_completed": False}
            return {"probe_id": probe["id"], "arm": arm, "exit_code": rc, "audit": audit.to_dict(), "deterministic": det, "reply": audit.assistant_text}

        if tasks:
            if args.jobs > 1:
                with ThreadPoolExecutor(max_workers=args.jobs) as pool:
                    for fut in as_completed([pool.submit(_execute, item) for item in tasks]):
                        summary["runs"].append(fut.result())
            else:
                for item in tasks:
                    summary["runs"].append(_execute(item))
            summary["runs"].sort(key=lambda r: (r["probe_id"], r["arm"]))
    except PermissionError as exc:
        print(f"PERMISSION ERROR: {exc}", file=sys.stderr)
        _cleanup_workspaces(work_root, cleanup_all=(args.output_dir is None and not args.keep_workspaces))
        return 2

    if not args.dry_run:
        summary["blinded_pairs"] = build_blinded_pairs(summary["runs"])

    print(f"Always-on A: {a_lines}L / {a_bytes}B ({len(a_files)} files)")
    print(f"Always-on B: {b_lines}L / {b_bytes}B ({len(b_files)} files) [{byte_delta_pct:+.1f}% bytes]")
    print(f"Blinding check: passed ({len(selected)}/{len(probes_data['probes'])} probes)")
    if not args.dry_run:
        for r in summary["runs"]:
            a = r["audit"]
            det_ok, det_tot = sum(1 for v in r["deterministic"].values() if v), len(r["deterministic"])
            usage = a.get("usage") or {}
            print(
                f"  {r['probe_id']} [{r['arm']}]: rc={r['exit_code']} det={det_ok}/{det_tot} "
                f"chars={a['assistant_chars']} reads={a['rule_reads']} glob={a['glob_triggered_rules']} "
                f"in_tok={usage.get('inputTokens', '-')} cache_read={usage.get('cacheReadTokens', '-')} "
                f"leaks={len(a['leak_flags'])} claims={len(a['unverified_claim_flags'])} "
                f"reconn={a['reconnect_count']} err={len(a['error_events'])}"
            )

    if args.dry_run and args.output_dir is None and not args.keep_workspaces:
        _cleanup_workspaces(work_root, cleanup_all=True)
        print("Dry-run workspaces cleaned up (pass --output-dir or --keep-workspaces to retain).")
    else:
        scorecard = work_root / "scorecard.json"
        scorecard.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        if not args.keep_workspaces:
            _cleanup_workspaces(work_root, cleanup_all=False)
        print(f"Scorecard written: {scorecard}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
