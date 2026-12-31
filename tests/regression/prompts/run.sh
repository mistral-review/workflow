#!/usr/bin/env bash
# Prompt regression harness entrypoint.
# Run from the repository root: bash tests/regression/prompts/run.sh
#
# Recorded mode (deterministic, no API cost -- this is what CI runs):
#   bash tests/regression/prompts/run.sh
#
# Validate diff coherence only:
#   bash tests/regression/prompts/run.sh --check-diffs
#
# Compare against the committed baseline (relative regressions only):
#   bash tests/regression/prompts/run.sh --compare tests/regression/prompts/baseline-report.json
#
# Compare with strict perfect-score requirement:
#   bash tests/regression/prompts/run.sh --compare tests/regression/prompts/baseline-report.json --strict
#
# Regenerate the baseline (after an intentional prompt change):
#   bash tests/regression/prompts/run.sh --write-baseline tests/regression/prompts/baseline-report.json
#
# Simulated mode (exercises the live code path with a simulated client, no API cost):
#   bash tests/regression/prompts/run.sh --simulated
#
# Live mode (optional, costs API credits, requires MISTRAL_API_KEY and maintainer authorisation):
#   bash tests/regression/prompts/run.sh --live
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT"

python3 tests/regression/prompts/harness.py "$@"
