"""Stage G issue #67: UI gateway core (ADR-020) with a fake cluster transport."""

from __future__ import annotations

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

    def __init__(self, client_dir, nodes, history_path):
        self.client_dir, self.nodes, self.history_path = Path(client_dir), nodes, Path(history_path)
        self.client_dir.mkdir(parents=True, exist_ok=True)
        self.logins: list[tuple[str, str]] = []
        self.logouts: list[str] = []
        FakeClient.instances.append(self)

    def login(self, request_id, email, password):
        self.logins.append((request_id, email))
        if FakeClient.login_script:
            return FakeClient.login_script.pop(0)
        user_id = {SOFIA[0]: SOFIA[1], SANTIAGO[0]: SANTIAGO[1]}.get(email)
        if user_id is None:
            return {"ok": True, "result": {"status": "INVALID_CREDENTIALS"}}
        (self.client_dir / "credential.json").write_text("{}")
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

    def tearDown(self) -> None:
        self.gateway.close()
        self.workspace.cleanup()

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
