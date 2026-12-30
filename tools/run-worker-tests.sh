#!/usr/bin/env bash
# Shared worker test entrypoint. CI and the release workflow both run the
# worker suite through this script so the two pipelines execute exactly the
# same tests and cannot drift apart.
#
# Requires uv on PATH (CI sets it up with the pinned astral-sh/setup-uv
# action before calling this script). Run from anywhere; the script cds to
# the repository root itself.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

command -v uv >/dev/null 2>&1 || {
  echo "uv is required on PATH (set it up with astral-sh/setup-uv)" >&2
  exit 1
}

uv python install 3.14
bash tools/uv.sh sync --all-packages --frozen

env RUN_PG_CONTRACT= MISTRAL_SECRETS_ENABLED=false MISTRAL_SDK_TELEMETRY=false TEMPORAL_PAYLOAD_ENCRYPTION=null \
  bash tools/uv.sh run --no-sync pytest -o asyncio_mode=auto \
  apps/worker/tests packages/py/env/tests packages/py/utils/tests
