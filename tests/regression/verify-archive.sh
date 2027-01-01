#!/usr/bin/env bash
# Tests for tools/verify-archive.sh, the shared release-archive verifier used
# by CI and the release workflow.
#
# Every scenario builds throwaway source trees and archives under a mktemp
# directory. The real repository is only read (tools/release.py), never
# modified. Run from the repository root:
#   bash tests/regression/verify-archive.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VERIFY="$ROOT/tools/verify-archive.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

fail() { echo "FAIL: $1" >&2; exit 1; }
pass() { echo "PASS: $1"; }

APACHE_LICENSE='Apache License
Version 2.0, January 2004
http://www.apache.org/licenses/

TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION'

MIT_LICENSE='MIT License

Copyright (c) example

Permission is hereby granted, free of charge, to any person obtaining a copy'

# digest <file>: SHA256 hex, portable across GNU coreutils and macOS.
digest() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    shasum -a 256 "$1" | awk '{print $1}'
  fi
}

# build_source <dir> [license-text]: minimal valid source tree.
build_source() {
  local src="$1" license="${2:-}"
  mkdir -p "$src/apps/worker/src/worker" "$src/prompts"
  cat > "$src/mistral.json" <<'JSON'
{"schemaVersion": 4, "kind": "app", "name": "example-app", "modules": []}
JSON
  echo "# Example" > "$src/README.md"
  echo "# worker placeholder" > "$src/apps/worker/src/worker/workflow.py"
  echo "# Review" > "$src/prompts/review.md"
  echo "# Security" > "$src/prompts/security.md"
  cat > "$src/prompts/manifest.json" <<'JSON'
{"schemaVersion":1,"maxChars":100000,"modes":{"general":{"default":"prompts/review.md","override":"prompts/custom/review.md","placeholders":["REVIEW_MODE","BOT_NAME"]},"security":{"default":"prompts/security.md","override":"prompts/custom/security.md","placeholders":["REVIEW_MODE","BOT_NAME"]}}}
JSON
  if [ -n "$license" ]; then
    printf '%s\n' "$license" > "$src/LICENSE"
  fi
}

# build_archive <src> <out> <version>: archive via the real packaging script.
build_archive() {
  python3 "$ROOT/tools/release.py" create --source "$1" --version "$3" --out "$2" >/dev/null
}

# retar <archive> <staging-dir> <entries...>: rebuild an archive from a
# staging directory with an explicit entry list (no ./ prefixes).
retar() {
  local archive="$1" staging="$2"
  shift 2
  (cd "$staging" && tar -czf "$archive" "$@")
}

# refresh_checksums <out-dir> <version>: rewrite checksums.txt so it matches
# the current archive bytes (used so a scenario fails on the rule under test,
# not on a stale digest).
refresh_checksums() {
  local out="$1" version="$2"
  printf '%s  %s\n' "$(digest "$out/mistral-review-workflow_$version.tar.gz")" \
    "mistral-review-workflow_$version.tar.gz" > "$out/checksums.txt"
}

RC=0
run_verify() {
  set +e
  bash "$VERIFY" "$@" >"$WORK/last.log" 2>&1
  RC=$?
  set -e
}

expect_ok() {
  local desc="$1"
  shift
  run_verify "$@"
  if [ "$RC" -ne 0 ]; then
    cat "$WORK/last.log" >&2
    fail "expected success: $desc"
  fi
  pass "$desc"
}

expect_fail() {
  local desc="$1"
  shift
  run_verify "$@"
  if [ "$RC" -eq 0 ]; then
    cat "$WORK/last.log" >&2
    fail "expected failure but verification succeeded: $desc"
  fi
  pass "rejected: $desc"
}

echo "== Scenario 1: valid archive with Apache-2.0 LICENSE passes, multi-version =="
for VERSION in 1.2.3 0.0.42 10.20.30 01.1.0 0.3.0-rc.1 1.0.0-alpha.1; do
  SRC="$WORK/src-$VERSION"
  OUT="$WORK/out-$VERSION"
  build_source "$SRC" "$APACHE_LICENSE"
  build_archive "$SRC" "$OUT" "$VERSION"
  ARCHIVE="$OUT/mistral-review-workflow_$VERSION.tar.gz"
  expect_ok "valid archive $VERSION accepted" \
    --archive "$ARCHIVE" --checksums "$OUT/checksums.txt" --source "$SRC"
  expect_ok "valid archive $VERSION accepted with --require-license" \
    --archive "$ARCHIVE" --checksums "$OUT/checksums.txt" --source "$SRC" --require-license
done

echo "== Scenario 2: archive without any LICENSE =="
SRC="$WORK/src-nolicense"
OUT="$WORK/out-nolicense"
build_source "$SRC"
build_archive "$SRC" "$OUT" 2.0.0
ARCHIVE="$OUT/mistral-review-workflow_2.0.0.tar.gz"
expect_ok "no LICENSE: accepted without --require-license" \
  --archive "$ARCHIVE" --checksums "$OUT/checksums.txt" --source "$SRC"
expect_fail "no LICENSE: rejected with --require-license" \
  --archive "$ARCHIVE" --checksums "$OUT/checksums.txt" --source "$SRC" --require-license

echo "== Scenario 3: LICENSE in source but missing from the archive =="
SRC_WITH="$WORK/src-with-license"
build_source "$SRC_WITH" "$APACHE_LICENSE"
expect_fail "LICENSE present in source but absent from archive" \
  --archive "$ARCHIVE" --checksums "$OUT/checksums.txt" --source "$SRC_WITH"

echo "== Scenario 4: non-Apache-2.0 LICENSE in the archive =="
SRC="$WORK/src-mit"
OUT="$WORK/out-mit"
build_source "$SRC" "$MIT_LICENSE"
build_archive "$SRC" "$OUT" 3.0.0
ARCHIVE="$OUT/mistral-review-workflow_3.0.0.tar.gz"
expect_fail "MIT LICENSE rejected" \
  --archive "$ARCHIVE" --checksums "$OUT/checksums.txt" --source "$SRC"
expect_fail "MIT LICENSE rejected with --require-license" \
  --archive "$ARCHIVE" --checksums "$OUT/checksums.txt" --source "$SRC" --require-license

echo "== Scenario 5: tampered checksums.txt digest =="
SRC="$WORK/src-tamper"
OUT="$WORK/out-tamper"
build_source "$SRC" "$APACHE_LICENSE"
build_archive "$SRC" "$OUT" 4.0.0
ARCHIVE="$OUT/mistral-review-workflow_4.0.0.tar.gz"
printf '%s  %s\n' "0000000000000000000000000000000000000000000000000000000000000000" \
  "mistral-review-workflow_4.0.0.tar.gz" > "$OUT/checksums.txt"
expect_fail "wrong digest rejected" \
  --archive "$ARCHIVE" --checksums "$OUT/checksums.txt" --source "$SRC"

echo "== Scenario 6: checksums.txt inside the archive =="
SRC="$WORK/src-inside"
OUT="$WORK/out-inside"
build_source "$SRC" "$APACHE_LICENSE"
build_archive "$SRC" "$OUT" 5.0.0
ARCHIVE="$OUT/mistral-review-workflow_5.0.0.tar.gz"
STAGING="$WORK/inside-staging"
mkdir -p "$STAGING"
tar -xzf "$ARCHIVE" -C "$STAGING"
cp "$OUT/checksums.txt" "$STAGING/checksums.txt"
retar "$ARCHIVE" "$STAGING" mistral.json README.md LICENSE apps prompts checksums.txt
refresh_checksums "$OUT" 5.0.0
expect_fail "checksums.txt inside the archive rejected" \
  --archive "$ARCHIVE" --checksums "$OUT/checksums.txt" --source "$SRC"

echo "== Scenario 7: wrapping directory =="
SRC="$WORK/src-wrap"
OUT="$WORK/out-wrap"
build_source "$SRC" "$APACHE_LICENSE"
build_archive "$SRC" "$OUT" 6.0.0
ARCHIVE="$OUT/mistral-review-workflow_6.0.0.tar.gz"
STAGING="$WORK/wrap-staging"
mkdir -p "$STAGING/mistral-review-workflow"
tar -xzf "$ARCHIVE" -C "$STAGING/mistral-review-workflow"
retar "$ARCHIVE" "$STAGING" mistral-review-workflow
refresh_checksums "$OUT" 6.0.0
expect_fail "wrapping directory rejected" \
  --archive "$ARCHIVE" --checksums "$OUT/checksums.txt" --source "$SRC"

echo "== Scenario 8: deployment block in mistral.json =="
SRC="$WORK/src-deploy"
OUT="$WORK/out-deploy"
build_source "$SRC" "$APACHE_LICENSE"
cat > "$SRC/mistral.json" <<'JSON'
{"schemaVersion": 4, "kind": "app", "name": "example-app", "deployment": {"workspaceId": "x"}, "modules": []}
JSON
mkdir -p "$OUT"
# release.py create refuses this manifest, so craft the archive directly.
retar "$OUT/mistral-review-workflow_7.0.0.tar.gz" "$SRC" mistral.json README.md LICENSE apps prompts
refresh_checksums "$OUT" 7.0.0
expect_fail "deployment block rejected" \
  --archive "$OUT/mistral-review-workflow_7.0.0.tar.gz" --checksums "$OUT/checksums.txt" --source "$SRC"

echo "== Scenario 9: denied file in the archive =="
SRC="$WORK/src-denied"
OUT="$WORK/out-denied"
build_source "$SRC" "$APACHE_LICENSE"
echo "SECRET=value" > "$SRC/.env"
mkdir -p "$OUT"
retar "$OUT/mistral-review-workflow_8.0.0.tar.gz" "$SRC" mistral.json README.md LICENSE apps prompts .env
refresh_checksums "$OUT" 8.0.0
expect_fail "denied .env file rejected" \
  --archive "$OUT/mistral-review-workflow_8.0.0.tar.gz" --checksums "$OUT/checksums.txt" --source "$SRC"

echo "== Scenario 10: malformed invocations =="
cp "$OUT/mistral-review-workflow_8.0.0.tar.gz" "$WORK/mistral-review-workflow_8.0.tar.gz"
expect_fail "archive name without strict SemVer rejected" \
  --archive "$WORK/mistral-review-workflow_8.0.tar.gz" --source "$SRC"
for VERSION in 08.0.0-rc.1 8.0.0-01 8.0.0-alpha..1 8.0.0+build 8.0.0-rc.1+build; do
  cp "$OUT/mistral-review-workflow_8.0.0.tar.gz" "$WORK/mistral-review-workflow_$VERSION.tar.gz"
  expect_fail "malformed version $VERSION rejected" \
    --archive "$WORK/mistral-review-workflow_$VERSION.tar.gz" --source "$SRC"
done
expect_fail "missing archive file rejected" \
  --archive "$WORK/does-not-exist.tar.gz" --source "$SRC"
expect_fail "unknown argument rejected" --bogus

echo "== Scenario 11: newline-carrying archive names =="
SRC="$WORK/src-newline"
OUT="$WORK/out-newline"
build_source "$SRC" "$APACHE_LICENSE"
build_archive "$SRC" "$OUT" 11.0.0
ARCHIVE="$OUT/mistral-review-workflow_11.0.0.tar.gz"
# A grep on a here-string accepted any one valid line of a multiline
# version, and $(basename ...) stripped a trailing newline from the name;
# the full-string [[ =~ ]] match on the unmodified name must reject them all.
for NAME in \
  $'mistral-review-workflow_11.0.0\n9.9.9.tar.gz' \
  $'mistral-review-workflow_11.0.0\n.tar.gz' \
  $'mistral-review-workflow_11.0.0.tar.gz\n' \
  $'mistral-review-workflow_11.0.0.tar.gz\n\n'
do
  cp "$ARCHIVE" "$WORK/$NAME"
  expect_fail "newline-carrying archive name rejected" \
    --archive "$WORK/$NAME" --source "$SRC"
done
expect_ok "normal version still accepted" \
  --archive "$ARCHIVE" --checksums "$OUT/checksums.txt" --source "$SRC"

echo ""
echo "All verify-archive.sh scenarios passed."
