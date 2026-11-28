"""Stage G issue #66: ``list_accessible_decks`` self-only deck discovery (ADR-021).

Seams under test:
  1. ``KeyValueStateMachine.list_accessible_decks`` — the deterministic projection
     of every deck where the caller's role is not NONE.
  2. ``App.on_request`` — leader binding, bearer admission and ReadIndex fencing,
     shared with every other protected read.
  3. ``spec`` — the per-deck reference model of one deck's listing entry.
"""

from __future__ import annotations

import unittest
from uuid import uuid4

import pytest

import state_machine
from command_dto import CommandEnvelopeDTO, PROTECTED_READ_OPERATIONS
from stage_e_raft_harness import publish_empty_deck_command
from test_stage_f_grants_and_permissions import _GrantFixture, _grant_cmd, _publish_v3, _revoke_cmd
from test_stage_f_protected_reads import ProtectedReadHarness, _model_v3_deck


ENTRY_FIELDS = {"deck_id", "name", "owner_user_id", "effective_access", "access_version", "deck_version"}


def _list(fx: _GrantFixture, user_id: str) -> dict:
    return fx.machine.list_accessible_decks(actor_user_id=user_id, applied_index=42)


def _publish_named(fx: _GrantFixture, name: str, *, deck_id: str | None = None) -> str:
    command = _publish_v3(fx.owner_id, fx.owner_client, fx.owner_cred, deck_id=deck_id)
    raw = command.model_dump(mode="json")
    raw["payload"]["presentation"]["metadata"]["name"] = name
    assert fx.apply(CommandEnvelopeDTO.model_validate(raw)).status == "PUBLISHED"
    return str(command.deck_id)


# ---------------------------------------------------------------------------
# State machine projection
# ---------------------------------------------------------------------------

def test_operation_is_a_protected_read():
    assert "list_accessible_decks" in PROTECTED_READ_OPERATIONS


def test_owner_lists_own_deck_with_exactly_the_documented_fields():
    fx = _GrantFixture()
    listing = _list(fx, fx.owner_id)
    assert listing["status"] == "OK"
    assert listing["applied_index"] == 42
    assert listing["truncated"] is False
    [entry] = listing["decks"]
    assert set(entry) == ENTRY_FIELDS
    assert entry == {
        "deck_id": fx.deck_id, "name": "Deck", "owner_user_id": fx.owner_id,
        "effective_access": "OWNER", "access_version": 0, "deck_version": entry["deck_version"],
    }


def test_caller_without_roles_gets_an_empty_list_like_a_caller_with_no_decks_at_all():
    fx = _GrantFixture()
    stranger = _list(fx, fx.other_id)
    nobody = _list(fx, str(uuid4()))
    assert stranger == nobody == {"status": "OK", "applied_index": 42, "decks": [], "truncated": False}


def test_grant_update_and_revoke_drive_the_participant_listing():
    fx = _GrantFixture()
    assert fx.apply(_grant_cmd(fx.deck_id, fx.owner_id, fx.owner_client, fx.owner_cred,
                               fx.other_id, "VIEW", 0)).status == "ACCESS_GRANTED"
    [viewed] = _list(fx, fx.other_id)["decks"]
    assert (viewed["deck_id"], viewed["effective_access"], viewed["access_version"]) == (fx.deck_id, "VIEW", 1)
    assert viewed["owner_user_id"] == fx.owner_id

    assert fx.apply(_grant_cmd(fx.deck_id, fx.owner_id, fx.owner_client, fx.owner_cred,
                               fx.other_id, "EDIT", 1)).status == "ACCESS_UPDATED"
    [edited] = _list(fx, fx.other_id)["decks"]
    assert (edited["effective_access"], edited["access_version"]) == ("EDIT", 2)

    assert fx.apply(_revoke_cmd(fx.deck_id, fx.owner_id, fx.owner_client, fx.owner_cred,
                                fx.other_id, 2)).status == "ACCESS_REVOKED"
    assert _list(fx, fx.other_id) == _list(fx, str(uuid4()))
    # The owner's own entry reflects the access revision without exposing the roster.
    [owned] = _list(fx, fx.owner_id)["decks"]
    assert owned["access_version"] == 3
    assert "grants" not in owned


def test_quarantined_legacy_decks_never_appear():
    fx = _GrantFixture()
    legacy_id = str(uuid4())
    fx.apply(publish_empty_deck_command(legacy_id))
    for user_id in (fx.owner_id, fx.other_id):
        assert legacy_id not in {entry["deck_id"] for entry in _list(fx, user_id)["decks"]}


def test_entries_sort_by_name_then_deck_id():
    fx = _GrantFixture()
    low, high = sorted(str(uuid4()) for _ in range(2))
    _publish_named(fx, "Alpha", deck_id=high)
    _publish_named(fx, "Alpha", deck_id=low)
    _publish_named(fx, "Zeta")
    names = [(entry["name"], entry["deck_id"]) for entry in _list(fx, fx.owner_id)["decks"]]
    assert names == sorted(names)
    assert names[:2] == [("Alpha", low), ("Alpha", high)]
    assert names[-1][0] == "Zeta"


def test_listing_is_capped_and_reports_truncation(monkeypatch):
    fx = _GrantFixture()
    for name in ("B", "C"):
        _publish_named(fx, name)
    monkeypatch.setattr(state_machine, "MAX_ACCESSIBLE_DECKS", 2)
    listing = _list(fx, fx.owner_id)
    assert listing["truncated"] is True
    assert [entry["name"] for entry in listing["decks"]] == ["B", "C"]
    monkeypatch.setattr(state_machine, "MAX_ACCESSIBLE_DECKS", 3)
    assert _list(fx, fx.owner_id)["truncated"] is False


# ---------------------------------------------------------------------------
# Reference model
# ---------------------------------------------------------------------------

def test_reference_model_lists_one_deck_entry_per_role():
    import spec

    fx = _GrantFixture()
    state, deck_id, _ = _model_v3_deck(fx.owner_id)
    _, owned = spec.apply(state, "list_accessible_decks", {"actor_user_id": fx.owner_id})
    assert owned["status"] == "OK" and owned["truncated"] is False
    [entry] = owned["decks"]
    assert set(entry) == ENTRY_FIELDS
    assert (entry["deck_id"], entry["effective_access"]) == (deck_id, "OWNER")
    _, hidden = spec.apply(state, "list_accessible_decks", {"actor_user_id": fx.other_id})
    _, missing = spec.apply(None, "list_accessible_decks", {"actor_user_id": fx.other_id})
    assert hidden == missing == {"status": "OK", "decks": [], "truncated": False}


# ---------------------------------------------------------------------------
# Replica pipeline
# ---------------------------------------------------------------------------

class AccessibleDeckAppTests(ProtectedReadHarness, unittest.TestCase):
    def _grant(self, replica, owner: str, deck_id: str, level: str, expected: int) -> None:
        granted = self._commit(replica, "grant_access", {
            "deck_id": deck_id, "target_user_id": self.other_id,
            "access_level": level, "expected_access_version": expected,
        }, owner)
        self.assertIn(granted["result"]["status"], {"ACCESS_GRANTED", "ACCESS_UPDATED"}, granted)

    def test_listing_waits_for_a_fresh_read_index_and_appends_nothing(self) -> None:
        replica = self._leader()
        owner = self._login(replica, self.owner_id)
        deck_id, _ = self._publish(replica, owner)
        log_length = len(replica.engine.state.raft.log)

        immediate, done, response = self._start_read(replica, "list_accessible_decks", {}, owner)
        self.assertIsNone(immediate, "the listing must wait for a fresh ReadIndex")
        self.assertFalse(done.is_set())
        self._acknowledge_read(replica)
        replica._progress_auth_work()

        self.assertTrue(done.is_set())
        result = response["result"]
        self.assertEqual(result["status"], "OK")
        self.assertEqual([(d["deck_id"], d["effective_access"]) for d in result["decks"]],
                         [(deck_id, "OWNER")])
        self.assertEqual(result["applied_index"], replica.engine.state.raft.last_applied)
        self.assertEqual(len(replica.engine.state.raft.log), log_length, "reads append no Raft entry")

    def test_follower_never_answers_from_local_state(self) -> None:
        leader = self._leader()
        owner = self._login(leader, self.owner_id)
        self._publish(leader, owner)
        follower = self._app("n2")
        follower.engine.state.fsm = leader.engine.state.fsm
        response = self._read(follower, "list_accessible_decks", {}, owner)
        self.assertIsNot(response.get("ok"), True, response)
        self.assertNotIn("result", response)

    def test_missing_bearer_requires_reauthentication(self) -> None:
        replica = self._leader()
        owner = self._login(replica, self.owner_id)
        self.assertEqual(self._read(replica, "list_accessible_decks", {}, owner, bearer=False),
                         {"ok": False, "error": "REAUTH_REQUIRED"})
        self.assertEqual(
            self._read(replica, "list_accessible_decks", {}, owner, token="not-a-real-bearer"),
            {"ok": False, "error": "REAUTH_REQUIRED"},
        )

    def test_arguments_are_rejected_before_any_read_index(self) -> None:
        replica = self._leader()
        owner = self._login(replica, self.owner_id)
        deck_id, _ = self._publish(replica, owner)
        immediate, done, _ = self._start_read(replica, "list_accessible_decks", {"deck_id": deck_id}, owner)
        self.assertEqual(immediate, {"ok": True, "result": {"status": "INVALID_REQUEST"}})
        self.assertFalse(done.is_set())

    def test_listing_follows_committed_grants_and_revocation(self) -> None:
        replica = self._leader()
        owner = self._login(replica, self.owner_id)
        other = self._login(replica, self.other_id)
        deck_id, _ = self._publish(replica, owner)
        empty = self._read(replica, "list_accessible_decks", {}, other)["result"]
        self.assertEqual(empty["decks"], [])

        self._grant(replica, owner, deck_id, "VIEW", 0)
        shared = self._read(replica, "list_accessible_decks", {}, other)["result"]
        self.assertEqual([(d["deck_id"], d["effective_access"]) for d in shared["decks"]],
                         [(deck_id, "VIEW")])

        revoked = self._commit(replica, "revoke_access", {
            "deck_id": deck_id, "target_user_id": self.other_id, "expected_access_version": 1,
        }, owner)
        self.assertEqual(revoked["result"]["status"], "ACCESS_REVOKED")
        after = self._read(replica, "list_accessible_decks", {}, other)["result"]
        self.assertEqual(after["decks"], [])
        self.assertEqual(set(after) - {"applied_index"}, set(empty) - {"applied_index"})

    def test_bearer_never_reaches_the_event_log(self) -> None:
        replica = self._leader()
        owner = self._login(replica, self.owner_id)
        self._read(replica, "list_accessible_decks", {}, owner)
        events = (self.run_dir / "n1" / "events.log").read_text()
        self.assertNotIn(self.tokens[owner], events)


@pytest.mark.integration
def test_stage_g_ui_gateway_live_scenario_passes_on_a_clean_cluster():
    """#73 acceptance: sharing, locks, offline, revocation, review and failover through the gateway."""
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    completed = subprocess.run([sys.executable, str(root / "scenarios" / "run_stage_f.py"),
                                "--scenario", "stage_g_ui_gateway"], cwd=root,
                               capture_output=True, text=True, timeout=600)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "[stage_g_ui_gateway] PASSED" in completed.stdout


@pytest.mark.integration
def test_stage_g_deck_listing_live_scenario_passes_on_a_clean_cluster():
    """Grant, leader failover and revocation drive Santiago's listing on three replicas."""
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    completed = subprocess.run([sys.executable, str(root / "scenarios" / "run_stage_f.py"),
                                "--scenario", "stage_g_deck_listing"], cwd=root,
                               capture_output=True, text=True, timeout=600)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "[stage_g_deck_listing] PASSED" in completed.stdout


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])
