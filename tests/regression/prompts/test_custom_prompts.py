#!/usr/bin/env python3
"""CLI contract tests for custom prompt paths; no network or live inference."""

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
sys.path.insert(0, str(HARNESS_DIR))

import harness  # noqa: E402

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


def run_harness(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HARNESS), *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def custom_text(label: str) -> str:
    return "# " + label + "\nMode {{REVIEW_MODE}}; bot {{BOT_NAME}}.\n"


def make_capture(fixture_id: str, prompt_path: Path, capture_dir: Path, provenance_type: str) -> Path:
    """Build a synthetic capture to exercise provenance gates, not quality."""
    fixture_path = FIXTURES_DIR / f"{fixture_id}.json"
    raw_fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    fixture = harness.load_fixture(fixture_path)
    fixture.prompt_override = prompt_path
    response = raw_fixture["recorded_output"]
    capture = {
        "format_version": 2,
        "fixture_id": fixture_id,
        "captured_at": "2026-12-31T00:00:00Z",
        "provenance": {
            "type": provenance_type,
            "requested_model": "mistral-5-flash",
            "returned_model": None,
            "prompt_sha256": {fixture.prompt_key: harness.compute_prompt_sha256(prompt_path)},
            "input_sha256": harness.compute_input_sha256(fixture),
            "adjudication_status": "adjudicated",
        },
        "response": response,
        "adjudication": {
            "status": "adjudicated",
            "adjudicated_at": "2026-12-31T00:00:00Z",
            "adjudicated_by": "synthetic-contract-test",
            "findings": [
                {
                    "index": index,
                    "controlled_kind": finding.get("adjudication", {}).get("controlled_kind"),
                }
                for index, finding in enumerate(response.get("findings", []))
            ],
        },
    }
    capture_dir.mkdir(parents=True, exist_ok=True)
    path = capture_dir / f"{fixture_id}.capture.json"
    path.write_text(json.dumps(capture, indent=2) + "\n", encoding="utf-8")
    return path


def test_recorded_custom_prompt_is_refused(tmp: Path) -> None:
    prompt = tmp / "general.md"
    prompt.write_text(custom_text("Custom general"), encoding="utf-8")
    result = run_harness(["--general-prompt", str(prompt), "--fixture", "general-null-dereference"])
    check("custom recorded scoring exits 2", result.returncode == 2, result.stderr)
    check("custom recorded scoring explains restriction", "recorded scores" in result.stderr)
    check("custom recorded scoring prints no PASS", "RESULT: PASS" not in result.stdout)


def test_invalid_custom_placeholder_has_line_error(tmp: Path) -> None:
    prompt = tmp / "invalid.md"
    prompt.write_text("first line\n{{ BOT_NAME }}\n", encoding="utf-8")
    result = run_harness(["--general-prompt", str(prompt), "--simulated", "--fixture", "general-null-dereference"])
    check("invalid custom template exits 2", result.returncode == 2, result.stderr)
    check("invalid custom template reports line 2", ":2:" in result.stderr, result.stderr)
    check("invalid custom template has no traceback", "Traceback" not in result.stderr)


def test_simulated_custom_capture_is_wiring_only(tmp: Path) -> None:
    prompt = tmp / "general.md"
    prompt.write_text(custom_text("Custom general"), encoding="utf-8")
    captures = tmp / "captures"
    result = run_harness(
        [
            "--general-prompt",
            str(prompt),
            "--simulated",
            "--capture-dir",
            str(captures),
            "--fixture",
            "general-null-dereference",
        ]
    )
    capture_path = captures / "general-null-dereference.capture.json"
    check("simulated custom run reaches capture path", capture_path.exists(), result.stderr)
    check("simulated custom run is labeled wiring only", "wiring evidence only" in result.stderr)
    check("pending simulated run is not a quality PASS", result.returncode == 2, result.stderr)
    if capture_path.exists():
        capture = json.loads(capture_path.read_text(encoding="utf-8"))
        check("simulated capture remains simulated", capture["provenance"]["type"] == "simulated")
        check(
            "simulated capture uses canonical mode key and custom hash",
            capture["provenance"]["prompt_sha256"].get("review.md") == harness.compute_prompt_sha256(prompt),
        )


def test_custom_compare_requires_measured_matching_hash(tmp: Path) -> None:
    prompt = tmp / "general.md"
    prompt.write_text(custom_text("Custom general"), encoding="utf-8")
    captures = tmp / "captures"
    capture_path = make_capture("general-null-dereference", prompt, captures, "simulated")
    baseline = tmp / "baseline.json"

    simulated = run_harness(
        [
            "--general-prompt",
            str(prompt),
            "--replay-dir",
            str(captures),
            "--compare",
            str(baseline),
            "--fixture",
            "general-null-dereference",
        ]
    )
    check("simulated capture cannot authorize custom compare", simulated.returncode == 2, simulated.stderr)
    check("custom compare requires measured provenance", "requires measured" in simulated.stderr)
    plain_replay = run_harness(
        [
            "--general-prompt",
            str(prompt),
            "--replay-dir",
            str(captures),
            "--fixture",
            "general-null-dereference",
        ]
    )
    check("simulated custom replay cannot produce a score", plain_replay.returncode == 2, plain_replay.stderr)
    check("custom replay requires measured provenance", "replay/comparison requires measured" in plain_replay.stderr)

    # This is a synthetic provenance fixture for gate testing only, not a live
    # capture and not evidence of custom-prompt review quality.
    capture = json.loads(capture_path.read_text(encoding="utf-8"))
    capture["provenance"]["type"] = "measured"
    capture_path.write_text(json.dumps(capture, indent=2) + "\n", encoding="utf-8")
    written = run_harness(
        [
            "--general-prompt",
            str(prompt),
            "--replay-dir",
            str(captures),
            "--write-baseline",
            str(baseline),
            "--fixture",
            "general-null-dereference",
        ]
    )
    check("matching measured hash can write a contract baseline", written.returncode == 0, written.stderr)
    compared = run_harness(
        [
            "--general-prompt",
            str(prompt),
            "--replay-dir",
            str(captures),
            "--compare",
            str(baseline),
            "--fixture",
            "general-null-dereference",
        ]
    )
    check("matching measured hash can compare", compared.returncode == 0, compared.stderr)

    prompt.write_text(prompt.read_text(encoding="utf-8") + "Changed after capture.\n", encoding="utf-8")
    stale = run_harness(
        [
            "--general-prompt",
            str(prompt),
            "--replay-dir",
            str(captures),
            "--compare",
            str(baseline),
            "--fixture",
            "general-null-dereference",
        ]
    )
    check("changed custom hash blocks compare", stale.returncode == 2, stale.stderr)
    check("changed custom hash reports divergence", "diverged" in stale.stderr)


def test_prompt_path_flags_are_independent(tmp: Path) -> None:
    general = tmp / "general.md"
    security = tmp / "security.md"
    general.write_text(custom_text("General only"), encoding="utf-8")
    security.write_text(custom_text("Security only"), encoding="utf-8")
    fixtures = harness.load_all_fixtures(general_prompt=general, security_prompt=security)
    for fixture in fixtures:
        expected = security if fixture.mode == "security" else general
        check(f"{fixture.id} uses its own mode path", fixture.prompt_path == expected)
        check(
            f"{fixture.id} keeps its canonical provenance key",
            fixture.prompt_key == ("security.md" if fixture.mode == "security" else "review.md"),
        )

    security.write_text("{{ BOT_NAME }}\n", encoding="utf-8")
    result = run_harness(["--security-prompt", str(security), "--simulated", "--fixture", "security-sql-injection"])
    check("security flag validates the security template", result.returncode == 2, result.stderr)
    check("security flag reports its template line", ":1:" in result.stderr, result.stderr)


def main() -> int:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        test_recorded_custom_prompt_is_refused(root)
        test_invalid_custom_placeholder_has_line_error(root)
        test_simulated_custom_capture_is_wiring_only(root)
        test_custom_compare_requires_measured_matching_hash(root)
        test_prompt_path_flags_are_independent(root)
    print(f"\nResults: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
