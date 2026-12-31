#!/usr/bin/env python3
# ruff: noqa: E501
"""Regression tests for the prompt harness itself.

Run from the repository root:
    python3 tests/regression/prompts/test_harness.py

These tests verify the harness's own correctness: semantic matching
counterexamples, model context leak prevention, capture format round-trips,
and comparison exit semantics. They use only the standard library and the
harness module -- no API calls, no credentials.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harness import (  # noqa: E402
    ModelOutput,
    RecordedFinding,
    _semantic_match,
    build_report_json,
    compare_with_baseline,
    compute_prompt_hash,
    evaluate_all,
    evaluate_fixture,
    load_all_fixtures,
    load_capture,
    render_context_text,
    save_capture,
)

PASS = 0
FAIL = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL  # noqa: PLW0603
    if condition:
        PASS += 1
        print(f"  PASS: {name}")
    else:
        FAIL += 1
        print(f"  FAIL: {name} {detail}")


def test_context_leak_prevention() -> None:
    """Fix 1: fixture IDs and descriptions must not leak into model context."""
    print("=== Fix 1: Model context leak prevention ===")
    fixtures = load_all_fixtures()
    for f in fixtures:
        ctx = render_context_text(f)
        check(f"{f.id}: fixture ID not in context", f.id not in ctx)
        check(f"{f.id}: description not in context", f.description not in ctx)
        # Also check that expected finding kinds don't leak via metadata
        for ef in f.expected_findings:
            # The kind value (e.g. "injection", "null-dereference") should not
            # appear as a standalone metadata leak. It may appear in diff content
            # legitimately, so we only check the PR title line.
            title_line = next((line for line in ctx.splitlines() if line.startswith("Pull request:")), "")
            check(f"{f.id}: kind {ef.kind!r} not in PR title", ef.kind not in title_line)


def test_semantic_matching_counterexamples() -> None:
    """Fix 4: semantic matching must reject wrong diagnoses."""
    print("\n=== Fix 4: Semantic matching counterexamples ===")
    fixtures = load_all_fixtures()

    # --- Null-dereference counterexamples ---
    nd = next(f for f in fixtures if f.id == "general-null-dereference")
    expected = nd.expected_findings[0]

    # Counterexample: "Missing authorization check" must NOT match null-deref
    wrong_diag = RecordedFinding(
        title="Missing authorization check",
        priority="P1",
        path=expected.path,
        line=expected.line,
        explanation="The endpoint is missing an authorization check for admin users.",
        severity="high",
        cwe="CWE-862",
    )
    ok, reason = _semantic_match(expected, wrong_diag)
    check("null-deref: rejects 'Missing authorization check'", not ok, reason)

    # Counterexample: generic single-keyword match must NOT pass
    generic = RecordedFinding(
        title="Missing check",
        priority="P2",
        path=expected.path,
        line=expected.line,
        explanation="A check is missing here.",
        severity="medium",
        cwe=None,
    )
    ok, reason = _semantic_match(expected, generic)
    check("null-deref: rejects generic single-keyword", not ok, reason)

    # Correct diagnosis must still match
    correct = RecordedFinding(
        title="Null dereference on order.items",
        priority="P1",
        path=expected.path,
        line=expected.line,
        explanation="The null check on order was removed. Accessing order.items when order is None raises AttributeError.",
        severity="high",
        cwe=None,
    )
    ok, reason = _semantic_match(expected, correct)
    check("null-deref: accepts correct diagnosis", ok, reason)

    # Wrong line must NOT match
    wrong_line = RecordedFinding(
        title="Null dereference on order.items",
        priority="P1",
        path=expected.path,
        line=expected.line + 1,
        explanation="The null check on order was removed. Accessing order.items when order is None raises AttributeError.",
        severity="high",
        cwe=None,
    )
    ok, reason = _semantic_match(expected, wrong_line)
    check("null-deref: rejects wrong line", not ok, reason)

    # Duplicate findings: one-to-one assignment
    output = ModelOutput(verdict="patch_incorrect", summary="test", findings=[correct, correct])
    result = evaluate_fixture(nd, output)
    check("null-deref: duplicate counted as FP", result.tp_count == 1 and result.fp_count == 1)

    # --- SQL injection counterexamples ---
    sql = next(f for f in fixtures if f.id == "security-sql-injection")
    sql_expected = sql.expected_findings[0]

    # Wrong CWE must NOT match
    wrong_cwe = RecordedFinding(
        title="SQL injection via string interpolation",
        priority="P1",
        path=sql_expected.path,
        line=sql_expected.line,
        explanation="User input is interpolated into SQL query.",
        severity="high",
        cwe="CWE-79",
    )
    ok, reason = _semantic_match(sql_expected, wrong_cwe)
    check("sql-injection: rejects wrong CWE", not ok, reason)

    # Missing CWE must NOT match (CWE is required)
    missing_cwe = RecordedFinding(
        title="SQL injection via string interpolation",
        priority="P1",
        path=sql_expected.path,
        line=sql_expected.line,
        explanation="User input is interpolated into SQL query.",
        severity="high",
        cwe=None,
    )
    ok, reason = _semantic_match(sql_expected, missing_cwe)
    check("sql-injection: rejects missing CWE", not ok, reason)

    # Correct SQL diagnosis must match
    correct_sql = RecordedFinding(
        title="SQL injection via string interpolation in get_user",
        priority="P1",
        path=sql_expected.path,
        line=sql_expected.line,
        explanation="The username parameter is interpolated directly into the SQL query string using an f-string instead of a parameterised query. CWE-89.",
        severity="high",
        cwe="CWE-89",
    )
    ok, reason = _semantic_match(sql_expected, correct_sql)
    check("sql-injection: accepts correct diagnosis", ok, reason)

    # Wrong diagnosis (typo) must NOT match SQL injection
    typo = RecordedFinding(
        title="Typo in variable name",
        priority="P3",
        path=sql_expected.path,
        line=sql_expected.line,
        explanation="There is a typo in the variable name.",
        severity="low",
        cwe=None,
    )
    ok, reason = _semantic_match(sql_expected, typo)
    check("sql-injection: rejects typo diagnosis", not ok, reason)


def test_capture_format() -> None:
    """Fix 2: capture format round-trip with honest provenance."""
    print("\n=== Fix 2: Capture format round-trip ===")
    fixtures = load_all_fixtures()
    f = fixtures[0]

    with tempfile.TemporaryDirectory() as tmpdir:
        capture_dir = Path(tmpdir)

        # Simulated capture must be labeled "simulated", never "measured"
        path = save_capture(
            f,
            f.recorded_output,
            provenance_type="simulated",
            model="simulated-client",
            capture_dir=capture_dir,
        )
        check("simulated capture file exists", path.exists())
        output, meta = load_capture(path)
        check("simulated provenance type", meta["provenance"]["type"] == "simulated")
        check("simulated model identifier", meta["provenance"]["model"] == "simulated-client")
        check("simulated output verdict matches", output.verdict == f.recorded_output.verdict)
        check("simulated output findings count", len(output.findings) == len(f.recorded_output.findings))
        check("simulated has prompt hashes", "prompt_hashes" in meta["provenance"])
        check("simulated has timestamp", "captured_at" in meta)

        # Measured capture must be labeled "measured"
        path2 = save_capture(
            f,
            f.recorded_output,
            provenance_type="measured",
            model="mistral-5-flash",
            capture_dir=capture_dir,
        )
        output2, meta2 = load_capture(path2)
        check("measured provenance type", meta2["provenance"]["type"] == "measured")
        check("measured model identifier", meta2["provenance"]["model"] == "mistral-5-flash")

        # Atomic write: no .tmp files left behind
        tmp_files = list(capture_dir.glob("*.tmp"))
        check("no temp files left behind", len(tmp_files) == 0)


def test_comparison_exit_semantics() -> None:
    """Fix 3: comparison must distinguish relative regression from absolute scores."""
    print("\n=== Fix 3: Comparison exit semantics ===")
    fixtures = load_all_fixtures()
    results = evaluate_all(fixtures)
    prompt_hashes = {f.prompt_path.name: compute_prompt_hash(f.prompt_path) for f in fixtures}
    report = build_report_json(results, fixtures, prompt_hashes=prompt_hashes)

    # Build an imperfect baseline (FP=1 on first fixture)
    baseline = json.loads(json.dumps(report))
    baseline["fixtures"][0]["fp"] = 1
    baseline["summary"]["false_positives"] = 1
    baseline["summary"]["precision"] = 0.9

    # Identical imperfect current: NOT a regression (default mode)
    current_same = json.loads(json.dumps(report))
    current_same["fixtures"][0]["fp"] = 1
    current_same["summary"]["false_positives"] = 1
    current_same["summary"]["precision"] = 0.9
    reg, _ = compare_with_baseline(current_same, baseline, strict=False)
    check("identical imperfect baseline: no regression (default)", len(reg) == 0)

    # Improvement: NOT a regression
    current_better = json.loads(json.dumps(report))
    reg, _ = compare_with_baseline(current_better, baseline, strict=False)
    check("improvement: no regression (default)", len(reg) == 0)

    # Regression: IS flagged
    current_worse = json.loads(json.dumps(report))
    current_worse["fixtures"][0]["fp"] = 2
    current_worse["summary"]["false_positives"] = 2
    current_worse["summary"]["precision"] = 0.5
    reg, _ = compare_with_baseline(current_worse, baseline, strict=False)
    check("regression: flagged (default)", len(reg) > 0)

    # Strict mode: unchanged imperfect produces notes
    reg, notes = compare_with_baseline(current_same, baseline, strict=True)
    check("strict mode: unchanged imperfect produces notes", len(notes) > 0 or len(reg) > 0)

    # Stale recordings increase is a regression
    baseline_clean = json.loads(json.dumps(report))
    baseline_clean["provenance_summary"]["stale"] = 0
    current_stale = json.loads(json.dumps(report))
    current_stale["provenance_summary"]["stale"] = 3
    reg, _ = compare_with_baseline(current_stale, baseline_clean, strict=False)
    check("stale increase: flagged as regression", len(reg) > 0)


def main() -> int:
    test_context_leak_prevention()
    test_semantic_matching_counterexamples()
    test_capture_format()
    test_comparison_exit_semantics()

    print(f"\n{'=' * 60}")
    print(f"  Results: {PASS} passed, {FAIL} failed")
    print(f"{'=' * 60}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
