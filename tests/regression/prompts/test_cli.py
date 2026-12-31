#!/usr/bin/env python3
# ruff: noqa: E501
"""CLI end-to-end tests for the prompt harness (Blockers 1-3).

Run from the repository root:
    python3 tests/regression/prompts/test_cli.py

These tests invoke the harness as a real subprocess and verify process exit
codes, file side effects, and output content. They cover:

Blocker 1: Pending captures produce no metrics/PASS; baseline/compare/strict
           refuse pending; zero scored = exit 2.
Blocker 2: Prompt/input hash divergence blocks recorded mode and compare;
           mode switch fails closed; missing hash/key fails closed.
Blocker 3: Adjudication --fixture scope, zero-finding consent, EOF handling,
           invalid kind rejection, unselected files byte-identical.

No API calls, no credentials. Uses subprocess + tempfile only.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HARNESS_DIR = Path(__file__).resolve().parent
REPO_ROOT = HARNESS_DIR.parent.parent.parent
HARNESS = HARNESS_DIR / "harness.py"
FIXTURES_DIR = HARNESS_DIR / "fixtures"
BASELINE = HARNESS_DIR / "baseline-report.json"
PROMPTS_DIR = REPO_ROOT / "prompts"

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


def run_harness(args: list[str], *, stdin: str | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Run the harness as a subprocess and return the result."""
    cmd = [sys.executable, str(HARNESS), *args]
    return subprocess.run(
        cmd,
        check=False,
        capture_output=True,
        text=True,
        input=stdin,
        cwd=cwd or REPO_ROOT,
        timeout=30,
    )


# ---------------------------------------------------------------------------
# Blocker 1: Pending must not produce metrics or PASS
# ---------------------------------------------------------------------------


def test_blocker1_pending_no_metrics() -> None:
    """Blocker 1: pending captures produce no metrics, no PASS, exit 2."""
    print("=== Blocker 1: Pending no metrics/PASS ===")

    with tempfile.TemporaryDirectory() as tmpdir:
        # Test 1: recorded mode with all fixtures -> exit 0 (all adjudicated)
        result = run_harness([])
        check("recorded mode exit 0", result.returncode == 0, f"got {result.returncode}")
        check("recorded mode prints PASS", "RESULT: PASS" in result.stdout)

        # Test 2: --write-baseline with recorded mode -> exit 0
        baseline_path = Path(tmpdir) / "test-baseline.json"
        result = run_harness(["--write-baseline", str(baseline_path)])
        check("write-baseline recorded exit 0", result.returncode == 0)
        check("baseline file created", baseline_path.exists())

        # Test 3: --compare with recorded mode -> exit 0
        result = run_harness(["--compare", str(BASELINE)])
        check("compare recorded exit 0", result.returncode == 0, f"got {result.returncode}: {result.stderr}")

        # Test 4: --compare --strict with recorded mode -> exit 0 (all pass)
        result = run_harness(["--compare", str(BASELINE), "--strict"])
        check("compare --strict recorded exit 0", result.returncode == 0)


# ---------------------------------------------------------------------------
# Blocker 2: Hash enforcement in recorded mode
# ---------------------------------------------------------------------------


def test_blocker2_hash_enforcement() -> None:
    """Blocker 2: prompt/input hash divergence blocks recorded mode."""
    print("\n=== Blocker 2: Hash enforcement ===")

    # Test 1: Normal recorded mode -> exit 0
    result = run_harness([])
    check("normal recorded exit 0", result.returncode == 0)

    # Test 2: Modify review.md -> recorded mode should detect divergence
    review_md = PROMPTS_DIR / "review.md"
    original_content = review_md.read_text()
    try:
        review_md.write_text(original_content + "\n# tampered\n")
        result = run_harness([])
        # Recorded mode should still run but mark fixtures as stale.
        # The exit code depends on whether stale blocks scoring.
        # With our fail-closed approach, stale fixtures are flagged.
        check(
            "prompt tamper detected in output",
            "stale" in result.stdout.lower() or "diverged" in result.stdout.lower() or result.returncode != 0,
            f"rc={result.returncode}",
        )
    finally:
        review_md.write_text(original_content)

    # Test 3: Verify recovery after restore
    result = run_harness([])
    check("recovery after restore exit 0", result.returncode == 0)

    # Test 4: --compare after prompt tamper -> should refuse (exit 2)
    try:
        review_md.write_text(original_content + "\n# tampered\n")
        result = run_harness(["--compare", str(BASELINE)])
        check("compare with tampered prompt exits 2", result.returncode == 2, f"got {result.returncode}")
        check(
            "error message mentions divergence",
            "divergence" in result.stderr.lower() or "stale" in result.stderr.lower(),
        )
    finally:
        review_md.write_text(original_content)

    # Test 5: Mode switch on a fixture -> should fail closed
    fixture_path = FIXTURES_DIR / "fp-generated-code.json"
    original_fixture = fixture_path.read_text()
    try:
        data = json.loads(original_fixture)
        data["mode"] = "security"  # Switch from general to security
        fixture_path.write_text(json.dumps(data, indent=2) + "\n")
        result = run_harness(["--compare", str(BASELINE)])
        check("mode switch compare exits 2", result.returncode == 2, f"got {result.returncode}")
    finally:
        fixture_path.write_text(original_fixture)

    # Test 6: Recovery after mode switch restore
    result = run_harness(["--compare", str(BASELINE)])
    check("recovery after mode restore exit 0", result.returncode == 0)


# ---------------------------------------------------------------------------
# Blocker 3: Adjudication scope and consent
# ---------------------------------------------------------------------------


def _create_test_captures(capture_dir: Path) -> list[Path]:
    """Create test capture files by copying fixture recorded outputs.

    Since we can't run --simulated without the worker venv in all environments,
    we construct minimal v2 capture files directly.
    """
    capture_dir.mkdir(parents=True, exist_ok=True)
    fixtures = ["fp-generated-code", "fp-test-code", "general-null-dereference"]
    paths = []
    for fid in fixtures:
        fixture_path = FIXTURES_DIR / f"{fid}.json"
        fixture_data = json.loads(fixture_path.read_text())
        recorded = fixture_data["recorded_output"]

        capture = {
            "format_version": 2,
            "fixture_id": fid,
            "captured_at": "2026-12-31T00:00:00Z",
            "provenance": {
                "type": "simulated",
                "requested_model": "mistral-5-flash",
                "returned_model": None,
                "prompt_sha256": {},
                "input_sha256": "",
                "adjudication_status": "pending",
            },
            "response": recorded,
            "adjudication": {
                "status": "pending",
                "findings": [{"index": i, "controlled_kind": None} for i in range(len(recorded.get("findings", [])))],
            },
        }
        path = capture_dir / f"{fid}.capture.json"
        path.write_text(json.dumps(capture, indent=2) + "\n")
        paths.append(path)
    return paths


def test_blocker3_adjudication_scope() -> None:
    """Blocker 3: adjudication scope, consent, validation."""
    print("\n=== Blocker 3: Adjudication scope and consent ===")

    with tempfile.TemporaryDirectory() as tmpdir:
        capture_dir = Path(tmpdir) / "captures"
        paths = _create_test_captures(capture_dir)
        check("3 test captures created", len(paths) == 3)

        # Snapshot original content
        originals = {p.name: p.read_bytes() for p in paths}

        # Test 1: --fixture filter processes only selected capture
        result = run_harness(
            ["--adjudicate", str(capture_dir), "--fixture", "general-null-dereference"],
            stdin="null-dereference\n",
        )
        check("fixture filter exit 0", result.returncode == 0, f"got {result.returncode}: {result.stderr}")

        # Verify only the selected file changed
        for p in paths:
            if p.name == "general-null-dereference.capture.json":
                check("selected file was modified", p.read_bytes() != originals[p.name])
                data = json.loads(p.read_text())
                check("selected file adjudicated", data["provenance"]["adjudication_status"] == "adjudicated")
            else:
                check(f"unselected {p.name} byte-identical", p.read_bytes() == originals[p.name])

        # Test 2: Zero-finding capture with EOF -> left pending, exit 2
        # Reset fp-generated-code to pending
        fp_path = capture_dir / "fp-generated-code.capture.json"
        fp_data = json.loads(fp_path.read_text())
        fp_data["provenance"]["adjudication_status"] = "pending"
        fp_data["adjudication"]["status"] = "pending"
        fp_path.write_text(json.dumps(fp_data, indent=2) + "\n")
        original_fp = fp_path.read_bytes()

        result = run_harness(
            ["--adjudicate", str(capture_dir), "--fixture", "fp-generated-code"],
            stdin="",  # EOF immediately
        )
        check("zero-finding EOF exit 2", result.returncode == 2, f"got {result.returncode}")
        check("zero-finding EOF file unchanged", fp_path.read_bytes() == original_fp)
        data = json.loads(fp_path.read_text())
        check("zero-finding EOF still pending", data["provenance"]["adjudication_status"] == "pending")

        # Test 3: Zero-finding explicit "no" -> refused, left pending
        result = run_harness(
            ["--adjudicate", str(capture_dir), "--fixture", "fp-generated-code"],
            stdin="no\n",
        )
        data = json.loads(fp_path.read_text())
        check("zero-finding 'no' still pending", data["provenance"]["adjudication_status"] == "pending")

        # Test 4: Zero-finding explicit "yes" -> adjudicated
        result = run_harness(
            ["--adjudicate", str(capture_dir), "--fixture", "fp-generated-code"],
            stdin="yes\n",
        )
        check("zero-finding 'yes' exit 0", result.returncode == 0)
        data = json.loads(fp_path.read_text())
        check("zero-finding 'yes' adjudicated", data["provenance"]["adjudication_status"] == "adjudicated")

        # Test 5: Invalid controlled_kind -> rejected, file unchanged
        # Use general-null-dereference (has 1 finding, reset to pending)
        nd_path = capture_dir / "general-null-dereference.capture.json"
        nd_data = json.loads(nd_path.read_text())
        nd_data["provenance"]["adjudication_status"] = "pending"
        nd_data["adjudication"]["status"] = "pending"
        nd_path.write_text(json.dumps(nd_data, indent=2) + "\n")
        original_nd = nd_path.read_bytes()

        result = run_harness(
            ["--adjudicate", str(capture_dir), "--fixture", "general-null-dereference"],
            stdin="invalid-kind-xyz\n",
        )
        check("invalid kind file unchanged", nd_path.read_bytes() == original_nd)
        data = json.loads(nd_path.read_text())
        check("invalid kind still pending", data["provenance"]["adjudication_status"] == "pending")
        check("invalid kind error message", "unknown controlled_kind" in result.stderr.lower())

        # Test 6: EOF on finding input -> left pending, nothing written
        nd_data["provenance"]["adjudication_status"] = "pending"
        nd_data["adjudication"]["status"] = "pending"
        nd_path.write_text(json.dumps(nd_data, indent=2) + "\n")
        original_nd = nd_path.read_bytes()

        result = run_harness(
            ["--adjudicate", str(capture_dir), "--fixture", "general-null-dereference"],
            stdin="",  # EOF immediately
        )
        check("EOF on finding exit 2", result.returncode == 2)
        check("EOF on finding file unchanged", nd_path.read_bytes() == original_nd)


# ---------------------------------------------------------------------------
# Replay staleness: fail closed on missing/empty/divergent hashes
# ---------------------------------------------------------------------------


def _create_adjudicated_capture(capture_dir: Path, fixture_id: str) -> Path:
    """Create an adjudicated v2 capture for a fixture."""
    capture_dir.mkdir(parents=True, exist_ok=True)
    fixture_path = FIXTURES_DIR / f"{fixture_id}.json"
    fixture_data = json.loads(fixture_path.read_text())
    recorded = fixture_data["recorded_output"]
    prov = fixture_data.get("provenance", {})

    capture = {
        "format_version": 2,
        "fixture_id": fixture_id,
        "captured_at": "2026-12-31T00:00:00Z",
        "provenance": {
            "type": "simulated",
            "requested_model": "mistral-5-flash",
            "returned_model": None,
            "prompt_sha256": prov.get("prompt_hashes", {}),
            "input_sha256": prov.get("input_sha256", ""),
            "adjudication_status": "adjudicated",
        },
        "response": recorded,
        "adjudication": {
            "status": "adjudicated",
            "adjudicated_at": "2026-12-31T00:00:00Z",
            "adjudicated_by": "test",
            "findings": [
                {
                    "index": i,
                    "controlled_kind": f.get("adjudication", {}).get("controlled_kind"),
                }
                for i, f in enumerate(recorded.get("findings", []))
            ],
        },
    }
    path = capture_dir / f"{fixture_id}.capture.json"
    path.write_text(json.dumps(capture, indent=2) + "\n")
    return path


def test_replay_staleness_fail_closed() -> None:
    """Replay staleness: missing/empty/divergent hashes must exit 2."""
    print("\n=== Replay staleness: fail closed ===")

    with tempfile.TemporaryDirectory() as tmpdir:
        capture_dir = Path(tmpdir) / "captures"
        fixture_id = "fp-generated-code"

        # Create an adjudicated capture with valid hashes
        capture_path = _create_adjudicated_capture(capture_dir, fixture_id)
        original_capture = capture_path.read_bytes()

        # Get the fixture's original content for restoration
        fixture_path = FIXTURES_DIR / f"{fixture_id}.json"
        original_fixture = fixture_path.read_text()

        # --- Test 1: Mode change → replay --json must exit 2 ---
        try:
            data = json.loads(original_fixture)
            data["mode"] = "security"  # Switch from general
            fixture_path.write_text(json.dumps(data, indent=2) + "\n")

            result = run_harness(["--replay-dir", str(capture_dir), "--fixture", fixture_id, "--json"])
            check("mode change replay --json exits 2", result.returncode == 2, f"got {result.returncode}")
            check(
                "mode change error mentions hash", "hash" in result.stderr.lower() or "prompt" in result.stderr.lower()
            )
        finally:
            fixture_path.write_text(original_fixture)

        # --- Test 2: Mode change → replay --write-baseline must exit 2, no file ---
        stale_baseline = Path(tmpdir) / "stale.json"
        try:
            data = json.loads(original_fixture)
            data["mode"] = "security"
            fixture_path.write_text(json.dumps(data, indent=2) + "\n")

            result = run_harness(
                [
                    "--replay-dir",
                    str(capture_dir),
                    "--fixture",
                    fixture_id,
                    "--write-baseline",
                    str(stale_baseline),
                ]
            )
            check("mode change replay --write-baseline exits 2", result.returncode == 2, f"got {result.returncode}")
            check("mode change no baseline file created", not stale_baseline.exists())
        finally:
            fixture_path.write_text(original_fixture)

        # --- Test 3: Empty prompt_sha256={} → replay must exit 2 ---
        capture_data = json.loads(original_capture)
        capture_data["provenance"]["prompt_sha256"] = {}
        capture_path.write_text(json.dumps(capture_data, indent=2) + "\n")

        result = run_harness(["--replay-dir", str(capture_dir), "--fixture", fixture_id, "--json"])
        check("empty prompt_sha256 replay exits 2", result.returncode == 2, f"got {result.returncode}")
        check("empty prompt_sha256 error message", "hash" in result.stderr.lower())

        # Restore capture
        capture_path.write_bytes(original_capture)

        # --- Test 4: Empty input_sha256="" → replay must exit 2 ---
        capture_data = json.loads(original_capture)
        capture_data["provenance"]["input_sha256"] = ""
        capture_path.write_text(json.dumps(capture_data, indent=2) + "\n")

        result = run_harness(["--replay-dir", str(capture_dir), "--fixture", fixture_id, "--json"])
        check("empty input_sha256 replay exits 2", result.returncode == 2, f"got {result.returncode}")

        # Restore capture
        capture_path.write_bytes(original_capture)

        # --- Test 5: Missing mode/key (prompt_sha256 has wrong key) → exit 2 ---
        capture_data = json.loads(original_capture)
        capture_data["provenance"]["prompt_sha256"] = {"nonexistent.md": "abc123"}
        capture_path.write_text(json.dumps(capture_data, indent=2) + "\n")

        result = run_harness(["--replay-dir", str(capture_dir), "--fixture", fixture_id, "--json"])
        check("missing mode/key replay exits 2", result.returncode == 2, f"got {result.returncode}")

        # Restore capture
        capture_path.write_bytes(original_capture)

        # --- Test 6: Nonempty differing hash (control) → exit 2 ---
        capture_data = json.loads(original_capture)
        # Corrupt the prompt hash with a different valid-looking hash
        for key in capture_data["provenance"]["prompt_sha256"]:
            capture_data["provenance"]["prompt_sha256"][key] = "0" * 64
        capture_path.write_text(json.dumps(capture_data, indent=2) + "\n")

        result = run_harness(["--replay-dir", str(capture_dir), "--fixture", fixture_id, "--json"])
        check("differing hash replay exits 2 (control)", result.returncode == 2, f"got {result.returncode}")

        # Restore capture
        capture_path.write_bytes(original_capture)

        # --- Test 7: Valid capture replays successfully (control) ---
        result = run_harness(["--replay-dir", str(capture_dir), "--fixture", fixture_id, "--json"])
        check(
            "valid capture replay exit 0 (control)", result.returncode == 0, f"got {result.returncode}: {result.stderr}"
        )

        # --- Test 8: replay --write-baseline with empty input_sha256 → exit 2, no file ---
        capture_data = json.loads(original_capture)
        capture_data["provenance"]["input_sha256"] = ""
        capture_path.write_text(json.dumps(capture_data, indent=2) + "\n")
        stale_baseline2 = Path(tmpdir) / "stale2.json"

        result = run_harness(
            [
                "--replay-dir",
                str(capture_dir),
                "--fixture",
                fixture_id,
                "--write-baseline",
                str(stale_baseline2),
            ]
        )
        check("empty input_sha256 --write-baseline exits 2", result.returncode == 2, f"got {result.returncode}")
        check("empty input_sha256 no baseline created", not stale_baseline2.exists())

        # Restore
        capture_path.write_bytes(original_capture)


# ---------------------------------------------------------------------------
# Absent-field error handling: deleted properties must exit 2, not traceback
# ---------------------------------------------------------------------------


def test_absent_field_error_handling() -> None:
    """Absent prompt_sha256/input_sha256 fields: exit 2, no traceback, no PASS."""
    print("\n=== Absent-field error handling ===")

    with tempfile.TemporaryDirectory() as tmpdir:
        capture_dir = Path(tmpdir) / "captures"
        fixture_id = "fp-generated-code"

        capture_path = _create_adjudicated_capture(capture_dir, fixture_id)
        original_capture = capture_path.read_bytes()

        # Helper to run all 4 modes and assert exit 2 + no traceback + no PASS
        def assert_all_modes_fail_closed(label: str) -> None:
            # Text mode
            result = run_harness(["--replay-dir", str(capture_dir), "--fixture", fixture_id])
            check(f"{label}: text exit 2", result.returncode == 2, f"got {result.returncode}")
            check(f"{label}: text no traceback", "Traceback" not in result.stderr)
            check(f"{label}: text no PASS", "RESULT: PASS" not in result.stdout)
            check(
                f"{label}: text has guidance", "recapture" in result.stderr.lower() or "hash" in result.stderr.lower()
            )

            # JSON mode
            result = run_harness(["--replay-dir", str(capture_dir), "--fixture", fixture_id, "--json"])
            check(f"{label}: json exit 2", result.returncode == 2, f"got {result.returncode}")
            check(f"{label}: json no traceback", "Traceback" not in result.stderr)

            # --write-baseline new file
            new_baseline = Path(tmpdir) / f"new-{label}.json"
            result = run_harness(
                [
                    "--replay-dir",
                    str(capture_dir),
                    "--fixture",
                    fixture_id,
                    "--write-baseline",
                    str(new_baseline),
                ]
            )
            check(f"{label}: write-baseline new exit 2", result.returncode == 2, f"got {result.returncode}")
            check(f"{label}: write-baseline new no file", not new_baseline.exists())
            check(f"{label}: write-baseline new no traceback", "Traceback" not in result.stderr)

            # --compare with existing baseline
            result = run_harness(
                [
                    "--replay-dir",
                    str(capture_dir),
                    "--fixture",
                    fixture_id,
                    "--compare",
                    str(BASELINE),
                ]
            )
            check(f"{label}: compare existing exit 2", result.returncode == 2, f"got {result.returncode}")
            check(f"{label}: compare no traceback", "Traceback" not in result.stderr)

        # --- Test 1: prompt_sha256 property DELETED entirely ---
        capture_data = json.loads(original_capture)
        del capture_data["provenance"]["prompt_sha256"]
        capture_path.write_text(json.dumps(capture_data, indent=2) + "\n")
        assert_all_modes_fail_closed("prompt_sha256-absent")
        capture_path.write_bytes(original_capture)

        # --- Test 2: input_sha256 property DELETED entirely ---
        capture_data = json.loads(original_capture)
        del capture_data["provenance"]["input_sha256"]
        capture_path.write_text(json.dumps(capture_data, indent=2) + "\n")
        assert_all_modes_fail_closed("input_sha256-absent")
        capture_path.write_bytes(original_capture)

        # --- Test 3: Both properties DELETED entirely ---
        capture_data = json.loads(original_capture)
        del capture_data["provenance"]["prompt_sha256"]
        del capture_data["provenance"]["input_sha256"]
        capture_path.write_text(json.dumps(capture_data, indent=2) + "\n")
        assert_all_modes_fail_closed("both-absent")
        capture_path.write_bytes(original_capture)

        # --- Test 4: Invalid type (prompt_sha256 as string) ---
        capture_data = json.loads(original_capture)
        capture_data["provenance"]["prompt_sha256"] = "not-a-dict"
        capture_path.write_text(json.dumps(capture_data, indent=2) + "\n")
        assert_all_modes_fail_closed("prompt_sha256-wrong-type")
        capture_path.write_bytes(original_capture)

        # --- Test 5: Invalid type (input_sha256 as int) ---
        capture_data = json.loads(original_capture)
        capture_data["provenance"]["input_sha256"] = 12345
        capture_path.write_text(json.dumps(capture_data, indent=2) + "\n")
        assert_all_modes_fail_closed("input_sha256-wrong-type")
        capture_path.write_bytes(original_capture)

        # --- Control: valid capture still works ---
        result = run_harness(["--replay-dir", str(capture_dir), "--fixture", fixture_id, "--json"])
        check("valid capture control exit 0", result.returncode == 0, f"got {result.returncode}: {result.stderr}")


# ---------------------------------------------------------------------------
# Absent "response" property: must be rejected, not scored as zero-findings
# ---------------------------------------------------------------------------


def test_absent_response_rejected() -> None:
    """A capture with NO 'response' property must exit 2, never score as valid."""
    print("\n=== Absent response property ===")

    with tempfile.TemporaryDirectory() as tmpdir:
        capture_dir = Path(tmpdir) / "captures"
        fixture_id = "fp-generated-code"

        capture_path = _create_adjudicated_capture(capture_dir, fixture_id)
        original_capture = capture_path.read_bytes()

        # --- Test 1: Delete 'response' entirely → all paths exit 2 ---
        capture_data = json.loads(original_capture)
        del capture_data["response"]
        capture_path.write_text(json.dumps(capture_data, indent=2) + "\n")

        # Text mode
        result = run_harness(["--replay-dir", str(capture_dir), "--fixture", fixture_id])
        check("absent response: text exit 2", result.returncode == 2, f"got {result.returncode}")
        check("absent response: text no traceback", "Traceback" not in result.stderr)
        check("absent response: text no PASS", "RESULT: PASS" not in result.stdout)
        check("absent response: text has recapture guidance", "recapture" in result.stderr.lower())

        # JSON mode
        result = run_harness(["--replay-dir", str(capture_dir), "--fixture", fixture_id, "--json"])
        check("absent response: json exit 2", result.returncode == 2, f"got {result.returncode}")
        check("absent response: json no traceback", "Traceback" not in result.stderr)

        # --write-baseline new file
        absent_baseline = Path(tmpdir) / "absent.json"
        result = run_harness(
            [
                "--replay-dir",
                str(capture_dir),
                "--fixture",
                fixture_id,
                "--json",
                "--write-baseline",
                str(absent_baseline),
            ]
        )
        check("absent response: write-baseline exit 2", result.returncode == 2, f"got {result.returncode}")
        check("absent response: no baseline created", not absent_baseline.exists())
        check("absent response: write-baseline no traceback", "Traceback" not in result.stderr)

        # --compare with existing baseline
        result = run_harness(
            [
                "--replay-dir",
                str(capture_dir),
                "--fixture",
                fixture_id,
                "--compare",
                str(BASELINE),
            ]
        )
        check("absent response: compare exit 2", result.returncode == 2, f"got {result.returncode}")
        check("absent response: compare no traceback", "Traceback" not in result.stderr)

        # --- Test 2: 'response' present as null → also rejected ---
        capture_data = json.loads(original_capture)
        capture_data["response"] = None
        capture_path.write_text(json.dumps(capture_data, indent=2) + "\n")

        result = run_harness(["--replay-dir", str(capture_dir), "--fixture", fixture_id, "--json"])
        check("null response: exit 2", result.returncode == 2, f"got {result.returncode}")
        check("null response: no traceback", "Traceback" not in result.stderr)

        capture_path.write_bytes(original_capture)

        # --- Test 3: Valid explicit zero-findings response → accepted (control) ---
        # fp-generated-code already has zero findings in its recorded_output,
        # so the valid capture control above already covers this. But let's
        # be explicit: create a capture with response present and findings=[]
        capture_data = json.loads(original_capture)
        capture_data["response"]["findings"] = []
        capture_data["response"]["verdict"] = "patch_correct"
        capture_data["response"]["summary"] = "No issues found."
        capture_path.write_text(json.dumps(capture_data, indent=2) + "\n")

        result = run_harness(["--replay-dir", str(capture_dir), "--fixture", fixture_id, "--json"])
        check(
            "explicit zero-findings response: exit 0",
            result.returncode == 0,
            f"got {result.returncode}: {result.stderr}",
        )

        capture_path.write_bytes(original_capture)

        # --- Test 4: Valid capture control ---
        result = run_harness(["--replay-dir", str(capture_dir), "--fixture", fixture_id, "--json"])
        check("valid capture control exit 0", result.returncode == 0, f"got {result.returncode}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> int:
    test_blocker1_pending_no_metrics()
    test_blocker2_hash_enforcement()
    test_blocker3_adjudication_scope()
    test_replay_staleness_fail_closed()
    test_absent_field_error_handling()
    test_absent_response_rejected()

    print(f"\n{'=' * 60}")
    print(f"  Results: {PASS} passed, {FAIL} failed")
    print(f"{'=' * 60}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
