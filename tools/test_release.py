"""Tests for tools/release.py (stdlib unittest, no third-party dependencies).

Run from the repository root: python3 -m unittest tools.test_release -v
All identifiers are fictional; no real account, org or workspace appears here.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import release  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]

MANIFEST_OK = json.dumps(
    {
        "schemaVersion": 4,
        "kind": "app",
        "name": "example-app",
        "modules": [
            {
                "type": "app",
                "name": "worker",
                "path": "apps/worker",
                "runtime": "python",
            }
        ],
    }
)

PROMPT_MANIFEST_OK = json.dumps(
    {
        "schemaVersion": 1,
        "maxChars": 100000,
        "modes": {
            "general": {
                "default": "prompts/review.md",
                "override": "prompts/custom/review.md",
                "placeholders": ["REVIEW_MODE", "BOT_NAME"],
            },
            "security": {
                "default": "prompts/security.md",
                "override": "prompts/custom/security.md",
                "placeholders": ["REVIEW_MODE", "BOT_NAME"],
            },
        },
    }
)

MANIFEST_WITH_DEPLOYMENT = json.dumps(
    {
        "schemaVersion": 4,
        "kind": "app",
        "name": "example-app",
        "deployment": {
            "organizationId": "00000000",
            "workspaceId": "11111111",
            "workflow": "example",
        },
        "modules": [],
    }
)

MANIFEST_WRONG_KIND = json.dumps({"kind": "workflow", "modules": []})

MANIFEST_WITH_EMPTY_DEPLOYMENT = json.dumps(
    {
        "schemaVersion": 4,
        "kind": "app",
        "name": "example-app",
        "deployment": {},
        "modules": [],
    }
)

MANIFEST_WITH_PARTIAL_DEPLOYMENT = json.dumps(
    {
        "schemaVersion": 4,
        "kind": "app",
        "name": "example-app",
        "deployment": {"workspaceId": "11111111"},
        "modules": [],
    }
)


def build_source_tree(root: Path, manifest: str = MANIFEST_OK) -> Path:
    """Create a minimal valid source tree under *root*."""
    src = root / "src"
    (src / "apps/worker/src/worker").mkdir(parents=True)
    (src / "packages/py/env/src/env").mkdir(parents=True)
    (src / "prompts").mkdir(parents=True)
    (src / "deploy/docker").mkdir(parents=True)
    (src / "tools").mkdir(parents=True)
    (src / "docs").mkdir(parents=True)

    (src / "mistral.json").write_text(manifest, encoding="utf-8")
    (src / "README.md").write_text("# Example\n", encoding="utf-8")
    (src / "package.json").write_text("{}\n", encoding="utf-8")
    (src / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (src / ".env.example").write_text("SOME_SETTING=\n", encoding="utf-8")
    (src / "apps/worker/src/worker/__init__.py").write_text("", encoding="utf-8")
    (src / "packages/py/env/src/env/__init__.py").write_text("", encoding="utf-8")
    (src / "prompts/review.md").write_text("# Review\n", encoding="utf-8")
    (src / "prompts/security.md").write_text("# Security\n", encoding="utf-8")
    (src / "prompts/manifest.json").write_text(PROMPT_MANIFEST_OK + "\n", encoding="utf-8")
    (src / "deploy/docker/Dockerfile.worker").write_text("FROM scratch\n", encoding="utf-8")
    (src / "tools/uv.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    (src / "docs/guide.md").write_text("# Guide\n", encoding="utf-8")
    return src


class TestVersionValidation(unittest.TestCase):
    def test_valid_versions(self) -> None:
        for version in (
            "0.1.0",
            "1.0.0",
            "10.20.30",
            "01.1.0",
            "1.01.0",
            "1.0.01",
            "0.3.0-rc.1",
            "1.0.0-alpha",
            "1.0.0-alpha.1",
            "1.0.0-x.7.z.92",
            "1.0.0-alpha-b.1",
            "1.0.0-0",
            "1.0.0-00a",
        ):
            self.assertEqual(release._validate_version(version), version)

    def test_invalid_versions(self) -> None:
        for version in (
            "",
            "1.0",
            "1.0.0.0",
            "v1.0.0",
            "1.0.x",
            "latest",
            "01.1.0-rc.1",
            "1.01.0-rc.1",
            "1.0.01-rc.1",
            "1.0.0-01",
            "1.0.0-rc.01",
            "1.0.0-",
            "1.0.0-alpha..1",
            "1.0.0+build",
            "1.0.0-rc.1+build",
        ):
            with self.assertRaises(release.ReleaseError, msg=version):
                release._validate_version(version)

    def test_prerelease_classification(self) -> None:
        for version in ("0.1.0", "1.0.0", "10.20.30", "01.1.0"):
            self.assertFalse(release._is_prerelease(version))
        for version in ("0.3.0-rc.1", "1.0.0-alpha", "1.0.0-x.7.z.92"):
            self.assertTrue(release._is_prerelease(version))
        with self.assertRaises(release.ReleaseError):
            release._is_prerelease("1.0.0+build")

    def test_multiline_versions_are_refused(self) -> None:
        # A line-anchored match would accept any one valid line among several.
        for version in ("1.2.3\n4.5.6", "junk\n1.2.3", "1.2.3\njunk"):
            with self.assertRaises(release.ReleaseError, msg=repr(version)):
                release._validate_version(version)

    def test_trailing_newline_is_refused(self) -> None:
        # A ``$`` anchor matches before a single trailing newline; the
        # full-string match must refuse it.
        for version in ("1.2.3\n", "1.2.3\n\n", "1.2.3\r\n"):
            with self.assertRaises(release.ReleaseError, msg=repr(version)):
                release._validate_version(version)

    def test_non_ascii_digits_are_refused(self) -> None:
        # ``\d`` matches Unicode digits; the contract is strict ASCII [0-9].
        for version in ("١.٢.٣", "１.2.3", "1.２.3"):
            with self.assertRaises(release.ReleaseError, msg=repr(version)):
                release._validate_version(version)


class TestCollectFiles(unittest.TestCase):
    def test_whitelist_includes_runtime_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = build_source_tree(Path(tmp))
            files = {rel.as_posix() for rel in release.collect_files(src)}
            self.assertIn("mistral.json", files)
            self.assertIn("README.md", files)
            self.assertIn("apps/worker/src/worker/__init__.py", files)
            self.assertIn("prompts/review.md", files)
            self.assertIn("deploy/docker/Dockerfile.worker", files)
            self.assertIn("tools/uv.sh", files)
            self.assertIn("docs/guide.md", files)

    def test_non_whitelisted_files_are_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = build_source_tree(Path(tmp))
            (src / "random-notes.txt").write_text("not whitelisted\n", encoding="utf-8")
            (src / ".github").mkdir()
            (src / ".github/workflows").mkdir()
            (src / ".github/workflows/ci.yml").write_text("ci\n", encoding="utf-8")
            (src / "tests").mkdir()
            (src / "tests/regression").mkdir()
            (src / "tests/regression/check.sh").write_text("check\n", encoding="utf-8")
            files = {rel.as_posix() for rel in release.collect_files(src)}
            self.assertNotIn("random-notes.txt", files)
            self.assertNotIn(".github/workflows/ci.yml", files)
            self.assertNotIn("tests/regression/check.sh", files)

    def test_missing_manifest_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = build_source_tree(Path(tmp))
            (src / "mistral.json").unlink()
            with self.assertRaises(release.ReleaseError, msg="mistral.json"):
                release.collect_files(src)

    def test_denied_env_file_inside_whitelist_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = build_source_tree(Path(tmp))
            (src / "apps/worker/.env").write_text("SECRET=value\n", encoding="utf-8")
            with self.assertRaises(release.ReleaseError):
                release.collect_files(src)

    def test_denied_pem_inside_whitelist_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = build_source_tree(Path(tmp))
            (src / "deploy/docker/key.pem").write_text("pem\n", encoding="utf-8")
            with self.assertRaises(release.ReleaseError):
                release.collect_files(src)

    def test_pycache_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = build_source_tree(Path(tmp))
            cache = src / "apps/worker/src/worker/__pycache__"
            cache.mkdir()
            (cache / "module.cpython-314.pyc").write_bytes(b"\x00\x01")
            files = {rel.as_posix() for rel in release.collect_files(src)}
            self.assertFalse(any("__pycache__" in name for name in files))

    def test_symlink_inside_whitelist_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = build_source_tree(Path(tmp))
            target = src / "prompts/review.md"
            link = src / "prompts/linked.md"
            link.symlink_to(target)
            with self.assertRaises(release.ReleaseError, msg="symlink"):
                release.collect_files(src)

    def test_symlinked_manifest_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = build_source_tree(Path(tmp))
            real_manifest = src / "real-manifest.json"
            real_manifest.write_text(MANIFEST_OK, encoding="utf-8")
            (src / "mistral.json").unlink()
            (src / "mistral.json").symlink_to(real_manifest)
            with self.assertRaises(release.ReleaseError, msg="symlink"):
                release.collect_files(src)

    def test_symlink_outside_whitelist_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = build_source_tree(Path(tmp))
            target = src / "README.md"
            link = src / "random-notes-link.txt"
            link.symlink_to(target)
            files = {rel.as_posix() for rel in release.collect_files(src)}
            self.assertNotIn("random-notes-link.txt", files)

    def test_symlinked_directory_inside_whitelist_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = build_source_tree(Path(tmp))
            real_dir = src / "real-prompts"
            real_dir.mkdir()
            (real_dir / "review.md").write_text("# Review\n", encoding="utf-8")
            link = src / "prompts" / "linked-dir"
            link.symlink_to(real_dir)
            with self.assertRaises(release.ReleaseError, msg="symlink"):
                release.collect_files(src)

    def test_license_and_notice_are_whitelisted_when_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = build_source_tree(Path(tmp))
            (src / "LICENSE").write_text("Apache License\nVersion 2.0, January 2004\n", encoding="utf-8")
            (src / "NOTICE").write_text("Attribution notices\n", encoding="utf-8")
            files = {rel.as_posix() for rel in release.collect_files(src)}
            self.assertIn("LICENSE", files)
            self.assertIn("NOTICE", files)


class TestManifestValidation(unittest.TestCase):
    def test_valid_manifest(self) -> None:
        release._validate_manifest(MANIFEST_OK.encode("utf-8"))

    def test_deployment_block_is_refused(self) -> None:
        with self.assertRaises(release.ReleaseError, msg="deployment"):
            release._validate_manifest(MANIFEST_WITH_DEPLOYMENT.encode("utf-8"))

    def test_empty_deployment_block_is_refused(self) -> None:
        with self.assertRaises(release.ReleaseError, msg="deployment"):
            release._validate_manifest(MANIFEST_WITH_EMPTY_DEPLOYMENT.encode("utf-8"))

    def test_partial_deployment_without_org_id_is_refused(self) -> None:
        with self.assertRaises(release.ReleaseError, msg="deployment"):
            release._validate_manifest(MANIFEST_WITH_PARTIAL_DEPLOYMENT.encode("utf-8"))

    def test_wrong_kind_is_refused(self) -> None:
        with self.assertRaises(release.ReleaseError, msg="kind"):
            release._validate_manifest(MANIFEST_WRONG_KIND.encode("utf-8"))

    def test_invalid_json_is_refused(self) -> None:
        with self.assertRaises(release.ReleaseError):
            release._validate_manifest(b"not json")


class TestPromptArchiveContract(unittest.TestCase):
    def test_custom_source_directory_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = build_source_tree(Path(tmp))
            custom = src / "prompts/custom/review.md"
            custom.parent.mkdir()
            custom.write_text("# Local override\n", encoding="utf-8")
            with self.assertRaisesRegex(release.ReleaseError, "prompts/custom"):
                release.collect_files(src)

    def test_custom_archive_entry_is_refused(self) -> None:
        import io

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            archive = release.create_archive(src, tmp_path / "dist", "1.2.3")
            custom_archive = tmp_path / "mistral-review-workflow_9.9.9.tar.gz"
            with tarfile.open(archive, "r:gz") as source, tarfile.open(custom_archive, "w:gz") as target:
                for member in source:
                    data = source.extractfile(member).read()
                    info = tarfile.TarInfo(member.name)
                    info.size = len(data)
                    target.addfile(info, io.BytesIO(data))
                data = b"# Local override\n"
                info = tarfile.TarInfo("prompts/custom/review.md")
                info.size = len(data)
                target.addfile(info, io.BytesIO(data))
            with self.assertRaisesRegex(release.ReleaseError, "prompts/custom"):
                release.verify_archive(custom_archive)

    def test_archive_creation_is_byte_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            first = release.create_archive(src, tmp_path / "a", "1.2.3")
            second = release.create_archive(src, tmp_path / "b", "1.2.3")
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(first.read_bytes()[4:8], b"\x00\x00\x00\x00")

    def test_archive_preserves_default_prompt_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            archive = release.create_archive(src, tmp_path / "dist", "1.2.3")
            with tarfile.open(archive, "r:gz") as tar:
                for name in ("prompts/review.md", "prompts/security.md", "prompts/manifest.json"):
                    extracted = tar.extractfile(name)
                    assert extracted is not None
                    self.assertEqual(extracted.read(), (src / name).read_bytes())

    def test_invalid_prompt_manifest_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = build_source_tree(Path(tmp))
            manifest = json.loads(PROMPT_MANIFEST_OK)
            manifest["schemaVersion"] = 2
            (src / "prompts/manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(release.ReleaseError, "schemaVersion"):
                release.create_archive(src, Path(tmp) / "dist", "1.2.3")

    def test_default_prompt_files_are_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = build_source_tree(Path(tmp))
            (src / "prompts/security.md").unlink()
            with self.assertRaisesRegex(release.ReleaseError, "prompts/security.md"):
                release.collect_files(src)


class TestSecretScanning(unittest.TestCase):
    def test_pem_content_is_refused(self) -> None:
        with self.assertRaises(release.ReleaseError):
            release._scan_content(
                release.PurePosixPath("apps/worker/config.py"),
                b"key = '''-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----'''",
            )

    def test_github_token_is_refused(self) -> None:
        with self.assertRaises(release.ReleaseError):
            release._scan_content(
                release.PurePosixPath("README.md"),
                b"token: ghp_abcdefghijklmnopqrstuvwxyz0123456789",
            )

    def test_clean_content_passes(self) -> None:
        release._scan_content(release.PurePosixPath("README.md"), b"# Clean documentation\n")


class TestCreateArchive(unittest.TestCase):
    def test_create_produces_archive_and_checksums(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            out = tmp_path / "dist"

            archive = release.create_archive(src, out, "0.1.0")

            self.assertEqual(archive.name, "mistral-review-workflow_0.1.0.tar.gz")
            self.assertTrue(archive.is_file())

            checksums = out / "checksums.txt"
            self.assertTrue(checksums.is_file())
            line = checksums.read_text(encoding="utf-8").strip()
            digest, _, name = line.partition("  ")
            self.assertEqual(name, "mistral-review-workflow_0.1.0.tar.gz")
            self.assertEqual(digest, hashlib.sha256(archive.read_bytes()).hexdigest())

    def test_create_produces_exact_prerelease_archive_and_checksums(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            version = "0.3.0-rc.1"
            archive = release.create_archive(src, tmp_path / "dist", version)
            second = release.create_archive(src, tmp_path / "second", version)

            self.assertEqual(archive.name, "mistral-review-workflow_0.3.0-rc.1.tar.gz")
            self.assertEqual(archive.read_bytes(), second.read_bytes())
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            expected_line = f"{digest}  mistral-review-workflow_0.3.0-rc.1.tar.gz\n"
            self.assertEqual((tmp_path / "dist/checksums.txt").read_text(encoding="utf-8"), expected_line)
            self.assertEqual(
                (tmp_path / "dist/checksums.txt").read_bytes(),
                (tmp_path / "second/checksums.txt").read_bytes(),
            )
            release.verify_archive(archive)

    def test_archive_has_manifest_at_root_no_wrapping_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            out = tmp_path / "dist"
            archive = release.create_archive(src, out, "1.2.3")

            with tarfile.open(archive, "r:gz") as tar:
                names = tar.getnames()
            self.assertIn("mistral.json", names)
            self.assertFalse(any(name.startswith("mistral-review-workflow/") for name in names))
            self.assertFalse(any(name.startswith("/") for name in names))

    def test_create_includes_license_at_root_when_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            (src / "LICENSE").write_text("Apache License\nVersion 2.0, January 2004\n", encoding="utf-8")
            archive = release.create_archive(src, tmp_path / "dist", "0.1.0")
            with tarfile.open(archive, "r:gz") as tar:
                names = tar.getnames()
            self.assertIn("LICENSE", names)

    def test_create_refuses_invalid_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            with self.assertRaises(release.ReleaseError):
                release.create_archive(src, tmp_path / "dist", "not-a-version")

    def test_create_refuses_manifest_with_deployment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path, manifest=MANIFEST_WITH_DEPLOYMENT)
            with self.assertRaises(release.ReleaseError, msg="deployment"):
                release.create_archive(src, tmp_path / "dist", "0.1.0")

    def test_create_refuses_manifest_with_empty_deployment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path, manifest=MANIFEST_WITH_EMPTY_DEPLOYMENT)
            with self.assertRaises(release.ReleaseError, msg="deployment"):
                release.create_archive(src, tmp_path / "dist", "0.1.0")

    def test_create_refuses_symlink_inside_whitelist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            (src / "prompts/linked.md").symlink_to(src / "prompts/review.md")
            with self.assertRaises(release.ReleaseError, msg="symlink"):
                release.create_archive(src, tmp_path / "dist", "0.1.0")

    def test_create_refuses_secret_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            (src / "prompts/review.md").write_text("-----BEGIN RSA PRIVATE KEY-----\n", encoding="utf-8")
            with self.assertRaises(release.ReleaseError):
                release.create_archive(src, tmp_path / "dist", "0.1.0")

    def test_version_is_parameterizable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            out = tmp_path / "dist"
            for version in ("0.1.0", "0.2.0", "1.0.0", "01.1.0", "0.3.0-rc.1", "1.0.0-alpha.1"):
                archive = release.create_archive(src, out, version)
                self.assertEqual(archive.name, f"mistral-review-workflow_{version}.tar.gz")


class TestVerifyArchive(unittest.TestCase):
    def test_verify_accepts_valid_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            out = tmp_path / "dist"
            archive = release.create_archive(src, out, "0.1.0")
            release.verify_archive(archive)

    def test_verify_detects_tampered_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            out = tmp_path / "dist"
            archive = release.create_archive(src, out, "0.1.0")
            # Tamper: rewrite the checksums file with a wrong digest.
            (out / "checksums.txt").write_text(f"{'0' * 64}  {archive.name}\n", encoding="utf-8")
            with self.assertRaises(release.ReleaseError, msg="SHA256 mismatch"):
                release.verify_archive(archive)

    def test_verify_refuses_archive_without_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            archive = tmp_path / "mistral-review-workflow_0.1.0.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                data = b"# no manifest\n"
                info = tarfile.TarInfo(name="README.md")
                info.size = len(data)
                import io

                tar.addfile(info, io.BytesIO(data))
            with self.assertRaises(release.ReleaseError, msg="mistral.json"):
                release.verify_archive(archive)

    def test_verify_refuses_denied_file_in_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            archive = tmp_path / "mistral-review-workflow_0.1.0.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                import io

                for name, data in (
                    ("mistral.json", MANIFEST_OK.encode("utf-8")),
                    (".env", b"SECRET=value\n"),
                ):
                    info = tarfile.TarInfo(name=name)
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
            with self.assertRaises(release.ReleaseError):
                release.verify_archive(archive)

    def test_verify_refuses_newline_carrying_archive_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            out = tmp_path / "dist"
            archive = release.create_archive(src, out, "0.1.0")
            # Renamed into a directory without checksums.txt, so the version
            # derived from the archive name is the only gate under test.
            sneaky_dir = tmp_path / "sneaky"
            sneaky_dir.mkdir()
            for name in (
                "mistral-review-workflow_0.1.0\n.tar.gz",
                "mistral-review-workflow_0.1.0\n9.9.9.tar.gz",
                "mistral-review-workflow_0.1.0.tar.gz\n",
            ):
                sneaky = sneaky_dir / name
                sneaky.write_bytes(archive.read_bytes())
                with self.assertRaises(release.ReleaseError, msg=repr(name)):
                    release.verify_archive(sneaky)


class TestCli(unittest.TestCase):
    def _run(self, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "tools/release.py"), *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_cli_create_and_verify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            out = tmp_path / "dist"

            result = self._run(
                "create",
                "--source",
                str(src),
                "--out",
                str(out),
                "--version",
                "0.1.0",
                cwd=tmp_path,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

            archive = out / "mistral-review-workflow_0.1.0.tar.gz"
            result = self._run("verify", "--archive", str(archive), cwd=tmp_path)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("OK", result.stdout)

    def test_cli_create_and_verify_prerelease(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            out = tmp_path / "dist"
            version = "0.3.0-rc.1"

            result = self._run(
                "create",
                "--source",
                str(src),
                "--out",
                str(out),
                "--version",
                version,
                cwd=tmp_path,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

            archive = out / "mistral-review-workflow_0.3.0-rc.1.tar.gz"
            result = self._run("verify", "--archive", str(archive), cwd=tmp_path)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("OK", result.stdout)

    def test_cli_rejects_invalid_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = build_source_tree(tmp_path)
            result = self._run(
                "create",
                "--source",
                str(src),
                "--out",
                str(tmp_path / "dist"),
                "--version",
                "bad",
                cwd=tmp_path,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("error", result.stderr)


def _workflow_run_block(job: str, step_name: str) -> str:
    """Extract one actual inline run block from the manual release workflow."""
    lines = (REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8").splitlines()
    current_job = ""
    active = False
    in_run = False
    block: list[str] = []
    for line in lines:
        job_match = re.match(r"^  ([A-Za-z][A-Za-z0-9_-]*):$", line)
        if job_match:
            if block:
                break
            current_job = job_match.group(1)
            active = False
            in_run = False
            continue
        if current_job != job:
            continue
        step_match = re.match(r"^      - name: (.+)$", line)
        if step_match:
            if block:
                break
            active = step_match.group(1) == step_name
            in_run = False
            continue
        if active and line.strip() == "run: |":
            in_run = True
            continue
        if not in_run:
            continue
        if line.startswith("          "):
            block.append(line[10:])
        elif not line.strip():
            block.append("")
        else:
            break
    if not block:
        raise AssertionError(f"workflow run block not found: {job}/{step_name}")
    return "\n".join(block).rstrip() + "\n"


class TestReleaseWorkflow(unittest.TestCase):
    def _environment(self, root: Path, version: str) -> dict[str, str]:
        env = os.environ.copy()
        prerelease = "true" if "-" in version else "false"
        minimum = version if prerelease == "true" else "0.3.0"
        env.update(
            {
                "PATH": f"{root / 'bin'}:{env['PATH']}",
                "GITHUB_REF": "refs/heads/main",
                "GITHUB_REPOSITORY": "mistral-review/workflow",
                "GITHUB_OUTPUT": str(root / "github-output.txt"),
                "INPUT_VERSION": version,
                "INPUT_CONFIRM": "RELEASE",
                "BUILD_VERSION": version,
                "BUILD_TAG_SHA": "0123456789abcdef0123456789abcdef01234567",
                "BUILD_PRERELEASE": prerelease,
                "BUILD_MINIMUM_CLI_VERSION": minimum,
                "VERSION": version,
                "GH_REPO": "mistral-review/workflow",
                "GH_ARGS_FILE": str(root / "gh-args.jsonl"),
            }
        )
        return env

    def _run(self, script: str, env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", "-euo", "pipefail", "-c", script],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def _validate(self, job: str, version: str, root: Path, **updates: str) -> subprocess.CompletedProcess[str]:
        env = self._environment(root, version)
        env.update(updates)
        return self._run(_workflow_run_block(job, "Validate dispatch inputs"), env, root)

    def _fake_gh(self, root: Path) -> None:
        bin_dir = root / "bin"
        bin_dir.mkdir()
        executable = bin_dir / "gh"
        executable.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "with open(os.environ['GH_ARGS_FILE'], 'a', encoding='utf-8') as stream:\n"
            "    stream.write(json.dumps(sys.argv[1:]) + '\\n')\n",
            encoding="utf-8",
        )
        executable.chmod(0o755)

    def _create(self, version: str, root: Path) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
        self._fake_gh(root)
        result = self._run(
            _workflow_run_block("publish", "Create the GitHub release"),
            self._environment(root, version),
            root,
        )
        args_file = root / "gh-args.jsonl"
        if args_file.exists():
            calls = [json.loads(line) for line in args_file.read_text(encoding="utf-8").splitlines()]
        else:
            calls = []
        return result, calls

    def test_validate_accepts_stable_and_prerelease(self) -> None:
        for job in ("build", "publish"):
            for version in ("1.2.3", "01.1.0", "0.3.0-rc.1", "1.0.0-alpha.1"):
                with self.subTest(job=job, version=version), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    result = self._validate(job, version, root)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    if job == "build":
                        output = (root / "github-output.txt").read_text(encoding="utf-8")
                        prerelease = "true" if "-" in version else "false"
                        minimum = version if prerelease == "true" else "0.3.0"
                        self.assertIn(f"version={version}\n", output)
                        self.assertIn(f"prerelease={prerelease}\n", output)
                        self.assertIn(f"minimum_cli_version={minimum}\n", output)

    def test_validate_refuses_malformed_versions(self) -> None:
        for job in ("build", "publish"):
            for version in ("01.1.0-rc.1", "1.0.0-01", "1.0.0-alpha..1", "1.0.0+build", "1.0.0-rc.1+build", "1.0.0\n"):
                with self.subTest(job=job, version=version), tempfile.TemporaryDirectory() as tmp:
                    result = self._validate(job, version, Path(tmp))
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Invalid version", result.stderr)

    def test_validate_preserves_refusal_gates(self) -> None:
        cases = (
            ("build", "1.2.3", {"GITHUB_REF": "refs/heads/feature"}, "main"),
            ("build", "1.2.3", {"INPUT_CONFIRM": "NO"}, "not confirmed"),
            ("publish", "1.2.3", {"BUILD_VERSION": "9.9.9"}, "do not match"),
            ("publish", "0.3.0-rc.1", {"BUILD_PRERELEASE": "false"}, "channel metadata"),
            ("publish", "0.3.0-rc.1", {"BUILD_MINIMUM_CLI_VERSION": "0.3.0"}, "channel metadata"),
        )
        for job, version, updates, message in cases:
            with self.subTest(job=job, updates=updates), tempfile.TemporaryDirectory() as tmp:
                result = self._validate(job, version, Path(tmp), **updates)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)

    def test_create_uses_honest_metadata_and_exact_assets(self) -> None:
        for version in ("1.2.3", "0.3.0-rc.1", "1.0.0-alpha.1"):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                result, calls = self._create(version, Path(tmp))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(len(calls), 1)
                args = calls[0]
                self.assertEqual(args[:2], ["release", "create"])
                self.assertIn(f"v{version}", args)
                self.assertIn(f"release-assets/mistral-review-workflow_{version}.tar.gz", args)
                self.assertIn("release-assets/checksums.txt", args)
                self.assertIn("--verify-tag", args)
                self.assertIn("--draft=false", args)
                self.assertNotIn("--draft=true", args)

                notes = args[args.index("--notes") + 1]
                minimum = version if "-" in version else "0.3.0"
                self.assertEqual(notes.count("minimum-cli-version:"), 1)
                self.assertIn(f"minimum-cli-version: {minimum}", notes)
                self.assertIn(f"mistral-review-workflow_{version}.tar.gz", notes)
                if "-" in version:
                    self.assertIn("--prerelease", args)
                    self.assertIn("--latest=false", args)
                else:
                    self.assertFalse(any(arg.startswith("--prerelease") for arg in args))
                    self.assertFalse(any(arg.startswith("--latest") for arg in args))

                if version == "1.2.3":
                    self.assertEqual(
                        notes,
                        "Mistral Review workflow 1.2.3. Assets: mistral-review-workflow_1.2.3.tar.gz and "
                        "checksums.txt (SHA256, sha256sum format), built from the tagged commit on main. "
                        "See docs/release-contract.md.\nminimum-cli-version: 0.3.0",
                    )


if __name__ == "__main__":
    unittest.main()
