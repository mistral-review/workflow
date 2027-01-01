#!/usr/bin/env python3
"""Build and verify Mistral Review release archives (Python stdlib only).

Release contract (mirrors the consumer in the sibling CLI repository,
``cli/internal/release/release.go``):

- Archive asset: ``mistral-review-workflow_<version>.tar.gz``
  - ``mistral.json`` sits at the archive root (no wrapping directory).
  - ``mistral.json`` has ``"kind": "app"`` and no ``deployment`` block.
  - ``prompts/review.md``, ``prompts/security.md`` and ``prompts/manifest.json``
    are required and validated; ``prompts/custom/`` is always refused.
  - Entries and gzip metadata are deterministic for identical source bytes.
- Checksums asset: ``checksums.txt``, external to the archive, in
  ``sha256sum`` format::

      <sha256-of-archive>  mistral-review-workflow_<version>.tar.gz

- Version: existing ASCII ``X.Y.Z`` acceptance is preserved unchanged. New
  ``X.Y.Z-prerelease`` forms require a strict SemVer core and identifiers,
  validated with an ASCII full-string match. Numeric prerelease cores and
  numeric prerelease identifiers refuse leading zeroes; empty identifiers,
  Unicode digits, embedded/trailing newlines, and all build metadata (``+...``)
  are refused. Prereleases are exact pins only.

Only whitelisted runtime files are archived. Credential-like files and
secret material are refused. Usage::

    python3 tools/release.py create --version 0.1.0
    python3 tools/release.py create --version 0.3.0-rc.1
    python3 tools/release.py verify --archive dist/mistral-review-workflow_0.1.0.tar.gz
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib
import io
import json
import re
import sys
import tarfile
from pathlib import Path, PurePosixPath

# Existing stable acceptance is preserved verbatim. New prerelease suffixes
# use strict ASCII SemVer core and identifiers, validated with fullmatch():
# ``\d`` would accept Unicode digits and ``$`` can match before a newline.
# Build metadata is outside the exact-pin contract.
_STABLE_VERSION_CORE = r"[0-9]+\.[0-9]+\.[0-9]+"
_VERSION_CORE = r"(0|[1-9][0-9]*)"
_PRERELEASE_ID = r"(0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
VERSION_PATTERN = re.compile(
    rf"({_STABLE_VERSION_CORE}|"
    rf"{_VERSION_CORE}\.{_VERSION_CORE}\.{_VERSION_CORE}-{_PRERELEASE_ID}(\.{_PRERELEASE_ID})*)"
)
ASSET_PREFIX = "mistral-review-workflow_"
CHECKSUMS_FILE = "checksums.txt"
MANIFEST_FILE = "mistral.json"
PROMPT_MANIFEST_FILE = "prompts/manifest.json"
PROMPT_DEFAULT_FILES = frozenset({"prompts/review.md", "prompts/security.md"})
REQUIRED_PROMPT_FILES = frozenset({PROMPT_MANIFEST_FILE, *PROMPT_DEFAULT_FILES})
CUSTOM_PROMPT_PREFIX = "prompts/custom/"

# --- Whitelist: the only paths that may enter the archive -------------------

WHITELIST_FILES = frozenset(
    {
        "mistral.json",
        "README.md",
        "AGENTS.md",
        "LICENSE",
        "NOTICE",
        "package.json",
        "pyproject.toml",
        "uv.lock",
        "bun.lock",
        "nx.json",
        "bunfig.toml",
        ".env.example",
        ".gitignore",
        ".gitattributes",
        ".dockerignore",
    }
)

WHITELIST_DIRS = (
    "apps/worker/",
    "packages/py/",
    "prompts/",
    "deploy/",
    "tools/",
    "docs/",
)

# Basenames that must never be archived (credential material). ".env.example"
# is allowed: it holds variable names only, no values.
DENIED_BASENAMES = frozenset(
    {
        ".env",
        "id_rsa",
        "id_ed25519",
    }
)

# File suffixes that indicate credential material, refused at any depth.
DENIED_SUFFIXES = (".pem", ".key", ".p12", ".pfx")

# Build artifacts and VCS/dependency directories: silently skipped, not a
# security violation.
SKIPPED_SUFFIXES = (".pyc", ".pyo")
SKIPPED_DIRS = frozenset(
    {
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "node_modules",
        ".nx",
        ".git",
        ".setup",
        "dist",
    }
)

# Content patterns that indicate secret material. Applied to every archived
# file's text content.
SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"-----BEGIN RSA PRIVATE KEY-----"),
    re.compile(r"-----BEGIN OPENSSH PRIVATE KEY-----"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
)

# Files exempt from content scanning: they define the detection patterns
# themselves and contain them as string literals.
SKIP_CONTENT_SCAN = frozenset(
    {
        "tools/release.py",
        "tools/test_release.py",
        "apps/worker/src/worker/prompts.py",
    }
)


class ReleaseError(Exception):
    """A contract violation that must abort the release."""


def _prompt_contract():
    """Import the stdlib-only shared prompt contract from the app source."""
    worker_src = Path(__file__).resolve().parents[1] / "apps" / "worker" / "src"
    if str(worker_src) not in sys.path:
        sys.path.insert(0, str(worker_src))
    try:
        return importlib.import_module("worker.prompts")
    except ImportError:
        raise ReleaseError("shared prompt contract module is unavailable") from None


def _validate_source_prompts(source: Path) -> None:
    contract = _prompt_contract()
    try:
        manifest = contract.load_manifest(source)
        for mode in ("general", "security"):
            relative = manifest.modes[mode].default
            contract.read_prompt_file(
                source / relative,
                mode=mode,
                manifest=manifest,
                origin="built-in",
                display_path=relative,
            )
    except contract.PromptContractError as error:
        raise ReleaseError(str(error)) from None


def _validate_archive_prompts(entries: dict[str, bytes]) -> None:
    contract = _prompt_contract()
    try:
        manifest = contract.parse_manifest(entries[PROMPT_MANIFEST_FILE], source=PROMPT_MANIFEST_FILE)
        for mode in ("general", "security"):
            relative = manifest.modes[mode].default
            contract.validate_template_bytes(
                entries[relative],
                path=relative,
                mode=mode,
                manifest=manifest,
            )
    except contract.PromptContractError as error:
        raise ReleaseError(str(error)) from None


def _validate_version(version: str) -> str:
    if not VERSION_PATTERN.fullmatch(version):
        raise ReleaseError(
            f"invalid version {version!r} (expected existing X.Y.Z or strict SemVer "
            "X.Y.Z-prerelease; build metadata is refused)"
        )
    return version


def _is_prerelease(version: str) -> bool:
    """Return whether a validated version carries a prerelease suffix."""
    return "-" in _validate_version(version)


def _asset_name(version: str) -> str:
    return f"{ASSET_PREFIX}{version}.tar.gz"


def _is_whitelisted(rel: PurePosixPath) -> bool:
    name = rel.as_posix()
    if name in WHITELIST_FILES:
        return True
    return any(name.startswith(prefix) for prefix in WHITELIST_DIRS)


def _is_custom_prompt_path(rel: PurePosixPath) -> bool:
    name = rel.as_posix()
    return name == CUSTOM_PROMPT_PREFIX.rstrip("/") or name.startswith(CUSTOM_PROMPT_PREFIX)


def _is_skipped(rel: PurePosixPath) -> bool:
    """Build artifacts and dependency directories: silently excluded."""
    if rel.name.endswith(SKIPPED_SUFFIXES):
        return True
    return any(part in SKIPPED_DIRS for part in rel.parts)


def _is_denied(rel: PurePosixPath) -> bool:
    """Credential material: a hard error when found inside the whitelist."""
    base = rel.name
    lower = base.lower()
    if lower == ".env.example":
        return False
    if lower in DENIED_BASENAMES:
        return True
    if lower.startswith(".env."):
        return True
    return lower.endswith(DENIED_SUFFIXES)


def collect_files(source: Path) -> list[PurePosixPath]:
    """Return the sorted whitelist of archivable files under *source*.

    Symlinks inside whitelisted paths are refused before any content is
    read: a symlink could point outside the source tree or to credential
    material, and ``is_file()`` follows it transparently.
    """
    source = source.resolve()
    collected: list[PurePosixPath] = []
    for path in sorted(source.rglob("*")):
        rel = PurePosixPath(path.relative_to(source).as_posix())
        if _is_custom_prompt_path(rel):
            raise ReleaseError("prompts/custom/ overrides are deployment-local and must not be archived")
        if path.is_symlink():
            if _is_whitelisted(rel) and not _is_skipped(rel):
                raise ReleaseError(f"symlink inside whitelist: {rel}")
            continue
        if not path.is_file():
            continue
        if not _is_whitelisted(rel):
            continue
        if _is_skipped(rel):
            continue
        if _is_denied(rel):
            raise ReleaseError(f"denied file inside whitelist: {rel}")
        collected.append(rel)
    names = {rel.as_posix() for rel in collected}
    required = {MANIFEST_FILE, *REQUIRED_PROMPT_FILES}
    missing = sorted(required - names)
    if missing:
        raise ReleaseError(f"required runtime file(s) missing: {', '.join(missing)}")
    return collected


def _scan_content(rel: PurePosixPath, data: bytes) -> None:
    if rel.as_posix() in SKIP_CONTENT_SCAN:
        return
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ReleaseError(f"non-UTF-8 file in archive: {rel}") from None
    for pattern in SECRET_PATTERNS:
        if pattern.search(text):
            raise ReleaseError(f"secret-like material detected in {rel} (pattern: {pattern.pattern!r})")


def _validate_manifest(data: bytes) -> None:
    try:
        manifest = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ReleaseError(f"{MANIFEST_FILE} is not valid JSON: {error}") from None
    if not isinstance(manifest, dict):
        raise ReleaseError(f"{MANIFEST_FILE} must be a JSON object")
    if manifest.get("kind") != "app":
        raise ReleaseError(f'{MANIFEST_FILE} "kind" must be "app", got {manifest.get("kind")!r}')
    if "deployment" in manifest:
        raise ReleaseError(
            f'{MANIFEST_FILE} contains a "deployment" key; '
            "distributed archives must not carry one, even empty or partial"
        )


def create_archive(source: Path, out_dir: Path, version: str) -> Path:
    """Build the release archive and its external checksums file."""
    version = _validate_version(version)
    source = source.resolve()
    out_dir = out_dir.resolve()
    files = collect_files(source)

    asset = _asset_name(version)
    out_dir.mkdir(parents=True, exist_ok=True)
    archive_path = out_dir / asset

    # Validate the app and prompt manifests before writing anything.
    manifest_data = (source / MANIFEST_FILE).read_bytes()
    _validate_manifest(manifest_data)
    _validate_source_prompts(source)

    entries: list[tuple[PurePosixPath, bytes]] = []
    for rel in files:
        data = (source / rel.as_posix()).read_bytes()
        _scan_content(rel, data)
        entries.append((rel, data))

    # Write the archive: every file at the root, no wrapping directory,
    # deterministic ordering, fixed permissions, and fixed gzip metadata.
    with archive_path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w") as tar:
                for rel, data in entries:
                    info = tarfile.TarInfo(name=rel.as_posix())
                    info.size = len(data)
                    info.mode = 0o644
                    info.mtime = 0
                    info.uid = 0
                    info.gid = 0
                    info.uname = ""
                    info.gname = ""
                    tar.addfile(info, io.BytesIO(data))

    # External checksums file, sha256sum format, for the archive itself.
    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    checksums_path = out_dir / CHECKSUMS_FILE
    checksums_path.write_text(f"{digest}  {asset}\n", encoding="utf-8")

    return archive_path


def verify_archive(archive_path: Path) -> None:
    """Check an existing archive against the release contract."""
    archive_path = archive_path.resolve()
    if not archive_path.is_file():
        raise ReleaseError(f"archive not found: {archive_path}")

    name = archive_path.name
    if not name.startswith(ASSET_PREFIX) or not name.endswith(".tar.gz"):
        raise ReleaseError(f"unexpected archive name: {name!r}")
    version = name[len(ASSET_PREFIX) : -len(".tar.gz")]
    _validate_version(version)

    seen: set[str] = set()
    manifest_data: bytes | None = None
    prompt_entries: dict[str, bytes] = {}
    with tarfile.open(archive_path, "r:gz") as tar:
        for member in tar:
            member_name = member.name
            if member_name.startswith("/") or ".." in PurePosixPath(member_name).parts:
                raise ReleaseError(f"unsafe path in archive: {member_name!r}")
            if _is_custom_prompt_path(PurePosixPath(member_name)):
                raise ReleaseError("prompts/custom/ overrides are deployment-local and must not be archived")
            if not member.isfile():
                raise ReleaseError(f"non-regular entry in archive: {member_name!r}")
            if member_name in seen:
                raise ReleaseError(f"duplicate entry in archive: {member_name!r}")
            seen.add(member_name)
            rel = PurePosixPath(member_name)
            if _is_skipped(rel):
                raise ReleaseError(f"build artifact in archive: {member_name!r}")
            if _is_denied(rel):
                raise ReleaseError(f"denied file in archive: {member_name!r}")
            extracted = tar.extractfile(member)
            if extracted is None:
                raise ReleaseError(f"cannot read archive entry: {member_name!r}")
            data = extracted.read()
            _scan_content(rel, data)
            if member_name == MANIFEST_FILE:
                manifest_data = data
            if member_name in REQUIRED_PROMPT_FILES:
                prompt_entries[member_name] = data

    if MANIFEST_FILE not in seen:
        raise ReleaseError(f"{MANIFEST_FILE} not found at the archive root")
    assert manifest_data is not None
    _validate_manifest(manifest_data)
    missing_prompts = sorted(REQUIRED_PROMPT_FILES - seen)
    if missing_prompts:
        raise ReleaseError(f"required prompt file(s) missing: {', '.join(missing_prompts)}")
    _validate_archive_prompts(prompt_entries)

    # Verify the external checksums file if it sits next to the archive.
    checksums_path = archive_path.parent / CHECKSUMS_FILE
    if checksums_path.is_file():
        expected_line = None
        for raw_line in checksums_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            fields = line.split()
            if len(fields) >= 2 and fields[-1].lstrip("*") == name:
                expected_line = fields[0].lower()
                break
        if expected_line is None:
            raise ReleaseError(f"{CHECKSUMS_FILE} has no entry for {name}")
        actual = hashlib.sha256(archive_path.read_bytes()).hexdigest()
        if actual != expected_line:
            raise ReleaseError(f"SHA256 mismatch for {name}: expected {expected_line}, got {actual}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    create_p = sub.add_parser("create", help="build the release archive")
    create_p.add_argument("--source", default=".", help="source root directory")
    create_p.add_argument("--out", default="dist", help="output directory")
    create_p.add_argument("--version", required=True, help="release version X.Y.Z or X.Y.Z-prerelease")

    verify_p = sub.add_parser("verify", help="verify an existing archive")
    verify_p.add_argument("--archive", required=True, help="archive path")

    args = parser.parse_args(argv)
    try:
        if args.command == "create":
            archive = create_archive(Path(args.source), Path(args.out), args.version)
            checksums = archive.parent / CHECKSUMS_FILE
            print(f"created {archive}")
            print(f"created {checksums}")
        else:
            verify_archive(Path(args.archive))
            print(f"OK: {args.archive}")
    except ReleaseError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
