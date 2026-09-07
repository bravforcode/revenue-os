"""
test_sea_audit_event_names.py — guards against dead audit events.

The 20 events in core.sea.audit_chain.ALL_EVENTS are the single source of
truth. This test ensures that:
  - every event has a literal reference somewhere in the code
  - every distinct event string we found in the code is in the registry

It is intentionally a string-grep test (not an import test) because some
events are referenced by string only (e.g. inside SQL or JSON payloads).
"""
from __future__ import annotations

import re
from pathlib import Path

from core.sea.audit_chain import ALL_EVENTS

REPO_ROOT = Path(__file__).resolve().parent.parent


def _all_python_files():
    return list(REPO_ROOT.glob("**/*.py"))


def _scan_event_mentions():
    """Return the set of event-like strings (snake_case.dot.case) that
    appear as STRING LITERALS in any .py file under the repo. We restrict
    the regex to quoted strings so that Pydantic Field names like
    `approval.id` are not misread as audit event names.
    """
    # Match `head.tail` only when it appears inside a string literal
    # (single or double quotes). The capture group captures the dot-name.
    pattern = re.compile(r"""['"]([a-z_]+\.[a-z_]+)['"]""")
    mentions: set[str] = set()
    for path in _all_python_files():
        if any(part in path.parts for part in (".venv", "build", "dist", "__pycache__")):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in pattern.findall(text):
            head, _, _ = m.partition(".")
            if head in {"recommendation", "approval", "action", "import", "attribution",
                         "late_attribution", "pii", "pricing", "stage_gate", "idempotency"}:
                mentions.add(m)
    return mentions


def test_all_registered_events_are_referenced_in_code():
    """Every event in ALL_EVENTS must appear as a literal somewhere in the
    code. This catches dead events that nobody emits."""
    text = ""
    for path in _all_python_files():
        if any(part in path.parts for part in (".venv", "build", "dist", "__pycache__")):
            continue
        try:
            text += path.read_text(encoding="utf-8", errors="ignore") + "\n"
        except OSError:
            continue
    missing = [ev for ev in ALL_EVENTS if ev not in text]
    assert not missing, f"audit events with no code reference (dead events): {missing}"


def test_event_mentions_match_registry():
    """Every audit-event-shaped string in the code is in ALL_EVENTS. This
    catches typos that would silently produce orphan events.

    Pre-existing audit events emitted by the legacy approval/telegram/etc
    services (e.g. ``approval.approved``, ``approval.rejected``) pre-date
    the SEA scope and are explicitly out of Phase 0 scope. We whitelist
    them here so this test only guards against SEA-scope drift.
    """
    mentions = _scan_event_mentions()
    known = set(ALL_EVENTS)
    # Add the one Phase 0 stub event that is not in the public taxonomy
    # (it documents the refusal-to-write path).
    known.add("pii.write_refused_phase0")
    # Pre-existing audit events emitted by the legacy approval / telegram
    # services. Phase 0 does not change these names; Phase 1+ may unify.
    pre_existing = {
        "approval.approved",
        "approval.rejected",
        # Auto-approve policy (services/approval_service.py) emits from the
        # same service family — same scope exemption.
        "approval.auto_approved",
    }
    orphan = (mentions - known) - pre_existing
    assert not orphan, f"orphan audit-event strings not in ALL_EVENTS: {orphan}"
