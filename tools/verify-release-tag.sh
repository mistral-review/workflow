#!/usr/bin/env bash
# Verify a release tag before building a release from it.
#
# Usage (from a checkout of main with full history, e.g. actions/checkout
# with fetch-depth: 0, whose origin remote points at the real repository):
#   bash tools/verify-release-tag.sh <version>
#
# Checks:
#   - <version> is existing X.Y.Z or strict SemVer X.Y.Z-prerelease (no build metadata);
#   - the tag v<version> exists on the origin remote (the remote is the
#     source of truth, not local refs);
#   - the tag resolves to a commit that is an ancestor of origin/main, so
#     the release comes from main's history.
#
# The exact commit SHA the tag points to (annotated tags are dereferenced)
# is printed on stdout; all log lines go to stderr, so the caller can capture
# the SHA and check out that precise detached commit.
set -euo pipefail

fail() { echo "FAIL: $*" >&2; exit 1; }

VERSION="${1:-}"
# Full-string match: preserve existing stable acceptance and require strict
# SemVer for new prerelease suffixes. Build metadata is not a release pin.
STABLE_VERSION_CORE='[0-9]+\.[0-9]+\.[0-9]+'
VERSION_CORE='(0|[1-9][0-9]*)'
PRERELEASE_ID='(0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)'
VERSION_RE="^(${STABLE_VERSION_CORE}|${VERSION_CORE}\\.${VERSION_CORE}\\.${VERSION_CORE}-${PRERELEASE_ID}(\\.${PRERELEASE_ID})*)$"
[[ "$VERSION" =~ $VERSION_RE ]] \
  || fail "invalid version '$VERSION' (expected existing X.Y.Z or strict SemVer X.Y.Z-prerelease)"
TAG="v${VERSION}"

# The tag must exist on the remote.
if ! git ls-remote --exit-code origin "refs/tags/${TAG}" >/dev/null 2>&1; then
  fail "tag ${TAG} does not exist on origin; create and push it first"
fi
echo "tag ${TAG} exists on origin" >&2

# Fetch the tag and main with explicit refspecs in a single fetch: one
# remote, no repeated remote name, no ambiguous short ref names.
git fetch origin \
  "+refs/heads/main:refs/remotes/origin/main" \
  "+refs/tags/${TAG}:refs/tags/${TAG}" >&2

# Resolve the exact commit the tag points to, whether the tag is
# lightweight or annotated.
TAG_SHA="$(git rev-parse "refs/tags/${TAG}^{commit}")"
echo "tag ${TAG} resolves to commit ${TAG_SHA}" >&2

# The tagged commit must sit on main's history.
if ! git merge-base --is-ancestor "$TAG_SHA" refs/remotes/origin/main; then
  fail "tag ${TAG} does not point to a commit on main"
fi
echo "tag ${TAG} is an ancestor of origin/main" >&2

printf '%s\n' "$TAG_SHA"
