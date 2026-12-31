#!/usr/bin/env bash
# Prompt regression harness entrypoint.
# Run from the repository root: bash tests/regression/prompts/run.sh
#
#(recorded mode, deterministic, no API cost -- this is what CI runs)
#   bash tests/regression/prompts/run.sh
#
# Compare against the committed baseline:
#   bash tests/regression/prompts/run.sh --compare tests/regression/prompts/baseline-report.json
#
# Regenerate the baseline (after an intentional prompt change):
#   bash tests/regression/prompts/run.sh --write-baseline tests/regression/prompts/baseline-report.json
#
# Live mode (optional, costs API credits, requires MISTRAL_API_KEY):
#   bash tests/regression/prompts/run.sh --live
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT"

python3 tests/regression/prompts/harness.py "$@"
