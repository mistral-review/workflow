#!/usr/bin/env bash
# Shared release-archive verification, used by both CI and the release
# workflow so the packaging contract is enforced in exactly one place.
#
# Usage (from the repository root):
#   bash tools/verify-archive.sh --archive dist/mistral-review-workflow_<version>.tar.gz \
#     [--checksums dist/checksums.txt] [--source .] [--require-license]
#
# Checks, all against an already-built archive:
#   - tools/release.py verify (manifest kind/deployment, denied files, path
#     safety, duplicate entries, digest against an adjacent checksums.txt);
#   - mistral.json at the archive root, no wrapping directory;
#   - no "deployment" block in mistral.json;
#   - no denied files (credentials, build artifacts, VCS directories);
#   - checksums.txt external to the archive, with a well-formed sha256sum
#     line for this exact archive name, and the digest actually verified;
#   - LICENSE: when the source tree carries one it must sit at the archive
#     root and be the Apache-2.0 text; --require-license makes an Apache-2.0
#     LICENSE mandatory (the release publication gate).
#
# Listings and extracts go to a mktemp directory, never next to the archive,
# so only the archive and checksums.txt remain in the output directory to
# upload as release assets.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

ARCHIVE=""
CHECKSUMS=""
SOURCE="$ROOT"
REQUIRE_LICENSE=0

fail() { echo "FAIL: $*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --archive) ARCHIVE="${2:?--archive needs a value}"; shift 2 ;;
    --checksums) CHECKSUMS="${2:?--checksums needs a value}"; shift 2 ;;
    --source) SOURCE="${2:?--source needs a value}"; shift 2 ;;
    --require-license) REQUIRE_LICENSE=1; shift ;;
    *) fail "unknown argument: $1" ;;
  esac
done

[ -n "$ARCHIVE" ] || fail "--archive is required"
[ -f "$ARCHIVE" ] || fail "archive not found: $ARCHIVE"

ARCHIVE_DIR="$(cd "$(dirname "$ARCHIVE")" && pwd)"
# Parameter expansion, not $(basename ...): command substitution strips
# trailing newlines, which would validate a different name than the real
# file's and let a newline-carrying name through.
ARCHIVE_NAME="${ARCHIVE##*/}"
CHECKSUMS="${CHECKSUMS:-$ARCHIVE_DIR/checksums.txt}"

# Derive the version from the archive name and validate it strictly.
case "$ARCHIVE_NAME" in
  mistral-review-workflow_*.tar.gz) ;;
  *) fail "unexpected archive name: $ARCHIVE_NAME" ;;
esac
VERSION="${ARCHIVE_NAME#mistral-review-workflow_}"
VERSION="${VERSION%.tar.gz}"
# Full-string match, as in verify-release-tag.sh: preserve existing stable
# acceptance and require strict SemVer for new prerelease suffixes.
STABLE_VERSION_CORE='[0-9]+\.[0-9]+\.[0-9]+'
VERSION_CORE='(0|[1-9][0-9]*)'
PRERELEASE_ID='(0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)'
VERSION_RE="^(${STABLE_VERSION_CORE}|${VERSION_CORE}\\.${VERSION_CORE}\\.${VERSION_CORE}-${PRERELEASE_ID}(\\.${PRERELEASE_ID})*)$"
[[ "$VERSION" =~ $VERSION_RE ]] \
  || fail "archive name does not carry existing X.Y.Z or strict SemVer X.Y.Z-prerelease: $ARCHIVE_NAME"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
LISTING="$WORK/archive-contents.txt"

echo "== Verifying $ARCHIVE_NAME (version $VERSION) =="

echo "== release.py verify: manifest, denied files, path safety =="
python3 "$ROOT/tools/release.py" verify --archive "$ARCHIVE"

# List the archive once into a file before any grep: piping tar into
# grep -q makes GNU tar die on SIGPIPE (exit 2) when grep stops reading
# early, and pipefail turns that into a spurious failure.
tar -tzf "$ARCHIVE" > "$LISTING"

grep -qx 'mistral.json' "$LISTING" || fail "mistral.json not at the archive root"
if grep -q '^mistral-review-workflow/' "$LISTING"; then
  fail "archive has a wrapping directory"
fi

tar -xzf "$ARCHIVE" -O mistral.json > "$WORK/mistral.json"
if grep -q '"deployment"' "$WORK/mistral.json"; then
  fail "mistral.json contains a deployment block"
fi

DENIED=$(grep -E '(^|/)\.env$|(^|/)\.env\.[^/]*$|\.pem$|\.key$|(^|/)\.setup/|(^|/)node_modules/|(^|/)\.git/|(^|/)__pycache__/|\.pyc$|(^|/)\.venv/' "$LISTING" | grep -v '\.env\.example$' || true)
[ -z "$DENIED" ] || fail "denied files in archive: $DENIED"
echo "archive content controls OK"

echo "== checksums.txt: external, well-formed, digest verified =="
[ -f "$CHECKSUMS" ] || fail "checksums.txt not found: $CHECKSUMS"
grep -qE "^[0-9a-f]{64}  mistral-review-workflow_${VERSION//./\\.}\.tar\.gz$" "$CHECKSUMS" \
  || fail "checksums.txt has no well-formed sha256sum line for $ARCHIVE_NAME"
if grep -qx 'checksums.txt' "$LISTING"; then
  fail "checksums.txt must be external, not inside the archive"
fi

# Really verify the digest. When checksums.txt sits next to the archive
# (the release contract layout), run the standard tool so the relative
# filename in the file resolves; otherwise compare digests directly.
CHECKSUMS_DIR="$(cd "$(dirname "$CHECKSUMS")" && pwd)"
if [ "$CHECKSUMS_DIR" = "$ARCHIVE_DIR" ]; then
  if command -v sha256sum >/dev/null 2>&1; then
    (cd "$ARCHIVE_DIR" && sha256sum -c "$(basename "$CHECKSUMS")") \
      || fail "sha256sum -c rejected $ARCHIVE_NAME"
  else
    (cd "$ARCHIVE_DIR" && shasum -a 256 -c "$(basename "$CHECKSUMS")") \
      || fail "shasum -c rejected $ARCHIVE_NAME"
  fi
else
  EXPECTED=$(awk '{print $1; exit}' "$CHECKSUMS")
  if command -v sha256sum >/dev/null 2>&1; then
    ACTUAL=$(sha256sum "$ARCHIVE" | awk '{print $1}')
  else
    ACTUAL=$(shasum -a 256 "$ARCHIVE" | awk '{print $1}')
  fi
  [ "$EXPECTED" = "$ACTUAL" ] \
    || fail "SHA256 mismatch for $ARCHIVE_NAME: expected $EXPECTED, got $ACTUAL"
  echo "SHA256 digest verified: $ACTUAL"
fi

echo "== LICENSE: at the archive root when present, Apache-2.0 =="
LICENSE_IN_ARCHIVE=0
if grep -qx 'LICENSE' "$LISTING"; then
  LICENSE_IN_ARCHIVE=1
  tar -xzf "$ARCHIVE" -O LICENSE > "$WORK/LICENSE"
  if ! grep -q 'Apache License' "$WORK/LICENSE" || ! grep -q 'Version 2\.0' "$WORK/LICENSE"; then
    fail "LICENSE in the archive is not the Apache-2.0 text"
  fi
  echo "LICENSE at the archive root is Apache-2.0"
fi
if [ -f "$SOURCE/LICENSE" ] && [ "$LICENSE_IN_ARCHIVE" -eq 0 ]; then
  fail "LICENSE exists in the source tree but is missing from the archive"
fi
if [ "$REQUIRE_LICENSE" -eq 1 ] && [ "$LICENSE_IN_ARCHIVE" -eq 0 ]; then
  fail "publication requires an Apache-2.0 LICENSE at the archive root"
fi

echo "OK: $ARCHIVE_NAME satisfies the release archive contract"
