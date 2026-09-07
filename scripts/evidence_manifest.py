"""Validate a local, evidence-first production-readiness manifest.

This module deliberately does not call a provider, database, filesystem API, or
network service.  It checks the shape and safety of operator-recorded evidence
pointers only.  A structurally valid manifest is not proof that a provider,
payment, migration, or deployment actually succeeded.

Usage::

    python scripts/evidence_manifest.py docs/evidence/manifest.example.json
    python scripts/evidence_manifest.py path/to/manifest.json --strict

The default mode is useful while collecting evidence.  ``--strict`` is the
release go/no-go check and requires every required gate to be passed and signed
by an operator.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from urllib.parse import urlsplit

SCHEMA_VERSION = 1
ENVIRONMENTS = {"staging", "production_candidate"}
STATUSES = {"pending", "passed", "blocked"}
REQUIRED_IDS = (
    "branch_review",
    "backup_restore",
    "migration_dry_run",
    "production_config",
    "billing_provider",
    "paid_design_partner",
    "evidence_capture",
    "staged_enablement",
)

# These patterns are intentionally conservative.  The validator should stop a
# manifest from becoming a secret transport, but it must not print the matched
# value in an error message.
_SECRET_PATTERNS = (
    re.compile(r"sk_(?:live|test)_[A-Za-z0-9]+", re.IGNORECASE),
    re.compile(r"rk_(?:live|test)_[A-Za-z0-9]+", re.IGNORECASE),
    re.compile(r"whsec_[A-Za-z0-9]+", re.IGNORECASE),
    re.compile(r"\bBearer\s+\S+", re.IGNORECASE),
    re.compile(r"-----BEGIN(?: [A-Z0-9]+)? PRIVATE KEY-----"),
    re.compile(r"\bpassword\s*=", re.IGNORECASE),
    re.compile(r"\bapi[_-]?key\s*=", re.IGNORECASE),
)
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_SAFE_KEY = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_TEST_ARTIFACT_PATTERNS = (
    re.compile(r"cs_test_", re.IGNORECASE),
    re.compile(r"sk_test_", re.IGNORECASE),
    re.compile(r"test_checkout", re.IGNORECASE),
    re.compile(r"generated_checkout", re.IGNORECASE),
)


def _error(errors: list[dict[str, str]], path: str, code: str) -> None:
    errors.append({"path": path, "code": code})


def _path_key(key: object) -> str:
    """Keep diagnostic paths useful without echoing arbitrary dictionary keys."""
    if not isinstance(key, str) or not _SAFE_KEY.fullmatch(key):
        return "<key>"
    if _CONTROL_CHARS.search(key) or any(pattern.search(key) for pattern in _SECRET_PATTERNS):
        return "<key>"
    return key


def _walk_strings(value: Any, path: str = "$") -> list[tuple[str, str]]:
    """Return (path, string) pairs without exposing values in diagnostics."""
    if isinstance(value, str):
        return [(path, value)]
    if isinstance(value, dict):
        pairs: list[tuple[str, str]] = []
        for key, item in value.items():
            child = f"{path}.{_path_key(key)}"
            # Scan keys as well as values, but always use a sanitized path.
            if isinstance(key, str):
                pairs.append((child, key))
            pairs.extend(_walk_strings(item, child))
        return pairs
    if isinstance(value, list):
        pairs = []
        for index, item in enumerate(value):
            pairs.extend(_walk_strings(item, f"{path}[{index}]"))
        return pairs
    return []


def _safe_relative_ref(value: str) -> bool:
    """Return whether a pointer is relative, opaque, or an HTTPS URL."""
    if not value or _CONTROL_CHARS.search(value):
        return False
    if "://" in value:
        try:
            parsed = urlsplit(value)
        except ValueError:
            return False
        if parsed.scheme.lower() != "https" or not parsed.hostname:
            return False
        return parsed.username is None and parsed.password is None
    # Reject both Windows and POSIX absolute paths, including UNC paths.
    if PureWindowsPath(value).is_absolute() or PurePosixPath(value).is_absolute():
        return False
    if value.startswith(("\\\\", "/")):
        return False
    return True


def _summary(entries: list[Any]) -> dict[str, int]:
    counts = {"required_total": len(REQUIRED_IDS), "passed": 0, "pending": 0, "blocked": 0}
    for entry in entries:
        status = entry.get("status") if isinstance(entry, dict) else None
        if isinstance(status, str) and status in {"passed", "pending", "blocked"}:
            counts[status] += 1
    return counts


def validate_manifest(data: object, *, strict: bool = False) -> dict[str, Any]:
    """Validate a manifest and return deterministic, non-secret diagnostics."""
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    # Scan before schema processing so a malformed manifest cannot be used to
    # smuggle a secret into an error or warning.  Only paths and stable codes
    # are returned.
    for path, value in _walk_strings(data):
        if any(pattern.search(value) for pattern in _SECRET_PATTERNS):
            _error(errors, path, "secret_like_value")

    if not isinstance(data, dict):
        _error(errors, "$", "manifest_must_be_object")
        return {
            "ok": False,
            "strict": strict,
            "errors": errors,
            "warnings": warnings,
            "summary": _summary([]),
        }

    if data.get("schema_version") != SCHEMA_VERSION:
        _error(errors, "$.schema_version", "unsupported_schema_version")

    run_id = data.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip():
        _error(errors, "$.run_id", "required_nonblank_string")

    created_at = data.get("created_at")
    if not isinstance(created_at, str) or not created_at.strip():
        _error(errors, "$.created_at", "required_iso8601_timestamp")
    else:
        try:
            datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        except ValueError:
            _error(errors, "$.created_at", "invalid_iso8601_timestamp")

    if not isinstance(data.get("environment"), str) or data.get("environment") not in ENVIRONMENTS:
        _error(errors, "$.environment", "invalid_environment")

    entries = data.get("entries")
    if not isinstance(entries, list):
        _error(errors, "$.entries", "required_array")
        entries = []

    seen: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for index, raw in enumerate(entries):
        path = f"$.entries[{index}]"
        if not isinstance(raw, dict):
            _error(errors, path, "entry_must_be_object")
            continue
        entry_id = raw.get("id")
        if not isinstance(entry_id, str) or not entry_id.strip():
            _error(errors, f"{path}.id", "required_nonblank_string")
            entry_id = f"<entry-{index}>"
        elif entry_id in seen:
            _error(errors, f"{path}.id", "duplicate_entry_id")
        else:
            seen.add(entry_id)

        status = raw.get("status")
        if not isinstance(status, str) or status not in STATUSES:
            _error(errors, f"{path}.status", "invalid_status")

        refs = raw.get("evidence_refs")
        if not isinstance(refs, list):
            _error(errors, f"{path}.evidence_refs", "required_array")
            refs = []
        for ref_index, ref in enumerate(refs):
            ref_path = f"{path}.evidence_refs[{ref_index}]"
            if not isinstance(ref, str) or not ref.strip():
                _error(errors, ref_path, "nonblank_string_required")
            elif not _safe_relative_ref(ref):
                _error(errors, ref_path, "unsafe_evidence_ref")

        owner = raw.get("owner")
        if not isinstance(owner, str) or not owner.strip():
            _error(errors, f"{path}.owner", "required_nonblank_string")
        if not isinstance(raw.get("operator_signoff"), bool):
            _error(errors, f"{path}.operator_signoff", "boolean_required")
        if not isinstance(raw.get("notes"), str):
            _error(errors, f"{path}.notes", "string_required")

        entry = {
            "id": entry_id,
            "status": status,
            "evidence_refs": refs,
            "owner": owner,
            "operator_signoff": raw.get("operator_signoff"),
            "notes": raw.get("notes"),
        }
        normalized.append(entry)
        if status == "passed" and not refs:
            _error(errors, f"{path}.evidence_refs", "passed_requires_evidence_ref")
        if status == "passed" and entry_id == "paid_design_partner":
            if any(any(pattern.search(ref) for pattern in _TEST_ARTIFACT_PATTERNS) for ref in refs if isinstance(ref, str)):
                _error(errors, f"{path}.evidence_refs", "test_or_generated_payment_artifact")

    missing = [entry_id for entry_id in REQUIRED_IDS if entry_id not in seen]
    for entry_id in missing:
        _error(errors, "$.entries", f"missing_required_entry:{entry_id}")

    if strict:
        for index, entry in enumerate(normalized):
            if entry["id"] not in REQUIRED_IDS:
                continue
            path = f"$.entries[{index}]"
            if entry["status"] != "passed":
                _error(errors, f"{path}.status", "strict_requires_passed")
            if not entry["evidence_refs"]:
                _error(errors, f"{path}.evidence_refs", "strict_requires_evidence_ref")
            if entry["operator_signoff"] is not True:
                _error(errors, f"{path}.operator_signoff", "strict_requires_operator_signoff")

    if not strict:
        warnings.append({"code": "non_strict_manifest", "message": "pending/blocked gates are allowed; no go/no-go decision"})
    warnings.append({"code": "pointer_only", "message": "evidence_refs are operator-recorded pointers; this tool does not verify provider, payment, database, or deployment state"})

    summary = _summary(normalized)
    return {
        "ok": not errors,
        "strict": strict,
        "errors": errors,
        "warnings": warnings,
        "summary": summary,
    }


def _load(path: Path) -> object:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--strict", action="store_true", help="require every gate to be passed and signed")
    args = parser.parse_args(argv)
    try:
        result = validate_manifest(_load(args.manifest), strict=args.strict)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        result = {
            "ok": False,
            "strict": args.strict,
            "errors": [{"path": "$.manifest", "code": "unreadable_or_invalid_json"}],
            "warnings": [],
            "summary": _summary([]),
        }
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
