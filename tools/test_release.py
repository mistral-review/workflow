"""Tests for tools/release.py (stdlib unittest, no third-party dependencies).

Run from the repository root: python3 -m unittest tools.test_release -v
All identifiers are fictional; no real account, org or workspace appears here.
"""

from __future__ import annotations

import hashlib
import json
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
        for version in ("0.1.0", "1.0.0", "10.20.30"):
            self.assertEqual(release._validate_version(version), version)

    def test_invalid_versions(self) -> None:
        for version in ("", "1.0", "1.0.0.0", "v1.0.0", "1.0.x", "latest", "1.0.0-beta"):
            with self.assertRaises(release.ReleaseError, msg=version):
                release._validate_version(version)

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
            for version in ("0.1.0", "0.2.0", "1.0.0"):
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


if __name__ == "__main__":
    unittest.main()
