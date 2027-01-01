#!/usr/bin/env bash
# Regression tests for the release archive contract.
# Run from the repository root: bash tests/regression/archive-contract.sh
#
# The TEST_VERSION environment variable selects the version under test.
# It defaults to a non-0.1.0 version so the suite provably does not depend
# on a frozen version. CI sets TEST_VERSION from the run identifiers.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DIST="$(mktemp -d)"
trap 'rm -rf "$DIST"' EXIT

VERSION="${TEST_VERSION:-1.2.3}"
ARCHIVE_NAME="mistral-review-workflow_${VERSION}.tar.gz"

fail() { echo "FAIL: $1" >&2; exit 1; }
pass() { echo "PASS: $1"; }

echo "== Test version: ${VERSION} =="

echo "== Test 1: archive create produces correctly named file =="
python3 "$ROOT/tools/release.py" create --source "$ROOT" --version "$VERSION" --out "$DIST"
ARCHIVE="$DIST/$ARCHIVE_NAME"
[ -f "$ARCHIVE" ] || fail "archive not created"
pass "archive created at $ARCHIVE"

echo "== Test 2: external checksums.txt exists in sha256sum format =="
[ -f "$DIST/checksums.txt" ] || fail "checksums.txt not created"
# sha256sum format: <64 hex chars><space><space><filename>
grep -qE "^[0-9a-f]{64}  mistral-review-workflow_${VERSION//./\\.}\.tar\.gz$" "$DIST/checksums.txt" \
  || fail "checksums.txt is not in sha256sum format"
pass "checksums.txt in sha256sum format"

echo "== Test 3: checksums.txt digest matches the archive =="
EXPECTED=$(awk '{print $1}' "$DIST/checksums.txt")
ACTUAL=$(shasum -a 256 "$ARCHIVE" | awk '{print $1}')
[ "$EXPECTED" = "$ACTUAL" ] || fail "checksum mismatch: expected $EXPECTED, got $ACTUAL"
pass "checksum matches archive"

echo "== Test 4: archive verify passes =="
python3 "$ROOT/tools/release.py" verify --archive "$ARCHIVE" || fail "verify failed"
pass "archive verify OK"

echo "== Test 5: mistral.json at archive root =="
# List the archive once into a file: piping tar into grep -q makes GNU tar
# die on SIGPIPE (exit 2) when grep stops reading early, and pipefail turns
# that into a spurious failure on Linux (macOS bsdtar exits 0).
LISTING="$DIST/archive-contents.txt"
tar -tzf "$ARCHIVE" > "$LISTING"
grep -qx 'mistral.json' "$LISTING" || fail "mistral.json not at root"
pass "mistral.json at root"

echo "== Test 6: no wrapping directory =="
if grep -q '^mistral-review-workflow/' "$LISTING"; then
  fail "archive has wrapping directory"
fi
pass "no wrapping directory"

echo "== Test 7: no deployment block in mistral.json =="
# Extract mistral.json to a file before grepping: same SIGPIPE concern as
# listing the archive (see Test 5).
MANIFEST_EXTRACT="$DIST/mistral.json.extracted"
tar -xzf "$ARCHIVE" -O mistral.json > "$MANIFEST_EXTRACT"
if grep -q '"deployment"' "$MANIFEST_EXTRACT"; then
  fail "mistral.json contains deployment block"
fi
pass "no deployment block"

echo "== Test 8: no denied files in archive =="
DENIED=$(grep -E '(^|/)\.env$|(^|/)\.env\.[^/]*$|\.pem$|\.key$|(^|/)\.setup/|(^|/)node_modules/|(^|/)\.git/|(^|/)__pycache__/|\.pyc$|(^|/)\.venv/' "$LISTING" | grep -v '\.env\.example$' || true)
[ -z "$DENIED" ] || fail "denied files found: $DENIED"
pass "no denied files"

echo "== Test 9: no checksums.txt inside the archive (it is external) =="
if grep -qx 'checksums.txt' "$LISTING"; then
  fail "checksums.txt should be external, not inside the archive"
fi
pass "checksums.txt is external"

echo "== Test 10: worker source files present =="
EXTRACT="$DIST/extracted"
mkdir -p "$EXTRACT"
tar -xzf "$ARCHIVE" -C "$EXTRACT"
for f in \
  "apps/worker/src/worker/workflows/mistral_review/workflow.py" \
  "apps/worker/src/worker/workflows/mistral_review/activities.py" \
  "apps/worker/src/worker/workflows/mistral_review/filters.py" \
  "apps/worker/src/worker/workflows/mistral_review/github.py" \
  "apps/worker/src/worker/workflows/mistral_review/models.py" \
  "apps/worker/src/worker/workflows/mistral_review/review.py" \
  "apps/worker/src/worker/entrypoints/worker.py" \
  "packages/py/env/src/env/review.py" \
  "prompts/review.md" \
  "prompts/security.md" \
  "prompts/manifest.json" \
  "deploy/docker/Dockerfile.worker" \
  "mistral.json" \
  "pyproject.toml" \
  "package.json"
do
  [ -f "$EXTRACT/$f" ] || fail "missing file: $f"
done
pass "all worker source files present"

echo "== Test 11: env var names preserved in .env.example =="
for var in TRIGGER_EVENTS TRIGGER_ACTIONS ALLOWED_REPOSITORIES ALLOWED_TRIGGER_AUTHORS \
  TRIGGER_KEYWORD MISTRAL_MODEL MISTRAL_REASONING_EFFORT REVIEW_MODE \
  POST_INLINE_COMMENTS POST_SUMMARY GITHUB_APP_ID GITHUB_APP_PRIVATE_KEY \
  GITHUB_APP_BOT_LOGIN; do
  grep -q "$var" "$EXTRACT/.env.example" || fail "env var $var missing from .env.example"
done
pass "env var names preserved"

echo "== Test 12: version parsing rejects invalid versions =="
if python3 "$ROOT/tools/release.py" create --source "$ROOT" --version "invalid" --out "$DIST" 2>/dev/null; then
  fail "invalid version accepted"
fi
pass "invalid version rejected"

echo "== Test 13: archive create rejects missing mistral.json =="
EMPTY="$DIST/empty"
mkdir -p "$EMPTY"
echo "hello" > "$EMPTY/README.md"
if python3 "$ROOT/tools/release.py" create --source "$EMPTY" --version "$VERSION" --out "$DIST" 2>/dev/null; then
  fail "archive created without mistral.json"
fi
pass "missing mistral.json rejected"

echo "== Test 14: LICENSE at archive root when present in source =="
if [ -f "$ROOT/LICENSE" ]; then
  grep -qx 'LICENSE' "$LISTING" || fail "LICENSE present in source but missing from archive"
  tar -xzf "$ARCHIVE" -O LICENSE > "$DIST/LICENSE.extracted"
  grep -q 'Apache License' "$DIST/LICENSE.extracted" || fail "archive LICENSE is not Apache-2.0"
  grep -q 'Version 2\.0' "$DIST/LICENSE.extracted" || fail "archive LICENSE is not Apache-2.0"
  pass "LICENSE at archive root, Apache-2.0"
else
  pass "no LICENSE in source tree (presence check skipped)"
fi

echo "== Test 15: shared verification script accepts the archive =="
bash "$ROOT/tools/verify-archive.sh" \
  --archive "$ARCHIVE" \
  --checksums "$DIST/checksums.txt" \
  --source "$ROOT" \
  || fail "shared verification script rejected a valid archive"
pass "shared verification script accepts the archive"

echo "== Test 16: version is parameterizable (second, different version) =="
ALT_VERSION="9.8.7"
[ "$ALT_VERSION" = "$VERSION" ] && ALT_VERSION="2.3.4"
python3 "$ROOT/tools/release.py" create --source "$ROOT" --version "$ALT_VERSION" --out "$DIST"
[ -f "$DIST/mistral-review-workflow_${ALT_VERSION}.tar.gz" ] || fail "parameterized version archive not created"
grep -q "mistral-review-workflow_${ALT_VERSION//./\\.}\.tar\.gz" "$DIST/checksums.txt" \
  || fail "checksums.txt not updated for parameterized version"
pass "version parameterizable (tested with ${VERSION} and ${ALT_VERSION})"

echo "== Test 17: packaging script unit tests pass =="
(cd "$ROOT" && python3 -m unittest tools.test_release 2>&1) || fail "unit tests failed"
pass "unit tests pass"

echo "== Test 18: archive creation is byte-deterministic =="
DETERMINISTIC_A="$DIST/deterministic-a"
DETERMINISTIC_B="$DIST/deterministic-b"
python3 "$ROOT/tools/release.py" create --source "$ROOT" --version "$VERSION" --out "$DETERMINISTIC_A" >/dev/null
python3 "$ROOT/tools/release.py" create --source "$ROOT" --version "$VERSION" --out "$DETERMINISTIC_B" >/dev/null
cmp "$DETERMINISTIC_A/$ARCHIVE_NAME" "$DETERMINISTIC_B/$ARCHIVE_NAME" \
  || fail "identical source produced different archive bytes"
pass "archive bytes are deterministic"

echo "== Test 19: deployment-local custom prompts are refused =="
CUSTOM_SRC="$DIST/custom-source"
mkdir -p "$CUSTOM_SRC/prompts/custom"
printf '{"schemaVersion":4,"kind":"app","name":"example","modules":[]}\n' > "$CUSTOM_SRC/mistral.json"
cp "$ROOT/prompts/review.md" "$ROOT/prompts/security.md" "$ROOT/prompts/manifest.json" "$CUSTOM_SRC/prompts/"
printf '# Local override\n' > "$CUSTOM_SRC/prompts/custom/review.md"
if python3 "$ROOT/tools/release.py" create --source "$CUSTOM_SRC" --version "$VERSION" --out "$DIST/custom-out" 2>/dev/null; then
  fail "archive accepted a prompts/custom/ override"
fi
pass "prompts/custom/ source refused"

echo "== Test 20: exact-pin prerelease archive and checksums =="
RC_VERSION="0.3.0-rc.1"
RC_OUT="$DIST/prerelease"
python3 "$ROOT/tools/release.py" create --source "$ROOT" --version "$RC_VERSION" --out "$RC_OUT"
RC_ARCHIVE="$RC_OUT/mistral-review-workflow_${RC_VERSION}.tar.gz"
[ -f "$RC_ARCHIVE" ] || fail "prerelease archive not created"
grep -qE "^[0-9a-f]{64}  mistral-review-workflow_${RC_VERSION//./\\.}\.tar\.gz$" "$RC_OUT/checksums.txt" \
  || fail "prerelease checksums.txt has the wrong exact filename"
bash "$ROOT/tools/verify-archive.sh" \
  --archive "$RC_ARCHIVE" \
  --checksums "$RC_OUT/checksums.txt" \
  --source "$ROOT" \
  --require-license \
  || fail "shared verification rejected the prerelease archive"
pass "exact prerelease archive, checksums, and publication gates verified"

echo ""
echo "All regression tests passed (version ${VERSION})."
