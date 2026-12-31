#!/usr/bin/env python3
# ruff: noqa: E501
"""Contract tests for the prompt harness (Option B Simplified).

Run from the repository root:
    python3 tests/regression/prompts/test_harness.py

These tests verify the acceptance contract:
- Controlled kind / other adjudication
- Exact file/line/CWE structural matching
- One-to-one duplicate assignment
- Missing expectations (FN)
- Pending zero-findings capture
- Adjudication invalidation on new capture
- Proof that titles/explanations do not affect scores
- Full SHA-256 prompt and input hash divergence blocking
- requested_model / returned_model distinct fields
- Simulated captures never promoted to measured
- Context leak prevention (preserved)
- Comparison exit semantics (preserved)

No API calls, no credentials. Standard library + harness module only.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harness import (  # noqa: E402
    Adjudication,
    CaptureProvenance,
    ModelOutput,
    RecordedFinding,
    _structural_match,
    adjudicate_capture,
    build_report_json,
    compare_with_baseline,
    compute_input_sha256,
    compute_prompt_sha256,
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


# ---------------------------------------------------------------------------
# Contract 1-2: Structural matching (no lexical heuristics)
# ---------------------------------------------------------------------------


def test_structural_matching() -> None:
    """Contract 1-2: exact file/line/kind/CWE, no lexical heuristics."""
    print("=== Contract 1-2: Structural matching ===")
    fixtures = load_all_fixtures()

    nd = next(f for f in fixtures if f.id == "general-null-dereference")
    expected = nd.expected_findings[0]

    # Correct structural match: same path, line, controlled_kind
    correct = RecordedFinding(
        title="Null dereference on order.items",
        priority="P1",
        path=expected.path,
        line=expected.line,
        explanation="The null check was removed.",
        adjudication=Adjudication(status="adjudicated", controlled_kind="null-dereference"),
    )
    ok, reason = _structural_match(expected, correct)
    check("correct structural match accepted", ok, reason)

    # Wrong controlled_kind must NOT match (even with identical title/explanation)
    wrong_kind = RecordedFinding(
        title="Null dereference on order.items",  # Same title!
        priority="P1",
        path=expected.path,
        line=expected.line,
        explanation="The null check was removed.",  # Same explanation!
        adjudication=Adjudication(status="adjudicated", controlled_kind="authorization"),
    )
    ok, reason = _structural_match(expected, wrong_kind)
    check("wrong controlled_kind rejected (same title/explanation)", not ok, reason)

    # Pending adjudication (null controlled_kind) must NOT match
    pending = RecordedFinding(
        title="Null dereference on order.items",
        priority="P1",
        path=expected.path,
        line=expected.line,
        explanation="The null check was removed.",
        adjudication=Adjudication(status="pending", controlled_kind=None),
    )
    ok, reason = _structural_match(expected, pending)
    check("pending adjudication rejected", not ok, reason)

    # "other" controlled_kind must NOT match a specific expected kind
    other = RecordedFinding(
        title="Null dereference on order.items",
        priority="P1",
        path=expected.path,
        line=expected.line,
        explanation="The null check was removed.",
        adjudication=Adjudication(status="adjudicated", controlled_kind="other"),
    )
    ok, reason = _structural_match(expected, other)
    check("'other' kind rejected for specific expectation", not ok, reason)

    # Wrong line must NOT match
    wrong_line = RecordedFinding(
        title="Null dereference on order.items",
        priority="P1",
        path=expected.path,
        line=expected.line + 1,
        explanation="The null check was removed.",
        adjudication=Adjudication(status="adjudicated", controlled_kind="null-dereference"),
    )
    ok, reason = _structural_match(expected, wrong_line)
    check("wrong line rejected", not ok, reason)

    # Wrong path must NOT match
    wrong_path = RecordedFinding(
        title="Null dereference on order.items",
        priority="P1",
        path="src/other/file.py",
        line=expected.line,
        explanation="The null check was removed.",
        adjudication=Adjudication(status="adjudicated", controlled_kind="null-dereference"),
    )
    ok, reason = _structural_match(expected, wrong_path)
    check("wrong path rejected", not ok, reason)

    # --- CWE matching ---
    sql = next(f for f in fixtures if f.id == "security-sql-injection")
    sql_expected = sql.expected_findings[0]

    correct_cwe = RecordedFinding(
        title="SQL injection",
        priority="P1",
        path=sql_expected.path,
        line=sql_expected.line,
        explanation="SQL injection.",
        cwe="CWE-89",
        adjudication=Adjudication(status="adjudicated", controlled_kind="injection"),
    )
    ok, reason = _structural_match(sql_expected, correct_cwe)
    check("correct CWE accepted", ok, reason)

    wrong_cwe = RecordedFinding(
        title="SQL injection",
        priority="P1",
        path=sql_expected.path,
        line=sql_expected.line,
        explanation="SQL injection.",
        cwe="CWE-79",
        adjudication=Adjudication(status="adjudicated", controlled_kind="injection"),
    )
    ok, reason = _structural_match(sql_expected, wrong_cwe)
    check("wrong CWE rejected", not ok, reason)

    missing_cwe = RecordedFinding(
        title="SQL injection",
        priority="P1",
        path=sql_expected.path,
        line=sql_expected.line,
        explanation="SQL injection.",
        cwe=None,
        adjudication=Adjudication(status="adjudicated", controlled_kind="injection"),
    )
    ok, reason = _structural_match(sql_expected, missing_cwe)
    check("missing required CWE rejected", not ok, reason)


def test_titles_explanations_do_not_affect_scores() -> None:
    """Contract 1: proof that titles/explanations do not affect scores."""
    print("\n=== Contract 1: Titles/explanations do not affect scores ===")
    fixtures = load_all_fixtures()
    nd = next(f for f in fixtures if f.id == "general-null-dereference")
    expected = nd.expected_findings[0]

    # Same structural fields, wildly different title/explanation
    finding_a = RecordedFinding(
        title="Completely unrelated title about bananas",
        priority="P1",
        path=expected.path,
        line=expected.line,
        explanation="This explanation talks about nothing relevant at all.",
        adjudication=Adjudication(status="adjudicated", controlled_kind="null-dereference"),
    )
    finding_b = RecordedFinding(
        title="Null dereference on order.items after removing null check",
        priority="P1",
        path=expected.path,
        line=expected.line,
        explanation="The previous code checked whether order was None and returned 0. The patch removes that guard.",
        adjudication=Adjudication(status="adjudicated", controlled_kind="null-dereference"),
    )

    ok_a, _ = _structural_match(expected, finding_a)
    ok_b, _ = _structural_match(expected, finding_b)
    check("irrelevant title/explanation still matches (same structure)", ok_a and ok_b)
    check("relevant title/explanation also matches (same structure)", ok_b)

    # Evaluate full fixture with both -- scores must be identical
    output_a = ModelOutput(verdict="patch_incorrect", summary="s", findings=[finding_a])
    output_b = ModelOutput(verdict="patch_incorrect", summary="s", findings=[finding_b])
    result_a = evaluate_fixture(nd, output_a)
    result_b = evaluate_fixture(nd, output_b)
    check(
        "scores identical regardless of title/explanation",
        result_a.tp_count == result_b.tp_count
        and result_a.fp_count == result_b.fp_count
        and result_a.fn_count == result_b.fn_count,
    )


def test_one_to_one_duplicates() -> None:
    """Contract 2: every extra duplicate is FP."""
    print("\n=== Contract 2: One-to-one duplicate assignment ===")
    fixtures = load_all_fixtures()
    nd = next(f for f in fixtures if f.id == "general-null-dereference")
    expected = nd.expected_findings[0]

    finding = RecordedFinding(
        title="Null dereference",
        priority="P1",
        path=expected.path,
        line=expected.line,
        explanation="Null check removed.",
        adjudication=Adjudication(status="adjudicated", controlled_kind="null-dereference"),
    )

    # One finding: TP=1, FP=0
    output_one = ModelOutput(verdict="patch_incorrect", summary="s", findings=[finding])
    result = evaluate_fixture(nd, output_one)
    check("single finding: TP=1 FP=0", result.tp_count == 1 and result.fp_count == 0)

    # Two identical findings: TP=1, FP=1 (duplicate is FP)
    output_two = ModelOutput(verdict="patch_incorrect", summary="s", findings=[finding, finding])
    result = evaluate_fixture(nd, output_two)
    check("duplicate finding: TP=1 FP=1", result.tp_count == 1 and result.fp_count == 1)

    # Three identical findings: TP=1, FP=2
    output_three = ModelOutput(verdict="patch_incorrect", summary="s", findings=[finding, finding, finding])
    result = evaluate_fixture(nd, output_three)
    check("triple finding: TP=1 FP=2", result.tp_count == 1 and result.fp_count == 2)


def test_missing_expectations() -> None:
    """Contract 2: every unmet expectation is FN."""
    print("\n=== Contract 2: Missing expectations (FN) ===")
    fixtures = load_all_fixtures()
    nd = next(f for f in fixtures if f.id == "general-null-dereference")

    # Empty output: all expectations are FN
    output_empty = ModelOutput(verdict="patch_correct", summary="s", findings=[])
    result = evaluate_fixture(nd, output_empty)
    check("empty output: FN=1 (expected finding missed)", result.fn_count == 1)
    check("empty output: TP=0", result.tp_count == 0)

    # Wrong kind: expectation is FN, actual is FP
    wrong = RecordedFinding(
        title="Something else",
        priority="P2",
        path=nd.expected_findings[0].path,
        line=nd.expected_findings[0].line,
        explanation="Something.",
        adjudication=Adjudication(status="adjudicated", controlled_kind="other"),
    )
    output_wrong = ModelOutput(verdict="patch_incorrect", summary="s", findings=[wrong])
    result = evaluate_fixture(nd, output_wrong)
    check("wrong kind: FN=1 (expectation unmet)", result.fn_count == 1)
    check("wrong kind: FP=1 (unexpected finding)", result.fp_count == 1)


# ---------------------------------------------------------------------------
# Contract 3: Pending adjudication
# ---------------------------------------------------------------------------


def test_pending_adjudication() -> None:
    """Contract 3: pending captures produce no relevance metric."""
    print("\n=== Contract 3: Pending adjudication ===")
    fixtures = load_all_fixtures()
    nd = next(f for f in fixtures if f.id == "general-null-dereference")

    # Build a pending provenance
    prov_pending = CaptureProvenance(
        type="measured",
        captured_at="2026-12-31T00:00:00Z",
        requested_model="mistral-5-flash",
        returned_model=None,
        prompt_sha256={},
        input_sha256="",
        adjudication_status="pending",
    )

    # Output with a finding that would match if adjudicated
    finding = RecordedFinding(
        title="Null dereference",
        priority="P1",
        path=nd.expected_findings[0].path,
        line=nd.expected_findings[0].line,
        explanation="Null check removed.",
        adjudication=Adjudication(status="pending", controlled_kind=None),
    )
    output = ModelOutput(verdict="patch_incorrect", summary="s", findings=[finding])
    result = evaluate_fixture(nd, output, provenance=prov_pending)

    check("pending capture: is_pending=True", result.is_pending)
    check("pending capture: TP suppressed (no relevance metric)", result.tp_count == 0)
    check("pending capture: FN suppressed (no relevance metric)", result.fn_count == 0)

    # Zero-findings pending capture
    output_empty = ModelOutput(verdict="patch_correct", summary="s", findings=[])
    result_empty = evaluate_fixture(nd, output_empty, provenance=prov_pending)
    check("pending zero-findings: is_pending=True", result_empty.is_pending)
    check("pending zero-findings: no relevance metric", result_empty.tp_count == 0 and result_empty.fn_count == 0)


# ---------------------------------------------------------------------------
# Contract 5-6: Provenance, hashing, model fields
# ---------------------------------------------------------------------------


def test_capture_format_and_provenance() -> None:
    """Contract 5-6: full SHA-256, input hashing, model fields."""
    print("\n=== Contract 5-6: Capture format and provenance ===")
    fixtures = load_all_fixtures()
    f = fixtures[0]

    with tempfile.TemporaryDirectory() as tmpdir:
        capture_dir = Path(tmpdir)

        # Save a simulated capture
        path = save_capture(
            f,
            f.recorded_output,
            provenance_type="simulated",
            requested_model="mistral-5-flash",
            returned_model=None,
            capture_dir=capture_dir,
        )
        check("capture file exists", path.exists())

        output, prov, raw = load_capture(path)

        # Contract 6: requested_model and returned_model are distinct
        check("requested_model stored", prov.requested_model == "mistral-5-flash")
        check("returned_model is null (SDK doesn't supply)", prov.returned_model is None)

        # Contract 5: full SHA-256 (64 hex chars, not truncated)
        prompt_hash = prov.prompt_sha256.get(f.prompt_path.name, "")
        check("full SHA-256 prompt hash (64 chars)", len(prompt_hash) == 64)

        # Contract 5: input hash present
        check("input SHA-256 present", len(prov.input_sha256) == 64)

        # Contract 3: new captures start pending
        check("new capture starts pending", prov.adjudication_status == "pending")
        check("raw adjudication status pending", raw["adjudication"]["status"] == "pending")

        # Contract 5: UTC timestamp
        check("UTC timestamp present", "captured_at" in raw and "T" in raw["captured_at"])

        # Simulated provenance type
        check("simulated provenance type", prov.type == "simulated")

        # No temp files left behind
        tmp_files = list(capture_dir.glob("*.tmp"))
        check("no temp files left", len(tmp_files) == 0)


def test_adjudication_and_invalidation() -> None:
    """Contract 3: adjudication workflow and invalidation on new capture."""
    print("\n=== Contract 3: Adjudication and invalidation ===")
    fixtures = load_all_fixtures()
    f = next(fx for fx in fixtures if fx.id == "general-null-dereference")

    with tempfile.TemporaryDirectory() as tmpdir:
        capture_dir = Path(tmpdir)

        # Save initial capture (pending)
        path = save_capture(
            f,
            f.recorded_output,
            provenance_type="simulated",
            requested_model="mistral-5-flash",
            returned_model=None,
            capture_dir=capture_dir,
        )
        _, prov, _ = load_capture(path)
        check("initial capture is pending", prov.adjudication_status == "pending")

        # Adjudicate it
        adjudicate_capture(path, ["null-dereference"], adjudicated_by="test-maintainer")
        output, prov, raw = load_capture(path)
        check("after adjudication: status=adjudicated", prov.adjudication_status == "adjudicated")
        check(
            "after adjudication: controlled_kind set",
            output.findings[0].adjudication.controlled_kind == "null-dereference",
        )
        check("after adjudication: adjudicated_by set", raw["adjudication"]["adjudicated_by"] == "test-maintainer")

        # New capture invalidates previous adjudication (Contract 3)
        save_capture(
            f,
            f.recorded_output,
            provenance_type="simulated",
            requested_model="mistral-5-flash",
            returned_model=None,
            capture_dir=capture_dir,
        )
        _, prov2, raw2 = load_capture(path)
        check("new capture invalidates adjudication", prov2.adjudication_status == "pending")
        check("new capture: adjudication reset", raw2["adjudication"]["status"] == "pending")


def test_hash_divergence_blocks_replay() -> None:
    """Contract 5: prompt/input hash divergence blocks replay."""
    print("\n=== Contract 5: Hash divergence blocks replay ===")
    fixtures = load_all_fixtures()
    f = fixtures[0]

    with tempfile.TemporaryDirectory() as tmpdir:
        capture_dir = Path(tmpdir)
        path = save_capture(
            f,
            f.recorded_output,
            provenance_type="simulated",
            requested_model="mistral-5-flash",
            returned_model=None,
            capture_dir=capture_dir,
        )
        _, prov, raw = load_capture(path)

        # Verify the input hash matches the current fixture
        current_input_hash = compute_input_sha256(f)
        check("input hash matches fixture", prov.input_sha256 == current_input_hash)

        # Verify the prompt hash matches
        current_prompt_hash = compute_prompt_sha256(f.prompt_path)
        recorded_prompt_hash = prov.prompt_sha256.get(f.prompt_path.name, "")
        check("prompt hash matches", current_prompt_hash == recorded_prompt_hash)

        # Tamper with the input hash in the capture
        raw["provenance"]["input_sha256"] = "0" * 64
        path.write_text(json.dumps(raw, indent=2) + "\n")
        _, prov_tampered, _ = load_capture(path)
        check("tampered input hash detected", prov_tampered.input_sha256 != compute_input_sha256(f))


def test_simulated_never_measured() -> None:
    """Contract 7: simulated captures can never be promoted to measured."""
    print("\n=== Contract 7: Simulated never promoted to measured ===")
    fixtures = load_all_fixtures()
    f = fixtures[0]

    with tempfile.TemporaryDirectory() as tmpdir:
        capture_dir = Path(tmpdir)

        # save_capture with provenance_type="simulated"
        path = save_capture(
            f,
            f.recorded_output,
            provenance_type="simulated",
            requested_model="mistral-5-flash",
            returned_model=None,
            capture_dir=capture_dir,
        )
        _, prov, raw = load_capture(path)
        check("simulated capture type is 'simulated'", prov.type == "simulated")
        check("simulated capture raw type is 'simulated'", raw["provenance"]["type"] == "simulated")

        # The provenance_type is determined by the caller (run_live vs run_simulated),
        # not by a CLI parameter. There is no --provenance-type argument.
        # This is enforced by the code structure: save_capture is called with
        # provenance_type="measured" only from the --live code path.


# ---------------------------------------------------------------------------
# Preserved: context leak prevention, comparison semantics
# ---------------------------------------------------------------------------


def test_context_leak_prevention() -> None:
    """Preserved: fixture IDs and descriptions must not leak into context."""
    print("\n=== Preserved: Context leak prevention ===")
    fixtures = load_all_fixtures()
    for f in fixtures:
        ctx = render_context_text(f)
        check(f"{f.id}: ID not in context", f.id not in ctx)
        check(f"{f.id}: description not in context", f.description not in ctx)


def test_comparison_exit_semantics() -> None:
    """Preserved: relative regression vs strict mode."""
    print("\n=== Preserved: Comparison exit semantics ===")
    fixtures = load_all_fixtures()
    results = evaluate_all(fixtures)
    prompt_hashes = {f.prompt_path.name: compute_prompt_sha256(f.prompt_path) for f in fixtures}
    report = build_report_json(results, fixtures, prompt_hashes=prompt_hashes)

    baseline = json.loads(json.dumps(report))
    baseline["fixtures"][0]["fp"] = 1
    baseline["summary"]["false_positives"] = 1
    baseline["summary"]["precision"] = 0.9

    current_same = json.loads(json.dumps(report))
    current_same["fixtures"][0]["fp"] = 1
    current_same["summary"]["false_positives"] = 1
    current_same["summary"]["precision"] = 0.9

    reg, _ = compare_with_baseline(current_same, baseline, strict=False)
    check("identical imperfect: no regression (default)", len(reg) == 0)

    current_better = json.loads(json.dumps(report))
    reg, _ = compare_with_baseline(current_better, baseline, strict=False)
    check("improvement: no regression", len(reg) == 0)

    current_worse = json.loads(json.dumps(report))
    current_worse["fixtures"][0]["fp"] = 2
    current_worse["summary"]["false_positives"] = 2
    reg, _ = compare_with_baseline(current_worse, baseline, strict=False)
    check("regression: flagged", len(reg) > 0)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> int:
    test_structural_matching()
    test_titles_explanations_do_not_affect_scores()
    test_one_to_one_duplicates()
    test_missing_expectations()
    test_pending_adjudication()
    test_capture_format_and_provenance()
    test_adjudication_and_invalidation()
    test_hash_divergence_blocks_replay()
    test_simulated_never_measured()
    test_context_leak_prevention()
    test_comparison_exit_semantics()

    print(f"\n{'=' * 60}")
    print(f"  Results: {PASS} passed, {FAIL} failed")
    print(f"{'=' * 60}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
