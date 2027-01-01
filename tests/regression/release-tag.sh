#!/usr/bin/env bash
# Scenario tests for tools/verify-release-tag.sh, the shared release-tag
# verifier used by the release workflow.
#
# Every scenario builds its own throwaway bare remote and clone under a
# mktemp directory. The real repository and its refs are never touched: no
# fetch, tag, or push here targets it. Run from the repository root:
#   bash tests/regression/release-tag.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT="$ROOT/tools/verify-release-tag.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# Commit identity for the throwaway repositories only (environment, not
# git config, so nothing global is modified).
export GIT_AUTHOR_NAME="Release Test" GIT_AUTHOR_EMAIL="release-test@example.com"
export GIT_COMMITTER_NAME="Release Test" GIT_COMMITTER_EMAIL="release-test@example.com"

fail() { echo "FAIL: $1" >&2; exit 1; }
pass() { echo "PASS: $1"; }

REMOTE=""
SEED=""
CLONE=""
FIRST_SHA=""
TIP_SHA=""

# new_remote <name>: bare remote seeded with a main branch of two commits.
# Sets REMOTE, SEED, FIRST_SHA, TIP_SHA.
new_remote() {
  local name="$1"
  REMOTE="$WORK/$name-remote.git"
  SEED="$WORK/$name-seed"
  git init --bare -b main "$REMOTE" >/dev/null
  git init -b main "$SEED" >/dev/null
  (cd "$SEED" && echo one > file.txt && git add file.txt && git commit -q -m one)
  (cd "$SEED" && echo two > file.txt && git add file.txt && git commit -q -m two)
  FIRST_SHA="$(cd "$SEED" && git rev-parse HEAD~1)"
  TIP_SHA="$(cd "$SEED" && git rev-parse HEAD)"
  (cd "$SEED" && git remote add origin "$REMOTE" && git push -q origin main)
}

# clone_repo <name>: clone the current remote; sets CLONE.
clone_repo() {
  CLONE="$WORK/$1-clone"
  git clone -q "$REMOTE" "$CLONE"
}

RC=0
OUT=""
run_script() {
  set +e
  OUT="$(cd "$CLONE" && bash "$SCRIPT" "$1" 2>"$WORK/stderr.log")"
  RC=$?
  set -e
}

expect_sha() {
  local desc="$1" version="$2" expected="$3"
  run_script "$version"
  if [ "$RC" -ne 0 ]; then
    cat "$WORK/stderr.log" >&2
    fail "expected success: $desc"
  fi
  [ "$OUT" = "$expected" ] || fail "$desc: expected SHA $expected, got $OUT"
  pass "$desc"
}

expect_fail() {
  local desc="$1" version="$2"
  run_script "$version"
  if [ "$RC" -eq 0 ]; then
    fail "expected failure but succeeded: $desc (output: $OUT)"
  fi
  pass "rejected: $desc"
}

echo "== Scenario 1: lightweight tag on the main tip =="
new_remote tip
(cd "$SEED" && git tag v1.0.0 && git push -q origin v1.0.0)
clone_repo tip
expect_sha "lightweight tag on main tip resolves to the tip commit" 1.0.0 "$TIP_SHA"

echo "== Scenario 2: lightweight tag on an older commit of main =="
new_remote older
(cd "$SEED" && git tag v1.2.3 "$FIRST_SHA" && git push -q origin v1.2.3)
clone_repo older
expect_sha "tag on an ancestor commit resolves to that exact commit" 1.2.3 "$FIRST_SHA"

echo "== Scenario 3: annotated tag on main =="
new_remote annotated
(cd "$SEED" && git tag -a v2.0.0 -m "release 2.0.0" && git push -q origin v2.0.0)
clone_repo annotated
TAG_OBJECT_SHA="$(cd "$CLONE" && git rev-parse refs/tags/v2.0.0)"
[ "$TAG_OBJECT_SHA" != "$TIP_SHA" ] || fail "annotated tag object SHA should differ from the commit SHA"
expect_sha "annotated tag dereferences to the commit, not the tag object" 2.0.0 "$TIP_SHA"

echo "== Scenario 4: tag pointing outside main's history =="
new_remote side
(cd "$SEED" && git checkout -q -b feature && echo side > side.txt \
  && git add side.txt && git commit -q -m side && git tag v3.0.0 \
  && git push -q origin v3.0.0 && git checkout -q main)
clone_repo side
expect_fail "tag on a side branch is rejected" 3.0.0

echo "== Scenario 5: tag missing from the remote =="
new_remote missing
clone_repo missing
expect_fail "tag absent from the remote is rejected" 9.9.9

echo "== Scenario 6: tag that exists only locally =="
new_remote localonly
clone_repo localonly
(cd "$CLONE" && git tag v4.0.0)
expect_fail "local-only tag is rejected (the remote is the source of truth)" 4.0.0

echo "== Scenario 7: invalid version strings =="
new_remote invalid
clone_repo invalid
for VERSION in \
  "" "1.0" "1.0.0.0" "v1.0.0" "1.0.x" "1.0.0 " "1.0.0;rm -rf /" \
  "01.1.0-rc.1" "1.0.0-01" "1.0.0-alpha..1" "1.0.0+build" "1.0.0-rc.1+build"
do
  expect_fail "invalid version '$VERSION' rejected" "$VERSION"
done
# Multiline values: a grep on a here-string accepted any one valid line
# among several; the full-string [[ =~ ]] match must reject them all.
for VERSION in $'1.0.0\n9.9.9' $'junk\n1.0.0' $'1.0.0\n'; do
  expect_fail "multiline version rejected" "$VERSION"
done

echo "== Scenario 8: main moved ahead after tagging =="
new_remote moved
(cd "$SEED" && git tag v5.0.0 && git push -q origin v5.0.0)
(cd "$SEED" && echo three > file.txt && git add file.txt \
  && git commit -q -m three && git push -q origin main)
clone_repo moved
expect_sha "tag stays valid when main has moved ahead" 5.0.0 "$TIP_SHA"

echo "== Scenario 9: exact-pin prerelease tags =="
new_remote prerelease
(cd "$SEED" && git tag v0.3.0-rc.1 && git push -q origin v0.3.0-rc.1)
clone_repo prerelease
expect_sha "lightweight prerelease tag resolves to the exact main commit" 0.3.0-rc.1 "$TIP_SHA"
(cd "$SEED" && git tag -a v1.0.0-alpha.1 -m "prerelease 1.0.0-alpha.1" && git push -q origin v1.0.0-alpha.1)
expect_sha "annotated prerelease tag dereferences to the exact main commit" 1.0.0-alpha.1 "$TIP_SHA"

echo ""
echo "All verify-release-tag.sh scenarios passed."
