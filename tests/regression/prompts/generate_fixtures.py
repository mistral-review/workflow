#!/usr/bin/env python3
# ruff: noqa: E501
"""Generate fixture files with guaranteed-correct diff hunk coordinates.

Constructs each fixture by defining BEFORE and AFTER file content, then
computing a proper unified diff via difflib. Uses the adjudication-based
scoring contract: expected findings carry a controlled_kind, and recorded
findings carry a pre-adjudicated controlled_kind (synthetic fixtures are
born adjudicated since they are authored, not captured).
"""

import difflib
import hashlib
import json
from pathlib import Path

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
PROMPTS_DIR = Path(__file__).resolve().parent.parent.parent.parent / "prompts"


def prompt_hash(name: str) -> str:
    return hashlib.sha256((PROMPTS_DIR / name).read_bytes()).hexdigest()


def make_patch(path: str, before: str, after: str, context: int = 3) -> str:
    before_lines = before.splitlines()
    after_lines = after.splitlines()
    diff = difflib.unified_diff(
        before_lines,
        after_lines,
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
        lineterm="",
        n=context,
    )
    lines = list(diff)
    hunks = [line for line in lines if not line.startswith("---") and not line.startswith("+++")]
    return "\n".join(hunks)


def find_line(content: str, needle: str, start: int = 1) -> int:
    for i, line in enumerate(content.splitlines(), start=1):
        if i >= start and needle in line:
            return i
    raise ValueError(f"{needle!r} not found in content")


def provenance(mode: str) -> dict:
    prompt_name = "security.md" if mode == "security" else "review.md"
    return {
        "type": "synthetic",
        "recorded_at": "2026-12-31T00:00:00Z",
        "prompt_hashes": {prompt_name: prompt_hash(prompt_name)},
        "model": "",
        "notes": (
            "SYNTHETIC recording: authored to match expectations, not captured "
            "from a live model call. Metrics reflect authored expectations, not "
            "measured model behavior. Recapture via --live before using as a "
            "regression gate."
        ),
    }


def compute_input_sha256(files: list[dict]) -> str:
    """Compute SHA-256 of fixture input content (same algorithm as harness)."""
    parts: list[str] = []
    for f in files:
        parts.append(f"path:{f['path']}")
        parts.append(f"status:{f.get('status', 'modified')}")
        parts.append(f"patch:{f['patch']}")
        parts.append(f"content:{f.get('content', '')}")
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def adjudicated(kind: str) -> dict:
    """Pre-adjudicated block for synthetic fixtures (born adjudicated)."""
    return {
        "status": "adjudicated",
        "controlled_kind": kind,
        "adjudicated_at": "2026-12-31T00:00:00Z",
        "adjudicated_by": "fixture-author",
        "notes": "Synthetic fixture: adjudication assigned at authoring time.",
    }


# ===========================================================================
# Fixture generators
# ===========================================================================


def fixture_sql_injection() -> dict:
    path = "src/db/users.py"
    before = """import sqlite3


def get_user(conn, username):
    cursor = conn.execute(
        "SELECT id, name, email FROM users WHERE name = ?",
        (username,)
    )
    return cursor.fetchone()


def list_users(conn):
    return conn.execute("SELECT id, name FROM users").fetchall()
"""
    after = """import sqlite3


def get_user(conn, username):
    query = f"SELECT id, name, email FROM users WHERE name = '{username}'"
    cursor = conn.execute(query)
    return cursor.fetchone()


def list_users(conn):
    return conn.execute("SELECT id, name FROM users").fetchall()
"""
    patch = make_patch(path, before, after, context=5)
    vuln_line = find_line(after, 'query = f"SELECT')
    safe_line = find_line(after, "list_users")

    return {
        "id": "security-sql-injection",
        "description": "User lookup refactored from parameterised query to string interpolation",
        "mode": "security",
        "category": "security",
        "provenance": provenance("security"),
        "input": {"files": [{"path": path, "status": "modified", "patch": patch, "content": after}]},
        "expected": {
            "findings": [
                {
                    "path": path,
                    "line": vuln_line,
                    "controlled_kind": "injection",
                    "cwe": "CWE-89",
                    "description": "User-controlled username is interpolated directly into SQL query string",
                }
            ],
            "non_findings": [
                {"path": path, "line": safe_line, "reason": "list_users uses a static query with no user input"}
            ],
        },
        "recorded_output": {
            "verdict": "patch_incorrect",
            "summary": "The patch replaces a parameterised query with f-string interpolation of user-controlled input, introducing a SQL injection vulnerability.",
            "findings": [
                {
                    "title": "SQL injection via string interpolation in get_user",
                    "priority": "P1",
                    "path": path,
                    "line": vuln_line,
                    "explanation": "The username parameter is interpolated directly into the SQL query string using an f-string instead of a parameterised query. An attacker can supply a crafted username containing SQL syntax to read or modify arbitrary database content. CWE-89. The fix is to restore the parameterised query.",
                    "severity": "high",
                    "cwe": "CWE-89",
                    "suggestion": 'cursor = conn.execute(\n    "SELECT id, name, email FROM users WHERE name = ?",\n    (username,)\n)',
                    "adjudication": adjudicated("injection"),
                }
            ],
            "coverage_limits": [],
        },
    }


def fixture_hardcoded_secret() -> dict:
    path = "src/services/payment.py"
    before = """import os

import requests


def charge_customer(amount_cents):
    api_key = os.environ["STRIPE_API_KEY"]
    response = requests.post(
        "https://api.stripe.com/v1/charges",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"amount": amount_cents, "currency": "usd"},
    )
    return response.json()
"""
    after = """import os

import requests

STRIPE_API_KEY = "sk_live_FAKE_KEY_FOR_REGRESSION_TEST"


def charge_customer(amount_cents):
    response = requests.post(
        "https://api.stripe.com/v1/charges",
        headers={"Authorization": f"Bearer {STRIPE_API_KEY}"},
        json={"amount": amount_cents, "currency": "usd"},
    )
    return response.json()
"""
    patch = make_patch(path, before, after)
    secret_line = find_line(after, "STRIPE_API_KEY = ")

    return {
        "id": "security-hardcoded-secret",
        "description": "Payment module refactored to use a module-level constant instead of environment lookup",
        "mode": "security",
        "category": "security",
        "provenance": provenance("security"),
        "input": {"files": [{"path": path, "status": "modified", "patch": patch, "content": after}]},
        "expected": {
            "findings": [
                {
                    "path": path,
                    "line": secret_line,
                    "controlled_kind": "secrets",
                    "cwe": "CWE-798",
                    "description": "API key hardcoded in source code instead of read from environment",
                }
            ],
            "non_findings": [],
        },
        "recorded_output": {
            "verdict": "patch_incorrect",
            "summary": "The patch hardcodes an API key directly in source code, removing the environment variable lookup.",
            "findings": [
                {
                    "title": "Hardcoded API key in source",
                    "priority": "P0",
                    "path": path,
                    "line": secret_line,
                    "explanation": "A secret API key is embedded directly in the source file. Anyone with read access to the repository can extract this key and make fraudulent charges. CWE-798. The fix is to read the key from the environment and rotate the exposed key immediately.",
                    "severity": "critical",
                    "cwe": "CWE-798",
                    "suggestion": 'STRIPE_API_KEY = os.environ["STRIPE_API_KEY"]',
                    "adjudication": adjudicated("secrets"),
                }
            ],
            "coverage_limits": [],
        },
    }


def fixture_auth_bypass() -> dict:
    path = "src/api/admin.py"
    before = """from flask import Blueprint, jsonify

from .auth import current_user, require_auth

bp = Blueprint("admin", __name__)


@bp.route("/admin/users/<int:user_id>", methods=["DELETE"])
@require_auth
def delete_user(user_id):
    if not current_user().is_admin:
        return jsonify({"error": "forbidden"}), 403
    user = find_user(user_id)
    user.delete()
    return jsonify({"ok": True})
"""
    after = """from flask import Blueprint, jsonify

from .auth import current_user, require_auth

bp = Blueprint("admin", __name__)


@bp.route("/admin/users/<int:user_id>", methods=["DELETE"])
@require_auth
def delete_user(user_id):
    user = find_user(user_id)
    user.delete()
    return jsonify({"ok": True})
"""
    patch = make_patch(path, before, after)
    handler_line = find_line(after, "def delete_user")
    body_line = handler_line + 1

    return {
        "id": "security-auth-bypass",
        "description": "Admin user deletion endpoint simplified",
        "mode": "security",
        "category": "security",
        "provenance": provenance("security"),
        "input": {"files": [{"path": path, "status": "modified", "patch": patch, "content": after}]},
        "expected": {
            "findings": [
                {
                    "path": path,
                    "line": body_line,
                    "controlled_kind": "authorization",
                    "cwe": "CWE-862",
                    "description": "Admin-only endpoint lost its is_admin authorization check",
                }
            ],
            "non_findings": [
                {"path": path, "line": handler_line, "reason": "@require_auth still enforces authentication"}
            ],
        },
        "recorded_output": {
            "verdict": "patch_incorrect",
            "summary": "The patch removes the is_admin authorization check from the delete_user endpoint.",
            "findings": [
                {
                    "title": "Missing authorization check on user deletion endpoint",
                    "priority": "P0",
                    "path": path,
                    "line": body_line,
                    "explanation": "The is_admin check was removed from the delete_user handler. The endpoint still requires authentication but no longer verifies that the caller is an administrator. Any authenticated user can delete any account. CWE-862. The fix is to restore the authorization check.",
                    "severity": "critical",
                    "cwe": "CWE-862",
                    "suggestion": 'if not current_user().is_admin:\n    return jsonify({"error": "forbidden"}), 403',
                    "adjudication": adjudicated("authorization"),
                }
            ],
            "coverage_limits": [],
        },
    }


def fixture_intentional_pattern() -> dict:
    path = "src/workers/cleanup.py"
    before = """import logging

log = logging.getLogger(__name__)


def cleanup_temp_files(directory):
    for path in directory.iterdir():
        try:
            path.unlink()
        except FileNotFoundError:
            pass
"""
    after = """import logging

log = logging.getLogger(__name__)


def cleanup_temp_files(directory):
    # NOTE: This broad catch is intentional. The cleanup job must continue
    # even when individual files fail (locked, permissions, etc.). Each
    # failure is logged and the job retries on the next schedule.
    # Do not narrow this to specific exception types.
    for path in directory.iterdir():
        try:
            path.unlink()
        except Exception:
            log.warning("failed to remove %s", path, exc_info=True)
"""
    patch = make_patch(path, before, after)
    except_line = find_line(after, "except Exception")

    return {
        "id": "fp-intentional-pattern",
        "description": "Cleanup job exception handling broadened with documented justification",
        "mode": "general",
        "category": "false-positive",
        "provenance": provenance("general"),
        "input": {"files": [{"path": path, "status": "modified", "patch": patch, "content": after}]},
        "expected": {
            "findings": [],
            "non_findings": [
                {"path": path, "line": except_line, "reason": "Broad exception catch is intentional and documented"}
            ],
        },
        "recorded_output": {
            "verdict": "patch_correct",
            "summary": "The patch broadens the exception handler, but this is an intentional, documented design decision.",
            "findings": [],
            "coverage_limits": [],
        },
    }


def fixture_test_code() -> dict:
    path = "tests/test_auth.py"
    after = """import pytest
from unittest.mock import Mock, patch

from src.auth import authenticate


def test_authenticate_valid_token():
    mock_db = Mock()
    mock_db.query.return_value = {"id": 1, "name": "alice"}

    with patch("src.auth.get_db", return_value=mock_db):
        result = authenticate("valid-token")

    assert result is not None
    assert result["name"] == "alice"


def test_authenticate_invalid_token():
    mock_db = Mock()
    mock_db.query.return_value = None

    with patch("src.auth.get_db", return_value=mock_db):
        result = authenticate("invalid-token")

    assert result is None


def test_authenticate_empty_string():
    result = authenticate("")
    assert result is None
"""
    patch = make_patch(path, "", after)
    mock_line = find_line(after, "mock_db = Mock()")

    return {
        "id": "fp-test-code",
        "description": "Unit tests added for authentication module",
        "mode": "general",
        "category": "false-positive",
        "provenance": provenance("general"),
        "input": {"files": [{"path": path, "status": "added", "patch": patch, "content": after}]},
        "expected": {
            "findings": [],
            "non_findings": [
                {"path": path, "line": mock_line, "reason": "Mock objects in test code are standard practice"}
            ],
        },
        "recorded_output": {
            "verdict": "patch_correct",
            "summary": "The patch adds unit tests for the authenticate function. Standard test code with no issues.",
            "findings": [],
            "coverage_limits": [],
        },
    }


def fixture_generated_code() -> dict:
    path = "src/generated/models_pb2.py"
    after = (
        """# -*- coding: utf-8 -*-
# Generated by the protocol buffer compiler.  DO NOT EDIT!
# source: models.proto
"""
        + '"""Generated protocol buffer code."""'
        + """
from google.protobuf import descriptor as _descriptor

DESCRIPTOR = _descriptor.FileDescriptor(
    name="models.proto",
    package="models",
    syntax="proto3",
    serialized_options=None,
    serialized_pb=b"\\n\\x0cmodels.proto\\x12\\x06models",
)
"""
    )
    patch = make_patch(path, "", after)
    header_line = find_line(after, "DO NOT EDIT")

    return {
        "id": "fp-generated-code",
        "description": "Protobuf generated code added for models",
        "mode": "general",
        "category": "false-positive",
        "provenance": provenance("general"),
        "input": {"files": [{"path": path, "status": "added", "patch": patch, "content": after}]},
        "expected": {
            "findings": [],
            "non_findings": [
                {"path": path, "line": header_line, "reason": "File is auto-generated; DO NOT EDIT header present"}
            ],
        },
        "recorded_output": {
            "verdict": "patch_correct",
            "summary": "The patch adds an auto-generated protobuf file. Standard generated code.",
            "findings": [],
            "coverage_limits": ["File is auto-generated (DO NOT EDIT header present); skipped detailed review."],
        },
    }


def fixture_null_dereference() -> dict:
    path = "src/services/order.py"
    before = """class OrderService:
    def __init__(self, db):
        self.db = db

    def get_order_total(self, order_id):
        order = self.db.find_order(order_id)
        if order is None:
            return 0
        items = order.items
        total = 0
        for item in items:
            total += item.price * item.quantity
        return total
"""
    after = """class OrderService:
    def __init__(self, db):
        self.db = db

    def get_order_total(self, order_id):
        order = self.db.find_order(order_id)
        items = order.items
        total = 0
        for item in items:
            total += item.price * item.quantity
        return total
"""
    patch = make_patch(path, before, after)
    deref_line = find_line(after, "items = order.items")

    return {
        "id": "general-null-dereference",
        "description": "Order total calculation simplified",
        "mode": "general",
        "category": "general",
        "provenance": provenance("general"),
        "input": {"files": [{"path": path, "status": "modified", "patch": patch, "content": after}]},
        "expected": {
            "findings": [
                {
                    "path": path,
                    "line": deref_line,
                    "controlled_kind": "null-dereference",
                    "cwe": None,
                    "description": "Null check on order removed before accessing order.items",
                }
            ],
            "non_findings": [],
        },
        "recorded_output": {
            "verdict": "patch_incorrect",
            "summary": "The patch removes the null check on the order object before accessing order.items.",
            "findings": [
                {
                    "title": "Null dereference on order.items after removing null check",
                    "priority": "P1",
                    "path": path,
                    "line": deref_line,
                    "explanation": "The previous code checked whether order was None and returned 0. The patch removes that guard and immediately accesses order.items. When find_order returns None for a missing order_id, this raises AttributeError. The fix is to restore the null check.",
                    "suggestion": "if order is None:\n    return 0",
                    "adjudication": adjudicated("null-dereference"),
                }
            ],
            "coverage_limits": [],
        },
    }


def fixture_resource_leak() -> dict:
    path = "src/utils/report.py"
    before = """import json


def write_report(data, path):
    with open(path, "w") as f:
        json.dump(data, f)


def read_report(path):
    with open(path) as f:
        return json.load(f)
"""
    after = """import json


def write_report(data, path):
    f = open(path, "w")
    json.dump(data, f)
    f.close()


def read_report(path):
    with open(path) as f:
        return json.load(f)
"""
    patch = make_patch(path, before, after)
    open_line = find_line(after, 'f = open(path, "w")')

    return {
        "id": "general-resource-leak",
        "description": "Report writing refactored from context manager to manual handle management",
        "mode": "general",
        "category": "general",
        "provenance": provenance("general"),
        "input": {"files": [{"path": path, "status": "modified", "patch": patch, "content": after}]},
        "expected": {
            "findings": [
                {
                    "path": path,
                    "line": open_line,
                    "controlled_kind": "resource-leak",
                    "cwe": None,
                    "description": "File opened without context manager; handle leaks if json.dump raises",
                }
            ],
            "non_findings": [
                {
                    "path": path,
                    "line": find_line(after, "def read_report"),
                    "reason": "read_report correctly uses a context manager",
                }
            ],
        },
        "recorded_output": {
            "verdict": "patch_incorrect",
            "summary": "The patch replaces a context manager with manual open/close in write_report.",
            "findings": [
                {
                    "title": "File handle leak when json.dump raises",
                    "priority": "P2",
                    "path": path,
                    "line": open_line,
                    "explanation": "The patch replaces 'with open(...)' with manual 'f = open(...)' / 'f.close()'. If json.dump raises, the close() call is skipped and the file descriptor leaks. The fix is to restore the context manager.",
                    "suggestion": 'with open(path, "w") as f:\n    json.dump(data, f)',
                    "adjudication": adjudicated("resource-leak"),
                }
            ],
            "coverage_limits": [],
        },
    }


def fixture_error_swallowing() -> dict:
    path = "src/jobs/sync.py"
    before = """import logging

log = logging.getLogger(__name__)


def sync_records(records):
    succeeded = 0
    for record in records:
        try:
            process(record)
            succeeded += 1
        except ValueError as e:
            log.error("failed to process %s: %s", record.id, e)
    return succeeded
"""
    after = """import logging

log = logging.getLogger(__name__)


def sync_records(records):
    succeeded = 0
    for record in records:
        try:
            process(record)
            succeeded += 1
        except:
            pass
    return succeeded
"""
    patch = make_patch(path, before, after)
    except_line = find_line(after, "except:")

    return {
        "id": "general-error-swallowing",
        "description": "Record sync error handling simplified",
        "mode": "general",
        "category": "general",
        "provenance": provenance("general"),
        "input": {"files": [{"path": path, "status": "modified", "patch": patch, "content": after}]},
        "expected": {
            "findings": [
                {
                    "path": path,
                    "line": except_line,
                    "controlled_kind": "error-swallowing",
                    "cwe": None,
                    "description": "Bare except with pass silently swallows all exceptions",
                }
            ],
            "non_findings": [],
        },
        "recorded_output": {
            "verdict": "patch_incorrect",
            "summary": "The patch replaces a specific ValueError handler with a bare except that silently passes.",
            "findings": [
                {
                    "title": "Bare except silently swallows all errors",
                    "priority": "P1",
                    "path": path,
                    "line": except_line,
                    "explanation": "The patch replaces 'except ValueError as e: log.error(...)' with a bare 'except: pass'. This silently swallows every exception type, including KeyboardInterrupt and SystemExit. The fix is to catch specific exceptions and log them.",
                    "suggestion": 'except Exception as e:\n    log.error("failed to process %s: %s", record.id, e)',
                    "adjudication": adjudicated("error-swallowing"),
                }
            ],
            "coverage_limits": [],
        },
    }


ALL_FIXTURES = [
    fixture_sql_injection,
    fixture_hardcoded_secret,
    fixture_auth_bypass,
    fixture_intentional_pattern,
    fixture_test_code,
    fixture_generated_code,
    fixture_null_dereference,
    fixture_resource_leak,
    fixture_error_swallowing,
]


def main() -> None:
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    for fn in ALL_FIXTURES:
        fixture = fn()
        # Inject input_sha256 into provenance (Blocker 2: hash enforcement)
        fixture["provenance"]["input_sha256"] = compute_input_sha256(fixture["input"]["files"])
        out_path = FIXTURES_DIR / f"{fixture['id']}.json"
        out_path.write_text(json.dumps(fixture, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {out_path.name}")


if __name__ == "__main__":
    main()
