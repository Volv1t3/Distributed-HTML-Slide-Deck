"""Stage G issue #67: UI gateway core (ADR-020) with a fake cluster transport."""

from __future__ import annotations

import copy
import http.client
import json
from pathlib import Path
import socket
import stat
import tempfile
import threading
import time
import unittest
from uuid import uuid4

import ui_gateway
from ui_gateway import Gateway, make_server, public


SOFIA = ("sofia@example.test", "11111111-1111-4111-8111-111111111111")
SANTIAGO = ("santiago@example.test", "44444444-4444-4444-8444-444444444444")
SECRET_TOKEN = "bearer-" + "x" * 40


class FakeClient:
    """Stands in for ``AuthenticatedClient``; scripts per-call responses."""

    instances: list["FakeClient"] = []
    login_script: list[dict] = []
    logout_script: list[dict] = []
    call_script: list[dict] = []
    applied = 0
    receipt_status = "OUTCOME_UNKNOWN"
    # Fake committed deck state: deck_id -> {"name", "owner_user_id", "grants", ...}.
    decks: dict[str, dict] = {}

    def __init__(self, client_dir, nodes, history_path):
        self.client_dir, self.nodes, self.history_path = Path(client_dir), nodes, Path(history_path)
        self.client_dir.mkdir(parents=True, exist_ok=True)
        self.logins: list[tuple[str, str]] = []
        self.logouts: list[str] = []
        self.calls: list[tuple[str, str, dict]] = []
        self.user_id: str | None = None
        self.client_id = str(uuid4())
        FakeClient.instances.append(self)

    @property
    def current_user_id(self):
        return self.user_id

    def register_deck_gate(self, user_id, deck_id, gate):
        pass

    # Same contract as AuthenticatedClient's local drafts (ADR-012).
    def _draft_path(self, deck_id):
        return self.client_dir / "drafts" / f"{deck_id}.json"

    def create_draft(self, presentation):
        from command_dto import PresentationSnapshotV3DTO
        if self.user_id is None:
            raise PermissionError("a signed-in account is required for a local draft")
        draft = copy.deepcopy(presentation)
        draft["metadata"]["owner_user_id"] = self.user_id
        validated = PresentationSnapshotV3DTO.model_validate(draft).model_dump(mode="json")
        path = self._draft_path(validated["metadata"]["deck_id"])
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(validated))
        return validated

    def load_draft(self, deck_id):
        draft = json.loads(self._draft_path(deck_id).read_text())
        if draft["metadata"]["owner_user_id"] != self.user_id:
            raise PermissionError("local draft belongs to another account")
        return draft

    def update_draft(self, deck_id, changes):
        from command_dto import PresentationSnapshotV3DTO
        draft = self.load_draft(deck_id)
        for key, value in changes.items():
            if key == "slides":
                draft["slides"] = value
            else:
                draft["metadata"][key] = value
        validated = PresentationSnapshotV3DTO.model_validate(draft).model_dump(mode="json")
        self._draft_path(deck_id).write_text(json.dumps(validated))
        return validated

    def publish_draft(self, deck_id, request_id):
        return self.call(request_id, "publish_deck", {"presentation": self.load_draft(deck_id)})

    def call(self, request_id, op, args, **kwargs):
        # Real responses are freshly decoded JSON; never hand out fake state by reference.
        return copy.deepcopy(self._call(request_id, op, args))

    def _call(self, request_id, op, args):
        self.calls.append((request_id, op, args))
        if FakeClient.call_script:
            return FakeClient.call_script.pop(0)
        if op == "list_accessible_decks":
            entries = []
            for deck_id, deck in FakeClient.decks.items():
                role = "OWNER" if deck["owner_user_id"] == self.user_id else deck["grants"].get(self.user_id)
                if role:
                    entries.append({"deck_id": deck_id, "name": deck["name"],
                                    "owner_user_id": deck["owner_user_id"], "effective_access": role,
                                    "access_version": len(deck["grants"]), "deck_version": 1})
            entries.sort(key=lambda entry: (entry["name"], entry["deck_id"]))
            return {"ok": True, "result": {"status": "OK", "applied_index": 9, "decks": entries,
                                           "truncated": False, "access_token": SECRET_TOKEN}}
        if op == "publish_deck":
            metadata = args["presentation"]["metadata"]
            FakeClient.decks[metadata["deck_id"]] = {"name": metadata["name"],
                                                     "owner_user_id": metadata["owner_user_id"],
                                                     "grants": {}, "width_px": metadata["width_px"],
                                                     "height_px": metadata["height_px"],
                                                     "slides": args["presentation"]["slides"], "locks": {}}
            return {"ok": True, "result": {"status": "PUBLISHED"}}
        if op in {"get_deck_preview", "get_slide", "read_lock_status"}:
            FakeClient.applied += 1
            deck = FakeClient.decks.get(args["deck_id"])
            role = None if deck is None else (
                "OWNER" if deck["owner_user_id"] == self.user_id else deck["grants"].get(self.user_id))
            if role is None:
                return {"ok": True, "result": {"status": "ACCESS_DENIED"}}
            applied = FakeClient.applied
            if op == "get_deck_preview":
                return {"ok": True, "result": {
                    "status": "OK", "applied_index": applied, "deck_id": args["deck_id"], "schema_version": 3,
                    "deck_version": deck.get("deck_version", 1),
                    "deck_settings_version": deck.get("deck_settings_version", 0),
                    "metadata": {"deck_id": args["deck_id"], "name": deck["name"], "owner_session_id": "s",
                                 "owner_user_id": deck["owner_user_id"], "width_px": deck["width_px"],
                                 "height_px": deck["height_px"]},
                    "slide_ids": [slide["metadata"]["slide_id"] for slide in deck["slides"]],
                    "effective_access": role, "access_version": len(deck["grants"]) + deck.get("bumps", 0)}}
            if op == "get_slide":
                slide = next((sl for sl in deck["slides"] if sl["metadata"]["slide_id"] == args["slide_id"]), None)
                if slide is None:
                    return {"ok": True, "result": {"status": "NOT_FOUND", "applied_index": applied}}
                return {"ok": True, "result": {"status": "OK", "applied_index": applied, "deck_id": args["deck_id"],
                                               "deck_version": 1, "slide": slide}}
            return {"ok": True, "result": {"status": "OK", "applied_index": applied, "deck_id": args["deck_id"],
                                           "element_id": args["element_id"], "element_version": 1,
                                           "lock": deck["locks"].get(args["element_id"])}}
        return self._mutation(op, args)

    def _role(self, deck):
        if deck is None:
            return None
        return "OWNER" if deck["owner_user_id"] == self.user_id else deck["grants"].get(self.user_id)

    def _mutation(self, op, args):
        """A small model of the cluster's editing rules (locks, fencing, versions, roles)."""
        def ok(status, value=None):
            return {"ok": True, "result": {"status": status, "value": value or {}, "version": None, "details": {}}}
        deck = FakeClient.decks.get(args.get("deck_id"))
        role = self._role(deck)
        if op == "query_grants":
            FakeClient.applied += 1
            if role is None:
                return {"ok": True, "result": {"status": "OK", "effective_access": "NONE"}}
            return {"ok": True, "result": {"status": "OK", "effective_access": role, "deck_id": args["deck_id"],
                                           "access_version": len(deck["grants"]) + deck.get("bumps", 0),
                                           "applied_index": FakeClient.applied}}
        if op in {"query_access_state", "resolve_registered_user", "grant_access", "revoke_access"}:
            if role != "OWNER":
                return {"ok": True, "result": {"status": "ACCESS_DENIED"}}
            version = len(deck["grants"]) + deck.get("bumps", 0)
            if op == "query_access_state":
                return {"ok": True, "result": {"status": "OK", "deck_id": args["deck_id"], "access_version": version,
                                               "applied_index": 1, "grants": [
                                                   {"target_user_id": user, "access_level": level}
                                                   for user, level in sorted(deck["grants"].items())]}}
            if op == "resolve_registered_user":
                user = {SOFIA[0]: SOFIA[1], SANTIAGO[0]: SANTIAGO[1]}.get(args["email"].strip().lower())
                if user is None:
                    return {"ok": True, "result": {"status": "USER_NOT_FOUND"}}
                first = "Sofia" if user == SOFIA[1] else "Santiago"
                return {"ok": True, "result": {"status": "OK", "applied_index": 1, "user": {
                    "user_id": user, "first_name": first, "last_name": "X", "email": args["email"]}}}
            if args["expected_access_version"] != version:
                return ok("ACCESS_VERSION_CONFLICT", {"access_version": version})
            if op == "grant_access":
                deck["grants"][args["target_user_id"]] = args["access_level"]
                return ok("ACCESS_GRANTED", {"access_version": version + 1})
            if deck["grants"].pop(args["target_user_id"], None) is None:
                return ok("ACCESS_NOT_FOUND")
            deck["bumps"] = deck.get("bumps", 0) + 2  # revocation is an effective change too
            return ok("ACCESS_REVOKED", {"access_version": version + 1})
        if op == "query_operation_receipt":
            return {"ok": True, "result": {"status": FakeClient.receipt_status}}
        if op == "get_element":
            if role is None:
                return {"ok": True, "result": {"status": "ACCESS_DENIED"}}
            for slide in deck["slides"]:
                for element in slide["elements"]:
                    if element["element_id"] == args["element_id"]:
                        return {"ok": True, "result": {"status": "OK", "element_version": element["version"],
                                                       "element": element, "lock": deck["locks"].get(element["element_id"])}}
            return {"ok": True, "result": {"status": "NOT_FOUND"}}
        if role not in {"OWNER", "EDIT"}:
            return ok("ACCESS_DENIED")
        locks, fencing = deck["locks"], deck.setdefault("fencing", {})
        session = args.get("session_id")

        def find(element_id):
            for slide in deck["slides"]:
                for element in slide["elements"]:
                    if element["element_id"] == element_id:
                        return slide, element
            return None, None

        if op == "create_element":
            slide = next(sl for sl in deck["slides"] if sl["metadata"]["slide_id"] == args["slide_id"])
            element = {**args["element"], "version": 1, "creation_sequence": len(slide["elements"]) + 1}
            slide["elements"].append(element)
            token = fencing[element["element_id"]] = fencing.get(element["element_id"], 0) + 1
            locks[element["element_id"]] = {"session_id": session, "fencing_token": token, "lease_epoch": 0}
            return ok("CREATED_AND_LOCKED", {"element_id": element["element_id"], "fencing_token": token,
                                             "element_version": 1, "lease_epoch": 0})
        if op in {"acquire_lock", "release_lock", "update_element", "delete_element", "renew_lock"}:
            slide, element = find(args["element_id"])
            if element is None:
                return ok("NOT_FOUND")
            lock = locks.get(element["element_id"])
            if op == "acquire_lock":
                if lock and lock["session_id"] != session:
                    return ok("LOCKED", {"owner_session": lock["session_id"], "fencing_token": lock["fencing_token"]})
                if lock:
                    return ok("ALREADY_HELD", {"fencing_token": lock["fencing_token"], "lease_epoch": 0})
                token = fencing[element["element_id"]] = fencing.get(element["element_id"], 0) + 1
                locks[element["element_id"]] = {"session_id": session, "fencing_token": token, "lease_epoch": 0}
                return ok("LOCK_ACQUIRED", {"fencing_token": token, "element_version": element["version"],
                                            "lease_epoch": 0})
            if lock is None or lock["fencing_token"] != args["fencing_token"]:
                return ok("STALE_TOKEN")
            if lock["session_id"] != session:
                return ok("NOT_OWNER")
            if op == "renew_lock":
                lock["lease_epoch"] += 1
                return ok("RENEWED", {"lease_epoch": lock["lease_epoch"]})
            if op == "release_lock":
                del locks[element["element_id"]]
                return ok("RELEASED")
            if element["version"] != args["expected_version"]:
                return ok("VERSION_CONFLICT", {"element_version": element["version"],
                                               "min_commit_index": FakeClient.applied})
            if op == "update_element":
                element["configuration"].update(args["patch"])
                element["version"] += 1
                return ok("SAVED", {"element_version": element["version"]})
            slide["elements"].remove(element)
            locks.pop(element["element_id"], None)
            return ok("DELETED")
        if op in {"create_slide", "delete_slide", "reorder_slides"}:
            if args["expected_deck_version"] != deck.get("deck_version", 1):
                return ok("STRUCTURE_VERSION_CONFLICT")
            deck["deck_version"] = deck.get("deck_version", 1) + 1
            if op == "create_slide":
                deck["slides"].append(args["slide"])
                return ok("CREATED")
            if op == "delete_slide":
                deck["slides"] = [sl for sl in deck["slides"] if sl["metadata"]["slide_id"] != args["slide_id"]]
                return ok("DELETED")
            order = {slide_id: index for index, slide_id in enumerate(args["slide_ids"])}
            deck["slides"].sort(key=lambda sl: order[sl["metadata"]["slide_id"]])
            return ok("REORDERED")
        if op == "update_deck_settings":
            current = deck.get("deck_settings_version", 0)
            if args["expected_deck_settings_version"] != current:
                return ok("DECK_SETTINGS_VERSION_CONFLICT", {"deck_settings_version": current})
            deck["deck_settings_version"] = current + 1
            deck.update({key: value for key, value in args["patch"].items() if key in {"name"}})
            return ok("DECK_SETTINGS_UPDATED", {"deck_settings_version": current + 1})
        if op == "update_slide_settings":
            slide = next(sl for sl in deck["slides"] if sl["metadata"]["slide_id"] == args["slide_id"])
            current = slide["metadata"].get("slide_settings_version", 0)
            if args["expected_slide_settings_version"] != current:
                return ok("SLIDE_SETTINGS_VERSION_CONFLICT", {"slide_settings_version": current})
            slide["metadata"].update(args["patch"], slide_settings_version=current + 1)
            return ok("SLIDE_SETTINGS_UPDATED", {"slide_settings_version": current + 1})
        return ok("OK")

    def login(self, request_id, email, password):
        self.logins.append((request_id, email))
        if FakeClient.login_script:
            return FakeClient.login_script.pop(0)
        user_id = {SOFIA[0]: SOFIA[1], SANTIAGO[0]: SANTIAGO[1]}.get(email)
        if user_id is None:
            return {"ok": True, "result": {"status": "INVALID_CREDENTIALS"}}
        (self.client_dir / "credential.json").write_text("{}")
        self.user_id = user_id
        return {"ok": True, "result": {
            "status": "AUTHENTICATED", "user_id": user_id, "client_id": "c",
            "access_token": SECRET_TOKEN, "credential_id": str(uuid4()), "credential_generation": 1,
        }}

    def logout(self, request_id):
        self.logouts.append(request_id)
        if FakeClient.logout_script:
            return FakeClient.logout_script.pop(0)
        return {"ok": True, "result": {"status": "TOKEN_REVOKED", "credential_id": str(uuid4()),
                                       "credential_generation": 2}}


def _status(role: str, term: int = 3) -> dict:
    return {"id": "x", "role": role, "term": term, "leader_id": "n1", "node_uuid": str(uuid4()),
            "commit_index": 7, "last_applied": 7, "auth_catalog_status": "READY",
            "auth_catalog_ready": True}


class GatewayTestBase(unittest.TestCase):
    def setUp(self) -> None:
        FakeClient.instances, FakeClient.login_script, FakeClient.logout_script = [], [], []
        FakeClient.call_script, FakeClient.decks, FakeClient.applied = [], {}, 0
        FakeClient.receipt_status = "OUTCOME_UNKNOWN"
        self.workspace = tempfile.TemporaryDirectory()
        root = Path(self.workspace.name)
        self.run_dir, self.state_dir = root / "run", root / "ui-state"
        self.run_dir.mkdir()
        self.statuses = {"http://n1": _status("leader"), "http://n2": _status("follower"),
                         "http://n3": None}
        self.write_cluster()
        self.gateway = Gateway(self.run_dir, self.state_dir, client_factory=FakeClient,
                               status_fetcher=lambda url: self.statuses.get(url),
                               retry_deadline=0.5, retry_pause=0.01)
        # Activity events go to their own list so content-event assertions stay exact.
        self.activity_events: list[dict] = []
        publish = self.gateway.events.publish

        def routed(event_type, data, *, seat_id=None):
            if event_type == "activity":
                self.activity_events.append({"seat_id": seat_id, **data})
                return
            publish(event_type, data, seat_id=seat_id)

        self.gateway.events.publish = routed

    def tearDown(self) -> None:
        self.gateway.close()
        self.workspace.cleanup()

    def publish_new_deck(self, seat: str, name: str) -> str:
        """Create a local draft and publish it, as a user would with Create deck then Publish."""
        code, body = self.gateway.create_deck(seat, name)
        self.assertEqual((code, body["status"]), (200, "DRAFT_CREATED"), body)
        code, published = self.gateway.publish_draft(seat, body["deck"]["deck_id"])
        self.assertEqual((code, published["status"]), (200, "PUBLISHED"), published)
        return body["deck"]["deck_id"]

    def write_cluster(self) -> None:
        (self.run_dir / "cluster.json").write_text(json.dumps({
            "names": ["n1", "n2", "n3"],
            "host_nodes": {"n1": "http://n1", "n2": "http://n2", "n3": "http://n3"},
        }))


class SeatAndLoginTests(GatewayTestBase):
    def test_seats_start_signed_out_with_private_directories_and_stale_credentials_forgotten(self) -> None:
        stale = self.state_dir / "a" / "credential.json"
        stale.parent.mkdir(parents=True, exist_ok=True)
        stale.write_text('{"access_token": "old"}')
        gateway = Gateway(self.run_dir, self.state_dir, client_factory=FakeClient,
                          status_fetcher=lambda url: None)
        self.addCleanup(gateway.close)
        self.assertFalse(stale.exists())
        self.assertEqual([view["signed_in"] for view in gateway.seat_views()], [False, False])
        self.assertEqual(stat.S_IMODE(self.state_dir.stat().st_mode), 0o700)

    def test_login_signs_the_seat_in_with_a_catalog_profile_and_fresh_session(self) -> None:
        code, body = self.gateway.login("a", "  Sofia@Example.test ", "pw")
        self.assertEqual((code, body["status"]), (200, "AUTHENTICATED"))
        self.assertEqual(body["seat"]["user"], {
            "user_id": SOFIA[1], "first_name": "Sofia", "last_name": "Vega", "email": SOFIA[0],
        })
        seat = self.gateway.seat("a")
        self.assertIsNotNone(seat.session_id)
        first_session = seat.session_id
        self.gateway.logout("a")
        self.gateway.login("a", SOFIA[0], "pw")
        self.assertNotEqual(seat.session_id, first_session)
        # Each seat has its own client directory; history goes to run/ui_gateway.jsonl.
        client = FakeClient.instances[0]
        self.assertEqual(client.client_dir, self.state_dir / "a")
        self.assertEqual(client.history_path, self.run_dir / "ui_gateway.jsonl")

    def test_two_seats_cannot_hold_the_same_account(self) -> None:
        self.assertEqual(self.gateway.login("a", SOFIA[0], "pw")[1]["status"], "AUTHENTICATED")
        code, body = self.gateway.login("b", SOFIA[0], "pw")
        self.assertEqual((code, body["status"]), (409, "SEAT_ACCOUNT_IN_USE"))
        self.assertEqual(len(FakeClient.instances), 1, "the second seat never reached the cluster")
        self.assertEqual(self.gateway.login("b", SANTIAGO[0], "pw")[1]["status"], "AUTHENTICATED")
        self.gateway.logout("a")
        self.gateway.logout("b")
        self.assertEqual(self.gateway.login("b", SOFIA[0], "pw")[1]["status"], "AUTHENTICATED")

    def test_concurrent_sign_ins_to_one_account_admit_exactly_one_seat(self) -> None:
        results: dict[str, str] = {}
        barrier = threading.Barrier(2)

        def sign_in(seat_id: str) -> None:
            barrier.wait()
            results[seat_id] = self.gateway.login(seat_id, SANTIAGO[0], "pw")[1]["status"]

        threads = [threading.Thread(target=sign_in, args=(seat,)) for seat in ("a", "b")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(results.values()), ["AUTHENTICATED", "SEAT_ACCOUNT_IN_USE"])

    def test_a_signed_in_seat_must_sign_out_first(self) -> None:
        self.gateway.login("a", SOFIA[0], "pw")
        code, body = self.gateway.login("a", SANTIAGO[0], "pw")
        self.assertEqual((code, body["status"]), (409, "SEAT_ALREADY_SIGNED_IN"))

    def test_rejected_login_releases_the_account_and_reports_the_cluster_status(self) -> None:
        FakeClient.login_script = [{"ok": True, "result": {"status": "INVALID_CREDENTIALS"}}]
        code, body = self.gateway.login("a", SOFIA[0], "wrong")
        self.assertEqual((code, body["status"], body["seat"]["signed_in"]), (200, "INVALID_CREDENTIALS", False))
        self.assertEqual(self.gateway.login("b", SOFIA[0], "pw")[1]["status"], "AUTHENTICATED")

    def test_malformed_input_and_unknown_seat(self) -> None:
        self.assertEqual(self.gateway.login("z", SOFIA[0], "pw"), (404, {"status": "UNKNOWN_SEAT"}))
        for email, password in ((None, "pw"), ("no-at-sign", "pw"), (SOFIA[0], ""), (SOFIA[0], 3)):
            self.assertEqual(self.gateway.login("a", email, password)[0], 400, (email, password))

    def test_transient_failures_retry_with_the_same_request_id(self) -> None:
        FakeClient.login_script = [{"ok": False, "error": "NO_LEADER"}, {"redirect": "n2"},
                                   {"ok": False, "error": "URLError"}]
        code, body = self.gateway.login("a", SOFIA[0], "pw")
        self.assertEqual(body["status"], "AUTHENTICATED")
        request_ids = {request_id for request_id, _ in FakeClient.instances[0].logins}
        self.assertEqual(len(FakeClient.instances[0].logins), 4)
        self.assertEqual(len(request_ids), 1)

    def test_transport_failure_after_the_deadline_is_a_typed_status(self) -> None:
        FakeClient.login_script = [{"ok": False, "error": "ConnectionRefusedError"}] * 1000
        code, body = self.gateway.login("a", SOFIA[0], "pw")
        self.assertEqual((code, body["status"]), (200, "CLUSTER_UNREACHABLE"))
        self.assertFalse(body["seat"]["signed_in"])

    def test_non_transient_failures_are_not_retried(self) -> None:
        FakeClient.login_script = [{"ok": False, "error": "LOGIN_SECRET_UNAVAILABLE"}]
        self.assertEqual(self.gateway.login("a", SOFIA[0], "pw")[1]["status"], "LOGIN_SECRET_UNAVAILABLE")
        self.assertEqual(len(FakeClient.instances[0].logins), 1)

    def test_no_cluster_json_means_cluster_not_running(self) -> None:
        (self.run_dir / "cluster.json").unlink()
        self.assertEqual(self.gateway.login("a", SOFIA[0], "pw")[1]["status"], "CLUSTER_NOT_RUNNING")
        self.assertEqual(self.gateway.cluster_view()["status"], "CLUSTER_NOT_RUNNING")
        self.assertEqual(FakeClient.instances, [])

    def test_logout_revokes_or_forgets_the_credential(self) -> None:
        self.gateway.login("a", SOFIA[0], "pw")
        code, body = self.gateway.logout("a")
        self.assertEqual((body["status"], body["revoked"], body["revoke_status"]),
                         ("SIGNED_OUT", True, "TOKEN_REVOKED"))
        self.assertFalse(body["seat"]["signed_in"])

        self.gateway.login("a", SOFIA[0], "pw")
        credential = self.state_dir / "a" / "credential.json"
        self.assertTrue(credential.exists())
        FakeClient.logout_script = [{"ok": False, "error": "REAUTH_REQUIRED"}]
        code, body = self.gateway.logout("a")
        self.assertEqual((body["status"], body["revoked"], body["revoke_status"]),
                         ("SIGNED_OUT", False, "REAUTH_REQUIRED"))
        self.assertFalse(credential.exists(), "an unrevocable credential is forgotten locally")
        self.assertEqual(self.gateway.logout("a")[1]["status"], "NOT_SIGNED_IN")


class SanitizerAndClusterTests(GatewayTestBase):
    def test_public_drops_bearer_credential_and_verifier_fields_at_any_depth(self) -> None:
        dirty = {"status": "OK", "access_token": SECRET_TOKEN, "nested": [{
            "credential_id": "c", "credential_generation": 3, "_auth": {"access_token": "t"},
            "password": "p", "hash_hex": "h", "token_digest": "d", "keep": 1,
        }]}
        self.assertEqual(public(dirty), {"status": "OK", "nested": [{"keep": 1}]})

    def test_cluster_snapshot_reports_roles_leader_and_unreachable_replicas(self) -> None:
        view = self.gateway.cluster_view()
        self.assertEqual(view["status"], "OK")
        self.assertEqual(view["leader"], "n1")
        self.assertFalse(view["chaos_enabled"])
        by_slot = {replica["slot"]: replica for replica in view["replicas"]}
        self.assertEqual(by_slot["n1"]["role"], "leader")
        self.assertEqual(by_slot["n2"]["role"], "follower")
        self.assertEqual(by_slot["n3"], {"slot": "n3", "reachable": False})
        self.assertNotIn("node_uuid", by_slot["n1"])

    def test_highest_term_leader_wins_when_a_stale_leader_still_answers(self) -> None:
        self.statuses["http://n2"] = _status("leader", term=5)
        self.assertEqual(self.gateway.cluster_view()["leader"], "n2")

    def test_cluster_events_are_published_only_on_change(self) -> None:
        subscriber = self.gateway.events.subscribe("a")
        self.gateway.refresh_cluster()
        self.gateway.refresh_cluster()
        self.assertEqual(subscriber.qsize(), 1)
        self.statuses["http://n1"] = None
        self.gateway.refresh_cluster()
        self.assertEqual(subscriber.qsize(), 2)


class DeckTests(GatewayTestBase):
    def signed_in(self, seat_id: str, account: tuple[str, str]) -> FakeClient:
        self.assertEqual(self.gateway.login(seat_id, account[0], "pw")[1]["status"], "AUTHENTICATED")
        return self.gateway.seat(seat_id).client

    def test_deck_operations_require_a_signed_in_seat(self) -> None:
        self.assertEqual(self.gateway.list_decks("a"), (401, {"status": "NOT_SIGNED_IN"}))
        self.assertEqual(self.gateway.create_deck("a", "Deck"), (401, {"status": "NOT_SIGNED_IN"}))
        self.assertEqual(self.gateway.list_decks("z"), (404, {"status": "UNKNOWN_SEAT"}))

    def test_create_deck_makes_a_local_draft_that_publishes_as_a_private_v3_deck(self) -> None:
        client = self.signed_in("a", SOFIA)
        code, body = self.gateway.create_deck("a", "  Quarterly review ")
        self.assertEqual((code, body["status"], body["deck"]["name"]), (200, "DRAFT_CREATED", "Quarterly review"))
        self.assertEqual([op for _, op, _ in client.calls if op == "publish_deck"], [], "a draft is local")
        code, published = self.gateway.publish_draft("a", body["deck"]["deck_id"])
        self.assertEqual(published["status"], "PUBLISHED")
        _, op, args = next(call for call in client.calls if call[1] == "publish_deck")
        presentation = args["presentation"]
        self.assertEqual(set(args), {"presentation"})
        self.assertEqual(presentation["schema_version"], 3)
        metadata = presentation["metadata"]
        self.assertEqual(metadata["owner_user_id"], SOFIA[1])
        self.assertEqual(metadata["owner_session_id"], self.gateway.seat("a").session_id)
        self.assertEqual((metadata["width_px"], metadata["height_px"]), (1280, 720))
        self.assertEqual(len(presentation["slides"]), 1)
        self.assertEqual(presentation["slides"][0]["elements"], [])

    def test_create_deck_validates_the_name(self) -> None:
        self.signed_in("a", SOFIA)
        for name in (None, "", "   ", "x" * 121, 5):
            self.assertEqual(self.gateway.create_deck("a", name)[0], 400, name)

    def test_list_groups_owned_and_shared_with_owner_names_and_no_secrets(self) -> None:
        self.signed_in("a", SOFIA)
        self.signed_in("b", SANTIAGO)
        self.publish_new_deck("a", "Mine")
        deck_id = next(iter(FakeClient.decks))
        FakeClient.decks[deck_id]["grants"][SANTIAGO[1]] = "EDIT"
        code, sofia = self.gateway.list_decks("a")
        self.assertEqual((code, sofia["status"]), (200, "OK"))
        self.assertEqual([deck["name"] for deck in sofia["owned"]], ["Mine"])
        self.assertEqual(sofia["shared"], [])
        _, santiago = self.gateway.list_decks("b")
        self.assertEqual(santiago["owned"], [])
        [shared] = santiago["shared"]
        self.assertEqual((shared["deck_id"], shared["effective_access"]), (deck_id, "EDIT"))
        self.assertEqual(shared["owner"], {"user_id": SOFIA[1], "first_name": "Sofia", "last_name": "Vega"})
        self.assertNotIn("access_token", json.dumps(santiago))

    def test_decks_events_are_published_only_when_the_list_changes(self) -> None:
        self.signed_in("a", SOFIA)
        time.sleep(0.2)  # let the post-login refresh finish
        subscriber = self.gateway.events.subscribe("a")
        self.gateway.list_decks("a")
        self.assertTrue(subscriber.empty(), "an unchanged list emits nothing")
        self.publish_new_deck("a", "New")
        events = []
        while not subscriber.empty():
            events.append(subscriber.get_nowait())
        [event] = [event for event in events if event["type"] == "decks"]
        self.assertEqual([deck["name"] for deck in event["data"]["owned"]], ["New"])
        time.sleep(0.2)
        while not subscriber.empty():
            subscriber.get_nowait()
        self.gateway.list_decks("a")
        self.assertTrue(subscriber.empty())

    def test_a_rejected_bearer_signs_the_seat_out(self) -> None:
        self.signed_in("a", SOFIA)
        time.sleep(0.2)
        subscriber = self.gateway.events.subscribe("a")
        FakeClient.call_script = [{"ok": False, "error": "REAUTH_REQUIRED"}]
        self.assertEqual(self.gateway.list_decks("a"), (200, {"status": "REAUTH_REQUIRED"}))
        self.assertFalse(self.gateway.seat("a").view()["signed_in"])
        events = []
        while not subscriber.empty():
            events.append(subscriber.get_nowait())
        [event] = [event for event in events if event["type"] == "seat"]
        self.assertEqual(event["data"]["reason"], "REAUTH_REQUIRED")
        self.assertFalse((self.state_dir / "a" / "credential.json").exists())
        # The account is free again for any seat.
        self.assertEqual(self.gateway.login("b", SOFIA[0], "pw")[1]["status"], "AUTHENTICATED")

    def test_list_failures_are_typed(self) -> None:
        self.signed_in("a", SOFIA)
        FakeClient.call_script = [{"ok": False, "error": "ConnectionRefusedError"}] * 1000
        self.assertEqual(self.gateway.list_decks("a"), (200, {"status": "CLUSTER_UNREACHABLE"}))


def _element(element_id: str, content: str = "Hello") -> dict:
    return {"element_id": element_id, "kind": "text_box", "version": 1, "creation_sequence": 1,
            "configuration": {"content": content, "font_families": [], "generic_fallback": "sans-serif",
                              "font_size": 2400, "color": "#000000FF", "x": 0, "y": 0}}


class WatchTests(GatewayTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.assertEqual(self.gateway.login("a", SOFIA[0], "pw")[1]["status"], "AUTHENTICATED")
        self.assertEqual(self.gateway.login("b", SANTIAGO[0], "pw")[1]["status"], "AUTHENTICATED")
        self.publish_new_deck("a", "Watched")
        self.deck_id = next(iter(FakeClient.decks))
        self.deck = FakeClient.decks[self.deck_id]
        self.slide_id = self.deck["slides"][0]["metadata"]["slide_id"]
        self.element_id = str(uuid4())
        self.deck["slides"][0]["elements"].append(_element(self.element_id))
        time.sleep(0.2)  # let post-login deck refreshes settle
        self.events = self.gateway.events.subscribe("a")

    def drain(self) -> list[dict]:
        events = []
        while not self.events.empty():
            events.append(self.events.get_nowait())
        return events

    def watch(self, seat: str = "a", slide_id: str | None = None) -> None:
        code, body = self.gateway.set_watch(seat, self.deck_id, slide_id)
        self.assertEqual((code, body["status"]), (200, "OK"))
        time.sleep(0.2)  # the immediate refresh thread

    def test_thumbnail_reads_first_slide_without_changing_watch(self) -> None:
        seat = self.gateway.seat("a")
        original = seat.watch
        code, body = self.gateway.deck_thumbnail("a", self.deck_id)
        self.assertEqual((code, body["status"]), (200, "OK"))
        self.assertEqual(body["slide"]["metadata"]["slide_id"], self.slide_id)
        self.assertEqual(body["slide"]["elements"][0]["element_id"], self.element_id)
        self.assertEqual(seat.watch, original)
        self.assertFalse(any(op == "acquire_lock" for _, op, _ in seat.client.calls))

    def test_thumbnail_rejects_unshared_deck_and_signed_out_seat(self) -> None:
        self.assertNotEqual(self.gateway.deck_thumbnail("b", self.deck_id)[1]["status"], "OK")
        self.gateway.logout("b")
        self.assertEqual(self.gateway.deck_thumbnail("b", self.deck_id)[0], 401)

    def test_thumbnail_offline_uses_only_saved_copy(self) -> None:
        self.gateway.set_online("a", False)
        client = self.gateway.seat("a").client
        calls = len(client.calls)
        code, body = self.gateway.deck_thumbnail("a", self.deck_id)
        self.assertEqual((code, body["status"]), (200, "OK"))
        self.assertEqual(len(client.calls), calls)

    def test_thumbnail_supports_private_draft(self) -> None:
        _, created = self.gateway.create_deck("a", "private")
        code, body = self.gateway.deck_thumbnail("a", created["deck"]["deck_id"])
        self.assertEqual((code, body["status"]), (200, "OK"))
        self.assertIsNotNone(body["slide"])

    def test_watch_validation(self) -> None:
        self.assertEqual(self.gateway.set_watch("z", self.deck_id)[0], 404)
        self.assertEqual(self.gateway.set_watch("a", "not-a-uuid")[0], 400)
        self.gateway.logout("b")
        self.assertEqual(self.gateway.set_watch("b", self.deck_id)[0], 401)
        self.assertEqual(self.gateway.set_watch("a", None), (200, {"status": "OK", "watch": None}))

    def test_first_cycle_sends_deck_slide_and_locks_then_only_changes(self) -> None:
        self.watch()
        types = [event["type"] for event in self.drain()]
        self.assertEqual(types, ["journal", "deck", "slide", "locks"])
        self.gateway.refresh_watch("a")
        self.assertEqual(self.drain(), [], "an unchanged deck emits nothing despite a new applied_index")

        self.deck["slides"][0]["elements"][0]["configuration"]["content"] = "Edited"
        self.gateway.refresh_watch("a")
        [event] = self.drain()
        self.assertEqual(event["type"], "slide")
        self.assertEqual(event["data"]["slide"]["elements"][0]["configuration"]["content"], "Edited")
        self.assertEqual(event["data"]["slide_id"], self.slide_id)

    def test_deck_event_carries_geometry_owner_and_role(self) -> None:
        self.watch()
        deck = next(event["data"] for event in self.drain() if event["type"] == "deck")
        self.assertEqual((deck["width_px"], deck["height_px"], deck["effective_access"]), (1280, 720, "OWNER"))
        self.assertEqual(deck["owner"]["first_name"], "Sofia")
        self.assertEqual(deck["slide_ids"], [self.slide_id])
        self.assertIn("applied_index", deck)

    def test_lock_holders_are_named_by_seat_session(self) -> None:
        santiago_session = self.gateway.seat("b").session_id
        self.deck["locks"][self.element_id] = {"session_id": santiago_session, "fencing_token": 3, "lease_epoch": 0}
        self.watch()
        locks = next(event["data"] for event in self.drain() if event["type"] == "locks")["locks"]
        lock = locks[self.element_id]
        self.assertEqual((lock["holder"]["first_name"], lock["mine"], lock["fencing_token"]), ("Santiago", False, 3))
        self.assertNotIn("session_id", json.dumps(locks))

        self.deck["locks"][self.element_id]["session_id"] = self.gateway.seat("a").session_id
        self.gateway.refresh_watch("a")
        [event] = self.drain()
        self.assertTrue(event["data"]["locks"][self.element_id]["mine"])

        self.deck["locks"][self.element_id]["session_id"] = str(uuid4())
        self.gateway.refresh_watch("a")
        [event] = self.drain()
        self.assertIsNone(event["data"]["locks"][self.element_id]["holder"], "another client")

    def test_an_unknown_slide_falls_back_to_the_first_slide(self) -> None:
        self.watch(slide_id=str(uuid4()))
        slide = next(event["data"] for event in self.drain() if event["type"] == "slide")
        self.assertEqual(slide["slide_id"], self.slide_id)

    def test_role_change_emits_access_and_revocation_stops_polling(self) -> None:
        self.deck["grants"][SANTIAGO[1]] = "EDIT"
        self.drain()
        events_b = self.gateway.events.subscribe("b")
        self.watch("b")
        self.deck["grants"][SANTIAGO[1]] = "VIEW"
        self.deck["bumps"] = 1
        self.gateway.refresh_watch("b")
        types = []
        while not events_b.empty():
            event = events_b.get_nowait()
            types.append(event["type"])
            if event["type"] == "access":
                self.assertEqual((event["data"]["previous_access"], event["data"]["effective_access"]),
                                 ("EDIT", "VIEW"))
        self.assertIn("access", types)

        del self.deck["grants"][SANTIAGO[1]]
        self.gateway.refresh_watch("b")
        denied = [event for event in iter(lambda: events_b.get_nowait() if not events_b.empty() else None, None)
                  if event["type"] == "denied"]
        self.assertEqual(denied[0]["data"]["deck_id"], self.deck_id)
        self.assertIsNone(self.gateway.seat("b").watch)
        client_b = self.gateway.seat("b").client
        content_reads = {"get_deck_preview", "get_slide", "read_lock_status"}
        before = sum(op in content_reads for _, op, _ in client_b.calls)
        self.gateway.refresh_watch("b")
        after = sum(op in content_reads for _, op, _ in client_b.calls)
        self.assertEqual(after, before, "no content reads after a denial")

    def test_roster_changes_for_other_users_are_not_access_events(self) -> None:
        self.watch()
        self.drain()
        self.deck["grants"][SANTIAGO[1]] = "EDIT"  # bumps access_version, Sofia stays OWNER
        self.gateway.refresh_watch("a")
        events = self.drain()
        self.assertEqual([event["type"] for event in events], ["deck"])
        self.assertEqual(events[0]["data"]["access_version"], 1)

    def test_transient_failures_keep_the_last_state_silently(self) -> None:
        self.watch()
        self.drain()
        FakeClient.call_script = [{"ok": False, "error": "NO_LEADER"}]
        self.gateway.refresh_watch("a")
        self.assertEqual(self.drain(), [])
        self.assertIsNotNone(self.gateway.seat("a").watch)

    def test_switching_decks_resets_snapshots(self) -> None:
        self.watch()
        self.drain()
        self.publish_new_deck("a", "Second")
        other = next(deck_id for deck_id in FakeClient.decks if deck_id != self.deck_id)
        self.gateway.set_watch("a", other)
        time.sleep(0.2)
        decks = [event["data"]["deck_id"] for event in self.drain() if event["type"] == "deck"]
        self.assertEqual(decks, [other])
        self.gateway.set_watch("a", self.deck_id)
        time.sleep(0.2)
        self.assertIn("deck", [event["type"] for event in self.drain()], "returning re-sends the deck")

    def test_sign_out_clears_the_watch(self) -> None:
        self.watch()
        self.gateway.logout("a")
        self.assertIsNone(self.gateway.seat("a").watch)
        self.assertEqual(self.gateway.seat("a").snapshots, {})


RECT = {"x": 1000, "y": 1000, "width": 4000, "height": 2000, "scale_basis_points": 10000,
        "rotation_centidegrees": 0, "fill": "#1F5BD6FF", "border_color": "#000000FF",
        "border_style": "solid", "border_thickness": 100}


class EditingFixture(GatewayTestBase):
    """Sofia owns a deck shared with Santiago as EDIT; seat a has it open. No tests of its own."""

    def setUp(self) -> None:
        super().setUp()
        self.gateway.login("a", SOFIA[0], "pw")
        self.gateway.login("b", SANTIAGO[0], "pw")
        self.publish_new_deck("a", "Editable")
        self.deck_id = next(iter(FakeClient.decks))
        self.deck = FakeClient.decks[self.deck_id]
        self.slide_id = self.deck["slides"][0]["metadata"]["slide_id"]
        self.deck["grants"][SANTIAGO[1]] = "EDIT"
        time.sleep(0.2)
        self.events = self.gateway.events.subscribe("a")
        self.open("a")

    def open(self, seat: str) -> None:
        self.gateway.set_watch(seat, self.deck_id)
        time.sleep(0.15)
        self.gateway.refresh_watch(seat)

    def create(self, seat: str = "a", config: dict | None = None) -> dict:
        code, body = self.gateway.create_element(seat, self.deck_id, self.slide_id,
                                                 {"kind": "rectangle", "configuration": config or RECT})
        self.assertEqual(code, 200, body)
        return body

    def drain_types(self) -> list[str]:
        types = []
        while not self.events.empty():
            types.append(self.events.get_nowait()["type"])
        return types

    def calls(self, seat: str, op: str) -> list[tuple[str, str, dict]]:
        return [call for call in self.gateway.seat(seat).client.calls if call[1] == op]



class EditingTests(EditingFixture):
    def test_edits_need_an_open_deck_and_a_signed_in_seat(self) -> None:
        self.assertEqual(self.gateway.create_element("b", self.deck_id, self.slide_id,
                                                     {"kind": "rectangle", "configuration": RECT})[1]["status"],
                         "DECK_NOT_OPEN")
        self.assertEqual(self.gateway.edit("a", "not-a-uuid", "acquire_lock", {})[0], 400)
        self.assertEqual(self.gateway.edit("a", self.deck_id, "renew_lock", {})[0], 400, "renewal is not an edit")
        self.gateway.logout("b")
        self.assertEqual(self.gateway.edit("b", self.deck_id, "acquire_lock", {})[0], 401)

    def test_create_element_is_journaled_sent_and_its_lock_kept(self) -> None:
        body = self.create()
        self.assertEqual(body["status"], "CREATED_AND_LOCKED")
        self.assertEqual(body["intention"]["lifecycle"], "COMMITTED")
        [(request_id, _, args)] = self.calls("a", "create_element")
        self.assertEqual(request_id, body["intention"]["request_id"], "the journal's request ID reaches the wire")
        self.assertEqual(args["session_id"], self.gateway.seat("a").session_id)
        journal = self.state_dir / "a" / "journals" / SOFIA[1] / f"{self.deck_id}.jsonl"
        self.assertTrue(journal.exists())
        self.assertNotIn(SECRET_TOKEN, journal.read_text())
        element_id = body["intention"]["element_id"]
        self.assertEqual(self.gateway.seat("a").held_locks, {(self.deck_id, element_id): 1})
        self.assertIn("journal", self.drain_types())

    def test_invalid_elements_and_patches_are_rejected_before_journaling(self) -> None:
        code, body = self.gateway.create_element("a", self.deck_id, self.slide_id,
                                                 {"kind": "square", "configuration": RECT})
        self.assertEqual((code, body["status"]), (400, "INVALID_ELEMENT"))
        self.assertIn("equal width and height", body["detail"])
        created = self.create()
        self.gateway.refresh_watch("a")
        element_id = created["intention"]["element_id"]
        code, body = self.gateway.update_element("a", self.deck_id, element_id, {
            "patch": {"fill": "blue"}, "fencing_token": 1, "expected_version": 1})
        self.assertEqual((code, body["status"]), (400, "INVALID_ELEMENT"))
        self.assertEqual(self.calls("a", "update_element"), [])
        self.assertEqual(self.gateway.journal_state("a", self.deck_id)[1]["intentions"][-1]["operation"],
                         "create_element")

    def test_update_saves_and_a_stale_version_needs_reconciliation(self) -> None:
        element_id = self.create()["intention"]["element_id"]
        self.gateway.refresh_watch("a")
        code, body = self.gateway.update_element("a", self.deck_id, element_id, {
            "patch": {"x": 9000}, "fencing_token": 1, "expected_version": 1})
        self.assertEqual((body["status"], body["result"]["value"]["element_version"]), ("SAVED", 2))
        _, body = self.gateway.update_element("a", self.deck_id, element_id, {
            "patch": {"x": 100}, "fencing_token": 1, "expected_version": 1})
        self.assertEqual((body["status"], body["intention"]["lifecycle"]),
                         ("VERSION_CONFLICT", "NEEDS_MANUAL_RECONCILIATION"))

    def test_a_lock_held_by_another_seat_is_reported_by_name(self) -> None:
        element_id = self.create()["intention"]["element_id"]
        self.open("b")
        code, body = self.gateway.element_action("b", self.deck_id, element_id, "acquire_lock", {})
        self.assertEqual(body["status"], "LOCKED")
        self.assertEqual(body["result"]["value"]["holder"]["first_name"], "Sofia")
        self.assertNotIn("owner_session", json.dumps(body))
        self.assertNotIn(self.gateway.seat("a").session_id, json.dumps(body))
        # After Sofia releases, Santiago can take it.
        self.gateway.element_action("a", self.deck_id, element_id, "release_lock", {"fencing_token": 1})
        self.assertEqual(self.gateway.seat("a").held_locks, {})
        _, body = self.gateway.element_action("b", self.deck_id, element_id, "acquire_lock", {})
        self.assertEqual((body["status"], body["result"]["value"]["fencing_token"]), ("LOCK_ACQUIRED", 2))

    def test_a_view_participant_journals_but_nothing_is_sent(self) -> None:
        self.deck["grants"][SANTIAGO[1]] = "VIEW"
        self.open("b")
        code, body = self.gateway.create_element("b", self.deck_id, self.slide_id,
                                                 {"kind": "rectangle", "configuration": RECT})
        self.assertEqual((code, body["status"]), (200, "PENDING_SYNC"))
        self.assertEqual(self.calls("b", "create_element"), [], "a suspended gate never transmits")

    def test_transient_failure_keeps_the_intention_and_a_later_tick_sends_the_same_id(self) -> None:
        FakeClient.call_script = [{"ok": False, "error": "NO_LEADER"}] * 1000
        # Every attempt fails until the deadline: the intention stays queued, nothing is lost.
        _, body = self.gateway.create_element("a", self.deck_id, self.slide_id,
                                              {"kind": "rectangle", "configuration": RECT})
        self.assertEqual(body["status"], "PENDING_SYNC")
        request_id = body["intention"]["request_id"]
        FakeClient.call_script = []
        self.gateway.synchronize_journals("a")
        sent_ids = {sent_id for sent_id, _, _ in self.calls("a", "create_element")}
        self.assertEqual(sent_ids, {request_id}, "every attempt, then the later send, reuse the one ID")
        state = self.gateway.journal_state("a", self.deck_id)[1]
        self.assertEqual(state["intentions"][-1]["lifecycle"], "COMMITTED")

    def test_held_locks_are_renewed_and_dropped_when_stale(self) -> None:
        element_id = self.create()["intention"]["element_id"]
        self.gateway.renew_held_locks("a")
        [(_, _, args)] = self.calls("a", "renew_lock")
        self.assertEqual((args["element_id"], args["fencing_token"]), (element_id, 1))
        self.deck["locks"].pop(element_id)  # e.g. expired on the server
        self.gateway.renew_held_locks("a")
        self.assertEqual(self.gateway.seat("a").held_locks, {})

    def test_slide_and_settings_edits_carry_rendered_versions(self) -> None:
        _, body = self.gateway.slide_action("a", self.deck_id, "create_slide", None,
                                            {"expected_deck_version": 1, "insert_after_slide_id": self.slide_id})
        self.assertEqual(body["status"], "CREATED")
        _, body = self.gateway.slide_action("a", self.deck_id, "create_slide", None, {"expected_deck_version": 1})
        self.assertEqual(body["status"], "STRUCTURE_VERSION_CONFLICT")
        self.gateway.refresh_watch("a")
        new_order = [sl["metadata"]["slide_id"] for sl in reversed(self.deck["slides"])]
        _, body = self.gateway.slide_action("a", self.deck_id, "reorder_slides", None,
                                            {"expected_deck_version": 2, "slide_ids": new_order})
        self.assertEqual(body["status"], "REORDERED")
        self.assertEqual(self.gateway.slide_action("a", self.deck_id, "update_slide_settings", self.slide_id, {
            "expected_slide_settings_version": 0, "patch": {"background": "red"}})[0], 400)
        _, body = self.gateway.slide_action("a", self.deck_id, "update_slide_settings", self.slide_id, {
            "expected_slide_settings_version": 0, "patch": {"background": "#000000FF"}})
        self.assertEqual(body["status"], "SLIDE_SETTINGS_UPDATED")
        self.assertEqual(self.gateway.update_deck_settings("a", self.deck_id, {
            "expected_deck_settings_version": 0, "patch": {}})[0], 400)
        _, body = self.gateway.update_deck_settings("a", self.deck_id, {
            "expected_deck_settings_version": 0, "patch": {"name": "Renamed"}})
        self.assertEqual(body["status"], "DECK_SETTINGS_UPDATED")

    def test_journals_survive_sign_out_for_the_same_account(self) -> None:
        self.create()
        self.gateway.logout("a")
        self.gateway.login("a", SOFIA[0], "pw")
        self.drain_types()
        self.open("a")
        self.assertIn("journal", self.drain_types(), "opening a deck sends its journal straight away")
        self.assertEqual(self.gateway.seat("a").snapshots["journal"]["intentions"][0]["operation"],
                         "create_element")
        intentions = self.gateway.journal_state("a", self.deck_id)[1]["intentions"]
        self.assertEqual([i["operation"] for i in intentions], ["create_element"])


class OfflineTests(EditingFixture):
    """Spec decision 18: offline journals edits and sends nothing; online sends them in order."""

    def all_calls(self, seat: str) -> list[str]:
        return [op for _, op, _ in self.gateway.seat(seat).client.calls]

    def test_tokenless_offline_edits_wait_for_lock_and_replay_after_reconnect(self) -> None:
        element = self.create()["intention"]["element_id"]
        self.gateway.refresh_watch("a")
        self.deck["locks"].pop(element)
        self.gateway.set_online("a", False)
        before = len(self.all_calls("a"))
        for x in (4000, 5000):
            code, body = self.gateway.update_element("a", self.deck_id, element, {
                "patch": {"x": x}, "fencing_token": None, "expected_version": 1 if x == 4000 else 2})
            self.assertEqual((code, body["status"]), (200, "PENDING_SYNC"))
        self.assertEqual(len(self.all_calls("a")), before)
        pending = self.gateway.journal_state("a", self.deck_id)[1]["intentions"]
        self.assertEqual([i["operation"] for i in pending][-3:], ["acquire_lock", "update_element", "update_element"])
        self.gateway.set_online("a", True)
        time.sleep(0.4)
        self.gateway.synchronize_journals("a")
        self.assertEqual(self.deck["slides"][0]["elements"][0]["configuration"]["x"], 5000)

    def test_busy_reconnect_lock_keeps_offline_edit_pending(self) -> None:
        element = self.create()["intention"]["element_id"]
        self.gateway.refresh_watch("a")
        self.gateway.set_online("a", False)
        _, body = self.gateway.update_element("a", self.deck_id, element, {
            "patch": {"x": 9000}, "fencing_token": None, "expected_version": 1})
        self.assertEqual(body["status"], "PENDING_SYNC")
        self.deck["locks"][element] = {"owner_session": "another-session", "fencing_token": 99}
        self.gateway.set_online("a", True)
        time.sleep(0.4)
        self.gateway.synchronize_journals("a")
        last = self.gateway.journal_state("a", self.deck_id)[1]["intentions"][-1]
        self.assertEqual(last["lifecycle"], "PENDING_SYNC")
        self.assertEqual(last["patch"], {"x": 9000})
        self.assertNotEqual(self.deck["slides"][0]["elements"][0]["configuration"]["x"], 9000)

    def test_offline_creation_accepts_multiple_followup_edits(self) -> None:
        self.gateway.set_online("a", False)
        _, created = self.gateway.create_element("a", self.deck_id, self.slide_id,
            {"kind": "rectangle", "configuration": RECT})
        element = created["intention"]["element_id"]
        for version, x in enumerate((4000, 5000)):
            code, body = self.gateway.update_element("a", self.deck_id, element, {
                "patch": {"x": x}, "fencing_token": None, "expected_version": version})
            self.assertEqual((code, body["status"]), (200, "PENDING_SYNC"))
        self.gateway.set_online("a", True)
        time.sleep(0.4)
        self.gateway.synchronize_journals("a")
        saved = next(e for e in self.deck["slides"][0]["elements"] if e["element_id"] == element)
        self.assertEqual(saved["configuration"]["x"], 5000)

    def test_offline_slide_creation_exposes_local_slide_for_browser(self) -> None:
        self.gateway.set_online("a", False)
        before = len(self.all_calls("a"))
        code, body = self.gateway.slide_action("a", self.deck_id, "create_slide", None,
            {"expected_deck_version": 1, "insert_after_slide_id": self.slide_id})
        self.assertEqual((code, body["status"]), (200, "PENDING_SYNC"))
        created = body["intention"]
        self.assertIn("slide", created)
        self.assertEqual(created["slide_id"], created["slide"]["metadata"]["slide_id"])
        self.assertEqual(created["insert_after_slide_id"], self.slide_id)
        self.assertEqual(len(self.all_calls("a")), before)

    def test_offline_sends_nothing_but_still_journals(self) -> None:
        code, body = self.gateway.set_online("a", False)
        self.assertEqual((code, body["status"], body["seat"]["online"]), (200, "OFFLINE", False))
        before = len(self.all_calls("a"))
        _, created = self.gateway.create_element("a", self.deck_id, self.slide_id,
                                                 {"kind": "rectangle", "configuration": RECT})
        self.assertEqual(created["status"], "PENDING_SYNC")
        self.gateway.refresh_watch("a")
        self.gateway.synchronize_journals("a")
        self.gateway.renew_held_locks("a")
        time.sleep(0.2)
        self.assertEqual(self.all_calls("a")[before:], [], "no reads, sends or renewals while offline")
        journal = self.gateway.journal_state("a", self.deck_id)[1]
        [pending] = journal["intentions"]
        self.assertEqual(pending["element"]["kind"], "rectangle", "the overlay can draw the unsent element")
        self.assertEqual(journal["speculative"]["pending_element_creations"][0]["element_id"],
                         pending["element_id"])

    def test_going_online_sends_queued_intentions_in_order_with_original_ids(self) -> None:
        self.gateway.set_online("a", False)
        ids = []
        for x in (1000, 2000, 3000):
            _, body = self.gateway.create_element("a", self.deck_id, self.slide_id,
                                                  {"kind": "rectangle", "configuration": {**RECT, "x": x}})
            ids.append(body["intention"]["request_id"])
        self.assertEqual(self.calls("a", "create_element"), [])
        self.gateway.set_online("a", True)
        time.sleep(0.4)  # the resume thread
        self.assertEqual([request_id for request_id, _, _ in self.calls("a", "create_element")], ids)
        lifecycles = [i["lifecycle"] for i in self.gateway.journal_state("a", self.deck_id)[1]["intentions"]]
        self.assertEqual(lifecycles, ["COMMITTED"] * 3)

    def test_an_offline_edit_whose_lock_expired_comes_back_stale(self) -> None:
        element_id = self.create()["intention"]["element_id"]
        self.gateway.refresh_watch("a")
        self.gateway.set_online("a", False)
        _, body = self.gateway.update_element("a", self.deck_id, element_id, {
            "patch": {"x": 5000}, "fencing_token": 1, "expected_version": 1})
        self.assertEqual(body["status"], "PENDING_SYNC")
        self.assertEqual(body["intention"]["patch"], {"x": 5000})
        self.deck["locks"].pop(element_id)  # expired on the server while offline
        self.gateway.set_online("a", True)
        time.sleep(0.4)
        last = self.gateway.journal_state("a", self.deck_id)[1]["intentions"][-1]
        self.assertEqual((last["status"], last["lifecycle"]), ("STALE_TOKEN", "REJECTED_FINAL"))

    def test_a_deck_never_opened_online_opens_offline_from_the_local_copy(self) -> None:
        self.publish_new_deck("a", "Opened offline")
        other = next(deck_id for deck_id in FakeClient.decks if deck_id != self.deck_id)
        second_slide = {"metadata": {"slide_id": str(uuid4()), "background": "#000000FF"}, "elements": []}
        FakeClient.decks[other]["slides"].append(second_slide)
        self.gateway.list_decks("a")
        code, body = self.gateway.set_online("a", False)
        self.assertEqual((code, body["decks_saved_for_offline"]), (200, 2))
        before = len(self.all_calls("a"))
        self.drain_types()
        self.gateway.set_watch("a", other)
        time.sleep(0.3)
        self.assertEqual(sorted(self.drain_types()), ["deck", "journal", "locks", "slide"])
        self.assertEqual(self.gateway.seat("a").snapshots["deck"]["name"], "Opened offline")
        # Switching slides offline is served from the copy too.
        self.gateway.set_watch("a", other, second_slide["metadata"]["slide_id"])
        time.sleep(0.3)
        self.assertEqual(self.gateway.seat("a").snapshots["slide"]["slide_id"], second_slide["metadata"]["slide_id"])
        # And the open deck accepts edits, which journal without being sent.
        _, created = self.gateway.create_element("a", other, second_slide["metadata"]["slide_id"],
                                                 {"kind": "rectangle", "configuration": RECT})
        self.assertEqual(created["status"], "PENDING_SYNC")
        self.assertEqual(self.all_calls("a")[before:], [], "nothing reached the cluster while offline")

    def test_re_opening_the_open_deck_re_sends_its_view_online_and_offline(self) -> None:
        self.gateway.refresh_watch("a")
        self.drain_types()
        for online in (True, False):
            self.gateway.set_online("a", online)
            self.drain_types()
            self.gateway.set_watch("a", self.deck_id)  # same deck, same slide
            time.sleep(0.3)
            types = self.drain_types()
            for event_type in ("deck", "slide", "locks"):
                self.assertIn(event_type, types, (online, types))

    def test_a_deck_with_no_local_copy_reports_unavailable_offline(self) -> None:
        self.gateway.set_online("a", False)
        self.gateway.seat("a").cache.clear()
        self.drain_types()
        self.gateway.set_watch("a", self.deck_id)
        time.sleep(0.3)
        self.assertIn("unavailable", self.drain_types())

    def test_switch_events_validation_and_sign_in_resets_online(self) -> None:
        self.gateway.set_online("a", False)
        seat_events = [e for e in iter(lambda: None if self.events.empty() else self.events.get_nowait(), None)
                       if e["type"] == "seat"]
        self.assertFalse(seat_events[-1]["data"]["online"])
        self.assertEqual(self.gateway.set_online("z", True)[0], 404)
        self.gateway.logout("b")
        self.assertEqual(self.gateway.set_online("b", False)[0], 401)
        self.gateway.logout("a")
        self.gateway.login("a", SOFIA[0], "pw")
        self.assertTrue(self.gateway.seat("a").online)


class SharingTests(EditingFixture):
    """#72: the owner's sharing panel."""

    def test_roster_has_catalog_names_and_non_owners_are_denied(self) -> None:
        code, body = self.gateway.access_state("a", self.deck_id)
        self.assertEqual((code, body["status"], body["access_version"]), (200, "OK", 1))
        [grant] = body["grants"]
        self.assertEqual((grant["first_name"], grant["access_level"]), ("Santiago", "EDIT"))
        self.assertEqual(self.gateway.access_state("b", self.deck_id)[1], {"status": "ACCESS_DENIED"})

    def test_resolve_grant_downgrade_revoke_and_version_conflict(self) -> None:
        self.deck["grants"].clear()
        code, body = self.gateway.resolve_user("a", self.deck_id, " SANTIAGO@example.test ")
        self.assertEqual((body["status"], body["user"]["user_id"]), ("OK", SANTIAGO[1]))
        self.assertEqual(self.gateway.resolve_user("a", self.deck_id, "nobody@example.test")[1]["status"],
                         "USER_NOT_FOUND")
        grant = lambda level, version: self.gateway.change_access(  # noqa: E731
            "a", self.deck_id, SANTIAGO[1], {"access_level": level, "expected_access_version": version}, revoke=False)
        self.assertEqual(grant("VIEW", 0)[1]["status"], "ACCESS_GRANTED")
        self.assertEqual(grant("EDIT", 0)[1]["status"], "ACCESS_VERSION_CONFLICT", "stale roster version")
        self.assertEqual(self.gateway.change_access("a", self.deck_id, SANTIAGO[1], {"expected_access_version": 1},
                                                    revoke=True)[1]["status"], "ACCESS_REVOKED")
        self.assertEqual(self.gateway.change_access("a", self.deck_id, SANTIAGO[1],
                                                    {"access_level": "OWNER", "expected_access_version": 3},
                                                    revoke=False)[0], 400)


class RecoveryTests(EditingFixture):
    """#72: permission loss keeps edits; regrant opens a review that never resumes by itself."""

    def held_edit_after_revocation(self) -> tuple[str, str]:
        self.open("b")
        _, created = self.gateway.create_element("b", self.deck_id, self.slide_id,
                                                 {"kind": "rectangle", "configuration": RECT})
        element_id = created["intention"]["element_id"]
        self.gateway.refresh_watch("b")
        self.gateway.set_online("b", False)
        _, update = self.gateway.update_element("b", self.deck_id, element_id, {
            "patch": {"x": 7000}, "fencing_token": 1, "expected_version": 1})
        del self.deck["grants"][SANTIAGO[1]]  # Sofia revokes while Santiago is offline
        self.gateway.set_online("b", True)
        time.sleep(0.5)
        return element_id, update["intention"]["request_id"]

    def test_revocation_preserves_the_edit_and_stops_the_gate(self) -> None:
        _, request_id = self.held_edit_after_revocation()
        view = self.gateway.seat("b").snapshots.get("journal") or self.gateway._journal_view(
            self.deck_id, self.gateway.seat("b").journals[self.deck_id])
        self.assertIn(request_id, view["denied"])
        self.assertTrue(view["gate"]["requires_explicit_reconciliation"])
        self.assertEqual(self.gateway.resume_journal("b", self.deck_id)[1]["status"], "REVIEW_INCOMPLETE")

    def test_regrant_review_and_resubmit_with_fresh_lock_and_new_id(self) -> None:
        element_id, request_id = self.held_edit_after_revocation()
        self.deck["grants"][SANTIAGO[1]] = "EDIT"
        self.open("b")
        code, review = self.gateway.review_intention("b", self.deck_id, request_id)
        self.assertEqual((code, review["proposed"], review["current"]["configuration"]["x"]),
                         (200, {"x": 7000}, RECT["x"]))
        code, body = self.gateway.resubmit_intention("b", self.deck_id, request_id, {})
        self.assertEqual((code, body["status"]), (200, "RESUBMITTED"), body)
        updates = self.calls("b", "update_element")
        self.assertNotEqual(updates[-1][0], request_id, "a reviewed resubmission has a new request ID")
        self.assertEqual(self.deck["slides"][0]["elements"][0]["configuration"]["x"], 7000)
        code, body = self.gateway.resume_journal("b", self.deck_id)
        self.assertEqual((code, body["status"]), (200, "RESUMED"))
        self.assertFalse(body["gate"]["suspended"])

    def test_discard_and_receipts(self) -> None:
        _, request_id = self.held_edit_after_revocation()
        self.deck["grants"][SANTIAGO[1]] = "EDIT"
        self.open("b")
        FakeClient.receipt_status = "COMMITTED_SUCCESS"
        code, body = self.gateway.check_receipt("b", self.deck_id, request_id)
        self.assertEqual((code, body["receipt"]), (200, "UNKNOWN"), "a terminal denial is not re-classified")
        code, body = self.gateway.discard_intention("b", self.deck_id, request_id)
        self.assertEqual((code, body["status"]), (200, "DISCARDED"))
        self.assertNotIn(request_id, body["denied"], "dismissed denials leave the review list")
        lifecycle = next(i["lifecycle"] for i in body["intentions"] if i["request_id"] == request_id)
        self.assertEqual(lifecycle, "REJECTED_FINAL", "but stay in the journal as history")
        self.assertEqual(self.gateway.resume_journal("b", self.deck_id)[1]["status"], "RESUMED")

    def test_review_needs_online(self) -> None:
        self.gateway.set_online("a", False)
        self.assertEqual(self.gateway.resume_journal("a", self.deck_id), (409, {"status": "REVIEW_NEEDS_ONLINE"}))


class ChaosAndActivityTests(EditingFixture):
    """#73: chaos controls only with --chaos; the activity feed records calls per seat."""

    def test_chaos_is_refused_unless_enabled_and_validates_targets(self) -> None:
        from unittest.mock import patch
        import os
        os.environ["PORT"] = "8080"
        self.addCleanup(os.environ.pop, "PORT", None)
        self.assertEqual(self.gateway.chaos({"action": "kill", "target": "n1"}), (403, {"status": "CHAOS_DISABLED"}))
        self.gateway.chaos_enabled = True
        for bad in ({"action": "rm"}, {"action": "kill", "target": "n9"}, {"action": "partition", "minority": "x"}):
            self.assertEqual(self.gateway.chaos(bad)[0], 400, bad)
        with patch.object(ui_gateway.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertEqual(self.gateway.chaos({"action": "kill", "target": "leader"})[1]["command"], "kill leader")
            self.assertEqual(self.gateway.chaos({"action": "partition", "minority": "n2"})[1]["command"],
                             "partition n2 / n1 n3")
            self.assertEqual(self.gateway.chaos({"action": "pause", "target": "n1"})[1]["command"], "pause n1")
            self.assertEqual(self.gateway.chaos({"action": "start", "target": "n3"})[1]["command"], "start n3")
            self.assertEqual(self.gateway.chaos({"action": "heal"})[1]["command"], "heal")
        self.assertEqual(run.call_count, 5)
        self.assertNotIn("PORT", run.call_args.kwargs["env"], "a restarted replica must not take the gateway's port")
        # No pipes: a started replica must not inherit (and hold open) the gateway's output.
        self.assertNotIn("capture_output", run.call_args.kwargs)
        self.assertNotEqual(run.call_args.kwargs["stdout"], ui_gateway.subprocess.PIPE)
        self.assertIn("$ chaos.py heal", (self.run_dir / "ui_chaos.log").read_text())

    def test_activity_records_edits_and_folds_polling_into_sync_lines(self) -> None:
        self.activity_events.clear()
        self.create()
        self.gateway.refresh_watch("a")
        self.gateway.renew_held_locks("a")
        entries = [entry for event in self.activity_events if event["seat_id"] == "a" for entry in event["entries"]]
        operations = [entry["operation"] for entry in entries]
        self.assertIn("create_element", operations)
        self.assertIn("sync", operations)
        self.assertNotIn("get_deck_preview", operations, "polling reads are folded")
        self.assertNotIn("renew_lock", operations, "renewals would flood the feed")
        edit = next(entry for entry in entries if entry["operation"] == "create_element")
        self.assertEqual((edit["kind"], edit["status"]), ("edit", "CREATED_AND_LOCKED"))
        self.assertEqual(len(edit["request_id"]), 8)
        sync = next(entry for entry in entries if entry["operation"] == "sync")
        self.assertGreaterEqual(sync["reads"], 3)
        self.assertTrue(sync["changed"])
        # A poll that finds nothing new adds no line (after background refreshes settle).
        time.sleep(0.4)
        self.gateway.refresh_watch("a")
        before = len(self.gateway.seat("a").activity)
        self.gateway.refresh_watch("a")
        self.assertEqual(len(self.gateway.seat("a").activity), before)
        self.assertLessEqual(len(self.gateway.seat("a").activity), ui_gateway.ACTIVITY_LIMIT)


class DraftTests(GatewayTestBase):
    """ADR-012: create and edit a private local draft, online or offline, then publish it."""

    def setUp(self) -> None:
        super().setUp()
        self.assertEqual(self.gateway.login("a", SOFIA[0], "pw")[1]["status"], "AUTHENTICATED")
        time.sleep(0.2)
        self.events = self.gateway.events.subscribe("a")

    def drain(self) -> list[dict]:
        events = []
        while not self.events.empty():
            events.append(self.events.get_nowait())
        return events

    def cluster_calls(self) -> list[str]:
        return [op for _, op, _ in self.gateway.seat("a").client.calls]

    def offline_draft(self) -> tuple[str, str]:
        self.gateway.set_online("a", False)
        before = len(self.cluster_calls())
        code, body = self.gateway.create_deck("a", "Offline idea")
        self.assertEqual((code, body["status"]), (200, "DRAFT_CREATED"))
        deck_id = body["deck"]["deck_id"]
        self.gateway.set_watch("a", deck_id)
        time.sleep(0.3)
        slide_id = self.gateway.seat("a").snapshots["slide"]["slide_id"]
        self.calls_before = before
        return deck_id, slide_id

    def test_a_draft_is_created_listed_and_opened_offline_without_the_cluster(self) -> None:
        deck_id, _ = self.offline_draft()
        events = self.drain()
        drafts = [e["data"]["drafts"] for e in events if e["type"] == "drafts"][-1]
        self.assertEqual([(d["deck_id"], d["name"], d["slide_count"]) for d in drafts],
                         [(deck_id, "Offline idea", 1)])
        deck = self.gateway.seat("a").snapshots["deck"]
        self.assertEqual((deck["draft"], deck["effective_access"], deck["owner"]["first_name"]),
                         (True, "OWNER", "Sofia"))
        self.assertEqual(self.cluster_calls()[self.calls_before:], [])

    def test_draft_edits_apply_locally_and_validate(self) -> None:
        deck_id, slide_id = self.offline_draft()
        code, body = self.gateway.create_element("a", deck_id, slide_id, {"kind": "rectangle", "configuration": RECT})
        self.assertEqual(body["status"], "DRAFT_SAVED")
        element_id = body["element_id"]
        self.assertEqual(self.gateway.element_action("a", deck_id, element_id, "acquire_lock", {})[1]["status"],
                         "DRAFT_SAVED", "no lock needed in a private draft")
        self.assertEqual(self.gateway.update_element("a", deck_id, element_id, {
            "patch": {"fill": "#E0A100FF"}, "fencing_token": 1, "expected_version": 1})[1]["status"], "DRAFT_SAVED")
        self.assertEqual(self.gateway.update_element("a", deck_id, element_id, {
            "patch": {"width": 99}, "fencing_token": 1, "expected_version": 1})[0], 200)
        self.assertEqual(self.gateway.slide_action("a", deck_id, "create_slide", None, {
            "expected_deck_version": 0, "insert_after_slide_id": slide_id})[1]["status"], "DRAFT_SAVED")
        self.assertEqual(self.gateway.update_deck_settings("a", deck_id, {
            "expected_deck_settings_version": 0, "patch": {"name": "Renamed offline"}})[1]["status"], "DRAFT_SAVED")
        draft = self.gateway.seat("a").client.load_draft(deck_id)
        self.assertEqual(draft["metadata"]["name"], "Renamed offline")
        self.assertEqual(len(draft["slides"]), 2)
        element = draft["slides"][0]["elements"][0]
        self.assertEqual((element["configuration"]["fill"], element["configuration"]["width"]), ("#E0A100FF", 99))
        # The model's rules still apply to draft edits.
        code, body = self.gateway.update_element("a", deck_id, element_id, {
            "patch": {"fill": "blue"}, "fencing_token": 1, "expected_version": 1})
        self.assertEqual((code, body["status"]), (400, "INVALID_ELEMENT"))
        self.gateway.element_action("a", deck_id, element_id, "delete_element", {"fencing_token": 1, "expected_version": 1})
        self.assertEqual(self.gateway.seat("a").client.load_draft(deck_id)["slides"][0]["elements"], [])
        self.assertEqual(self.cluster_calls()[self.calls_before:], [])
        time.sleep(0.3)
        revisions = [e["data"]["applied_index"] for e in self.drain() if e["type"] == "deck"]
        self.assertEqual(revisions, sorted(revisions), "draft views never look stale")

    def test_publishing_needs_online_then_turns_the_draft_into_an_owned_deck(self) -> None:
        deck_id, slide_id = self.offline_draft()
        self.gateway.create_element("a", deck_id, slide_id, {"kind": "rectangle", "configuration": RECT})
        self.assertEqual(self.gateway.publish_draft("a", deck_id), (409, {"status": "PUBLISH_NEEDS_ONLINE"}))
        self.gateway.set_online("a", True)
        time.sleep(0.3)
        code, body = self.gateway.publish_draft("a", deck_id)
        self.assertEqual((code, body["status"]), (200, "PUBLISHED"))
        published = FakeClient.decks[deck_id]
        self.assertEqual((published["owner_user_id"], len(published["slides"][0]["elements"])), (SOFIA[1], 1))
        self.assertEqual(self.gateway._drafts(self.gateway.seat("a")), [])
        self.assertEqual([d["deck_id"] for d in self.gateway.seat("a").decks["owned"]], [deck_id])
        time.sleep(0.4)
        self.assertNotIn("draft", self.gateway.seat("a").snapshots["deck"], "now read from the leader")
        self.assertEqual(self.gateway.publish_draft("a", deck_id)[0], 404)

    def test_drafts_belong_to_their_account(self) -> None:
        deck_id, _ = self.offline_draft()
        self.gateway.set_online("a", True)
        self.gateway.logout("a")
        self.gateway.login("a", SANTIAGO[0], "pw")
        self.assertEqual(self.gateway._drafts(self.gateway.seat("a")), [])
        self.assertEqual(self.gateway.publish_draft("a", deck_id)[0], 404)
        self.gateway.logout("a")
        self.gateway.login("a", SOFIA[0], "pw")
        self.assertEqual([d["deck_id"] for d in self.gateway._drafts(self.gateway.seat("a"))], [deck_id])


class HttpTests(GatewayTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.static = Path(self.workspace.name) / "dist"
        self.static.mkdir()
        (self.static / "index.html").write_text("<html>ui</html>")
        (self.static / "app.js").write_text("console.log(1)")
        self.server = make_server(self.gateway, port=0, static_dir=self.static)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def request(self, method: str, path: str, body: dict | None = None, *,
                content_type: str = "application/json") -> tuple[int, str]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        payload = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": content_type} if payload is not None else {}
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        text = response.read().decode()
        connection.close()
        return response.status, text

    def test_binds_loopback_only(self) -> None:
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_login_over_http_never_returns_bearer_material(self) -> None:
        code, text = self.request("POST", "/api/seats/a/login", {"email": SOFIA[0], "password": "pw"})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(text)["status"], "AUTHENTICATED")
        for forbidden in (SECRET_TOKEN, "access_token", "credential_id", "credential_generation", '"pw"'):
            self.assertNotIn(forbidden, text)
        code, text = self.request("GET", "/api/seats")
        self.assertEqual([seat["signed_in"] for seat in json.loads(text)["seats"]], [True, False])

    def test_state_changing_requests_require_json(self) -> None:
        code, text = self.request("POST", "/api/seats/a/login", {"email": SOFIA[0], "password": "pw"},
                                  content_type="application/x-www-form-urlencoded")
        self.assertEqual((code, json.loads(text)["status"]), (415, "UNSUPPORTED_MEDIA_TYPE"))
        self.assertFalse(self.gateway.seat("a").view()["signed_in"])

    def test_http_status_codes_for_gateway_level_errors(self) -> None:
        self.assertEqual(self.request("GET", "/api/seats/z")[0], 404)
        self.assertEqual(self.request("POST", "/api/seats/z/login", {"email": SOFIA[0], "password": "pw"})[0], 404)
        self.assertEqual(self.request("GET", "/api/nope")[0], 404)
        self.request("POST", "/api/seats/a/login", {"email": SOFIA[0], "password": "pw"})
        code, text = self.request("POST", "/api/seats/b/login", {"email": SOFIA[0], "password": "pw"})
        self.assertEqual((code, json.loads(text)["status"]), (409, "SEAT_ACCOUNT_IN_USE"))
        FakeClient.logout_script = [{"ok": False, "error": "NO_LEADER"}] * 1000
        code, text = self.request("POST", "/api/seats/a/logout", {})
        self.assertEqual((code, json.loads(text)["revoke_status"]), (200, "NO_LEADER"))

    def test_deck_endpoints(self) -> None:
        self.assertEqual(self.request("GET", "/api/seats/a/decks")[0], 401)
        self.request("POST", "/api/seats/a/login", {"email": SOFIA[0], "password": "pw"})
        code, text = self.request("POST", "/api/seats/a/decks", {"name": "Over HTTP"})
        self.assertEqual((code, json.loads(text)["status"]), (200, "DRAFT_CREATED"))
        deck_id = json.loads(text)["deck"]["deck_id"]
        code, text = self.request("POST", f"/api/seats/a/decks/{deck_id}/publish", {})
        self.assertEqual((code, json.loads(text)["status"]), (200, "PUBLISHED"))
        code, text = self.request("GET", "/api/seats/a/decks")
        self.assertEqual([deck["name"] for deck in json.loads(text)["owned"]], ["Over HTTP"])
        self.assertEqual(self.request("POST", "/api/seats/a/decks", {"name": ""})[0], 400)

    def test_watch_endpoint_and_reconnect_resends_snapshots(self) -> None:
        self.request("POST", "/api/seats/a/login", {"email": SOFIA[0], "password": "pw"})
        _, text = self.request("POST", "/api/seats/a/decks", {"name": "Live"})
        self.request("POST", f"/api/seats/a/decks/{json.loads(text)['deck']['deck_id']}/publish", {})
        deck_id = next(iter(FakeClient.decks))
        code, text = self.request("POST", "/api/seats/a/watch", {"deck_id": deck_id})
        self.assertEqual((code, json.loads(text)["watch"]["deck_id"]), (200, deck_id))
        time.sleep(0.3)
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        sock.sendall(b"GET /api/seats/a/events HTTP/1.1\r\nHost: x\r\n\r\n")
        received, deadline = b"", time.monotonic() + 5
        while b"event: locks" not in received and time.monotonic() < deadline:
            received += sock.recv(65536)
        sock.close()
        for event_type in (b"event: deck", b"event: slide", b"event: locks"):
            self.assertIn(event_type, received)

    def test_editing_routes_map_verbs_and_require_json(self) -> None:
        from ui_gateway import _mutation_route
        deck, slide, element = str(uuid4()), str(uuid4()), str(uuid4())
        for method, rest in (("PATCH", ["decks", deck, "settings"]), ("POST", ["decks", deck, "slides"]),
                             ("DELETE", ["decks", deck, "slides", slide]), ("PUT", ["decks", deck, "slide-order"]),
                             ("PATCH", ["decks", deck, "slides", slide, "settings"]),
                             ("POST", ["decks", deck, "slides", slide, "elements"]),
                             ("POST", ["decks", deck, "elements", element, "lock"]),
                             ("DELETE", ["decks", deck, "elements", element, "lock"]),
                             ("PATCH", ["decks", deck, "elements", element]),
                             ("DELETE", ["decks", deck, "elements", element])):
            self.assertIsNotNone(_mutation_route(method, rest), (method, rest))
        self.assertIsNotNone(_mutation_route("POST", ["online"]))
        self.assertIsNotNone(_mutation_route("POST", ["decks", deck, "publish"]))
        self.assertIsNotNone(_mutation_route("POST", ["offline"]))
        self.assertIsNone(_mutation_route("GET", ["decks", deck, "settings"]))
        self.assertIsNone(_mutation_route("DELETE", ["decks"]))
        self.request("POST", "/api/seats/a/login", {"email": SOFIA[0], "password": "pw"})
        code, text = self.request("DELETE", f"/api/seats/a/decks/{deck}/elements/{element}",
                                  {"fencing_token": 1, "expected_version": 1}, content_type="text/plain")
        self.assertEqual(code, 415)
        code, text = self.request("DELETE", f"/api/seats/a/decks/{deck}/elements/{element}",
                                  {"fencing_token": 1, "expected_version": 1})
        self.assertEqual((code, json.loads(text)["status"]), (409, "DECK_NOT_OPEN"))
        code, text = self.request("GET", f"/api/seats/a/decks/{deck}/journal")
        self.assertEqual((code, json.loads(text)["intentions"]), (200, []))

    def test_cluster_endpoint(self) -> None:
        code, text = self.request("GET", "/api/cluster")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(text)["leader"], "n1")

    def test_static_files_spa_fallback_and_traversal(self) -> None:
        self.assertEqual(self.request("GET", "/app.js"), (200, "console.log(1)"))
        self.assertEqual(self.request("GET", "/seat/a"), (200, "<html>ui</html>"))
        self.assertEqual(self.request("GET", "/../../etc/passwd"), (200, "<html>ui</html>"))
        self.assertEqual(self.request("GET", "/%2e%2e/ui_gateway.py")[1], "<html>ui</html>")

    def test_unbuilt_ui_is_a_clear_503(self) -> None:
        (self.static / "index.html").unlink()
        code, text = self.request("GET", "/")
        self.assertEqual(code, 503)
        self.assertIn("npm run build", text)

    def test_event_stream_sends_snapshots_then_seat_changes_without_secrets(self) -> None:
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        sock.sendall(b"GET /api/seats/a/events HTTP/1.1\r\nHost: x\r\n\r\n")
        received = b""
        deadline = time.monotonic() + 5

        def read_until(marker: bytes) -> None:
            nonlocal received
            while marker not in received and time.monotonic() < deadline:
                received += sock.recv(65536)

        read_until(b"event: cluster")
        self.assertIn(b"text/event-stream", received)
        self.assertIn(b"event: seat", received)
        self.request("POST", "/api/seats/a/login", {"email": SOFIA[0], "password": "pw"})
        read_until(b'"signed_in": true')
        sock.close()
        text = received.decode()
        self.assertIn('"first_name": "Sofia"', text)
        for forbidden in (SECRET_TOKEN, "access_token", "credential_id"):
            self.assertNotIn(forbidden, text)
        # The subscriber is removed once the browser disconnects.
        for _ in range(50):
            if self.gateway.events.subscriber_count() == 0:
                break
            self.gateway.events.publish("ping", {})
            time.sleep(0.05)
        self.assertEqual(self.gateway.events.subscriber_count(), 0)

    def test_other_seats_do_not_receive_seat_events(self) -> None:
        subscriber_b = self.gateway.events.subscribe("b")
        self.request("POST", "/api/seats/a/login", {"email": SOFIA[0], "password": "pw"})
        types = []
        while not subscriber_b.empty():
            types.append(subscriber_b.get_nowait()["type"])
        self.assertNotIn("seat", types)


def test_module_defaults_match_the_spec():
    assert ui_gateway.HOST == "127.0.0.1"
    assert ui_gateway.SEAT_IDS == ("a", "b")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
