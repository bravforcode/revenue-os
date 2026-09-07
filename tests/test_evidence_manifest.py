from __future__ import annotations

import json
from copy import deepcopy

import pytest

from scripts.evidence_manifest import REQUIRED_IDS, main, validate_manifest


def _manifest(*, statuses: str = "pending") -> dict:
    return {
        "schema_version": 1,
        "run_id": "local-proof-2026-09-08",
        "created_at": "2026-09-08T00:00:00Z",
        "environment": "production_candidate",
        "entries": [
            {
                "id": entry_id,
                "status": statuses,
                "evidence_refs": [f"evidence/{entry_id}.md"] if statuses == "passed" else [],
                "owner": "operator@example.invalid",
                "operator_signoff": statuses == "passed",
                "notes": "local evidence pointer only",
            }
            for entry_id in REQUIRED_IDS
        ],
    }


def test_pending_manifest_is_structurally_valid_but_not_strict_ready():
    result = validate_manifest(_manifest())
    assert result["ok"] is True
    assert result["summary"] == {"required_total": 8, "passed": 0, "pending": 8, "blocked": 0}
    assert validate_manifest(_manifest(), strict=True)["ok"] is False


def test_complete_signed_manifest_passes_strict_mode():
    result = validate_manifest(_manifest(statuses="passed"), strict=True)
    assert result["ok"] is True
    assert result["errors"] == []


def test_missing_and_duplicate_ids_are_rejected():
    manifest = _manifest()
    manifest["entries"] = manifest["entries"][:-1]
    manifest["entries"].append(deepcopy(manifest["entries"][0]))
    result = validate_manifest(manifest)
    codes = {error["code"] for error in result["errors"]}
    assert "duplicate_entry_id" in codes
    assert any(code.startswith("missing_required_entry:") for code in codes)


def test_malformed_top_level_schema_is_rejected_without_value_echo():
    result = validate_manifest({"schema_version": 99, "entries": "nope"})
    assert result["ok"] is False
    assert {error["code"] for error in result["errors"]} >= {
        "unsupported_schema_version",
        "required_nonblank_string",
        "required_array",
    }


def test_secret_like_values_are_rejected_without_echoing_secret():
    manifest = _manifest()
    manifest["entries"][0]["notes"] = "api_key=sk_live_never-put-this-here"
    result = validate_manifest(manifest)
    assert result["ok"] is False
    assert any(error["code"] == "secret_like_value" for error in result["errors"])
    assert "sk_live" not in str(result)


def test_secret_like_dictionary_keys_are_rejected_without_echoing_key():
    manifest = _manifest()
    manifest["extra"] = {"sk_live_sensitive": "password=x"}
    result = validate_manifest(manifest)
    assert result["ok"] is False
    assert "sk_live_sensitive" not in str(result)
    assert "password=x" not in str(result)
    assert sum(error["code"] == "secret_like_value" for error in result["errors"]) == 2


def test_unhashable_environment_and_status_return_errors_instead_of_crashing():
    manifest = _manifest()
    manifest["environment"] = ["production_candidate"]
    manifest["entries"][0]["status"] = {"passed": True}
    result = validate_manifest(manifest)
    codes = {error["code"] for error in result["errors"]}
    assert {"invalid_environment", "invalid_status"} <= codes


def test_absolute_and_control_character_refs_are_rejected():
    manifest = _manifest()
    manifest["entries"][0]["evidence_refs"] = ["C:\\secrets\\proof.json", "evidence/bad\nref"]
    result = validate_manifest(manifest)
    assert result["ok"] is False
    assert sum(error["code"] == "unsafe_evidence_ref" for error in result["errors"]) == 2


@pytest.mark.parametrize(
    "ref",
    ["https://operator:password@example.com/proof", "HtTp://example.com/proof", "https://"],
)
def test_unsafe_https_refs_are_rejected(ref):
    manifest = _manifest()
    manifest["entries"][0]["evidence_refs"] = [ref]
    result = validate_manifest(manifest)
    assert any(error["code"] == "unsafe_evidence_ref" for error in result["errors"])


def test_valid_https_ref_is_allowed():
    manifest = _manifest()
    manifest["entries"][0]["evidence_refs"] = ["https://evidence.example.invalid/proof/1"]
    assert validate_manifest(manifest)["ok"] is True


@pytest.mark.parametrize("raw", [b"\xff", b"{"])
def test_cli_unreadable_or_invalid_json_is_deterministic(tmp_path, capsys, raw):
    path = tmp_path / "manifest.json"
    path.write_bytes(raw)
    assert main([str(path)]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["errors"] == [{"path": "$.manifest", "code": "unreadable_or_invalid_json"}]


def test_passed_entry_requires_a_reference():
    manifest = _manifest()
    entry = manifest["entries"][0]
    entry["status"] = "passed"
    entry["operator_signoff"] = True
    result = validate_manifest(manifest)
    assert {error["code"] for error in result["errors"]} >= {"passed_requires_evidence_ref"}


def test_paid_proof_rejects_test_or_generated_checkout_artifact():
    manifest = _manifest(statuses="passed")
    paid = next(entry for entry in manifest["entries"] if entry["id"] == "paid_design_partner")
    paid["evidence_refs"] = ["evidence/stripe/cs_test_123.json"]
    result = validate_manifest(manifest, strict=True)
    assert "test_or_generated_payment_artifact" in {error["code"] for error in result["errors"]}
