"""Stage G local web UI gateway (ADR-020).

Holds one ``AuthenticatedClient`` per browser seat, so bearer material never
reaches the browser, and exposes a small JSON API plus a Server-Sent Events
stream. The gateway adds no business rules: the cluster stays the authority.

    python3 ui_gateway.py [--port 8080] [--run-dir run] [--state-dir ui-state] [--chaos]
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import queue
import threading
import time
from typing import Any, Callable
import urllib.request
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from auth_catalog import load_account_catalog
from auth_dto import is_auth_secret_key, normalize_registered_email
from authenticated_client import AuthenticatedClient


ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
SEAT_IDS = ("a", "b")
DEFAULT_RETRY_DEADLINE = 10.0
CLUSTER_POLL_INTERVAL = 1.0
DECK_LIST_POLL_INTERVAL = 2.0
VIEW_POLL_INTERVAL = 0.5
# Event types derived from a seat's watched deck; cached so a reconnecting stream
# can be sent the current state straight away.
WATCH_EVENTS = ("deck", "slide", "locks")
NEW_DECK_SIZE = (1280, 720)
NEW_SLIDE_BACKGROUND = "#FFFFFFFF"
MAX_DECK_NAME = 120
STATUS_TIMEOUT = 0.6
SSE_KEEPALIVE = 15.0

# Keys that must never appear in a browser-visible payload, in addition to
# every key ``is_auth_secret_key`` already classifies as secret.
_CREDENTIAL_KEYS = frozenset({"access_token", "credential_id", "credential_generation", "_auth"})

# Replica errors meaning "this attempt could not be served; the same request
# ID may be retried elsewhere or later" (ADR-020 §2.6).
TRANSIENT_ERRORS = frozenset({
    "NO_LEADER", "QUORUM_UNAVAILABLE", "READ_INDEX_UNAVAILABLE", "AUTH_BUSY", "AUTH_UNAVAILABLE",
    "timeout", "CLUSTER_UNREACHABLE",
})
# Exception names ``AuthenticatedClient`` reports when no replica answered.
_NETWORK_ERRORS = frozenset({
    "URLError", "ConnectionRefusedError", "ConnectionResetError", "RemoteDisconnected",
    "TimeoutError", "timeout", "OSError", "RuntimeError", "HTTPError", "IncompleteRead",
})


def public(value: Any) -> Any:
    """Return a copy safe to send to the browser: no bearer or verifier material."""

    if isinstance(value, dict):
        return {
            key: public(item) for key, item in value.items()
            if key not in _CREDENTIAL_KEYS and not is_auth_secret_key(key)
        }
    if isinstance(value, (list, tuple)):
        return [public(item) for item in value]
    return value


def _transport_status(response: dict) -> str:
    """Name a failed attempt with one typed status."""

    if "redirect" in response:
        return "NO_LEADER"
    error = str(response.get("error") or "CLUSTER_UNREACHABLE")
    if error == "timeout":
        return "timeout"
    return "CLUSTER_UNREACHABLE" if error in _NETWORK_ERRORS else error


def _is_transient(response: dict) -> bool:
    return not response.get("ok") and _transport_status(response) in TRANSIENT_ERRORS


# ---------------------------------------------------------------------------
# Cluster directory and status
# ---------------------------------------------------------------------------

def fetch_replica_status(url: str, timeout: float = STATUS_TIMEOUT) -> dict | None:
    """``GET /status`` on one replica; None when it does not answer in time."""

    try:
        with urllib.request.urlopen(url.rstrip("/") + "/status", timeout=timeout) as response:
            if response.status != 200:
                return None
            return json.loads(response.read())
    except Exception:
        return None


class ClusterDirectory:
    """Replica URLs from ``<run-dir>/cluster.json``, re-read on every use."""

    def __init__(self, run_dir: Path, status_fetcher: Callable[[str], dict | None] = fetch_replica_status):
        self.run_dir = Path(run_dir)
        self._status_fetcher = status_fetcher
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="ui-status")

    def nodes(self) -> dict[str, str] | None:
        try:
            config = json.loads((self.run_dir / "cluster.json").read_text())
            nodes = config["host_nodes"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return dict(nodes) if isinstance(nodes, dict) and nodes else None

    def snapshot(self) -> dict:
        nodes = self.nodes()
        if nodes is None:
            return {"status": "CLUSTER_NOT_RUNNING", "replicas": [], "leader": None}
        slots = sorted(nodes)
        statuses = list(self._pool.map(lambda slot: self._status_fetcher(nodes[slot]), slots))
        replicas = []
        for slot, status in zip(slots, statuses):
            if status is None:
                replicas.append({"slot": slot, "reachable": False})
                continue
            replicas.append({
                "slot": slot, "reachable": True,
                "role": status.get("role"), "term": status.get("term"),
                "leader_id": status.get("leader_id"),
                "commit_index": status.get("commit_index"), "last_applied": status.get("last_applied"),
                "auth_ready": status.get("auth_catalog_ready"),
            })
        leaders = [r for r in replicas if r.get("reachable") and r.get("role") == "leader"]
        leader = max(leaders, key=lambda r: r.get("term") or 0)["slot"] if leaders else None
        return {"status": "OK", "replicas": replicas, "leader": leader}

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


# ---------------------------------------------------------------------------
# Server-Sent Events fan-out
# ---------------------------------------------------------------------------

class EventHub:
    """Per-seat subscriber queues; events are sanitized before they are queued."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[str, list[queue.Queue]] = {seat: [] for seat in SEAT_IDS}

    def subscribe(self, seat_id: str) -> queue.Queue:
        subscriber: queue.Queue = queue.Queue(maxsize=256)
        with self._lock:
            self._subscribers[seat_id].append(subscriber)
        return subscriber

    def unsubscribe(self, seat_id: str, subscriber: queue.Queue) -> None:
        with self._lock:
            if subscriber in self._subscribers[seat_id]:
                self._subscribers[seat_id].remove(subscriber)

    def subscriber_count(self, seat_id: str | None = None) -> int:
        with self._lock:
            return sum(len(items) for seat, items in self._subscribers.items()
                       if seat_id is None or seat == seat_id)

    def publish(self, event_type: str, data: dict, *, seat_id: str | None = None) -> None:
        event = {"type": event_type, "data": public(data)}
        with self._lock:
            targets = [q for seat, items in self._subscribers.items()
                       if seat_id is None or seat == seat_id for q in items]
        for subscriber in targets:
            try:
                subscriber.put_nowait(event)
            except queue.Full:  # a stalled browser tab must not block the gateway
                pass


# ---------------------------------------------------------------------------
# Seats
# ---------------------------------------------------------------------------

class Seat:
    def __init__(self, seat_id: str, directory: Path) -> None:
        self.seat_id = seat_id
        self.directory = directory
        self.lock = threading.Lock()
        self.client: AuthenticatedClient | None = None
        self.client_nodes: dict[str, str] | None = None
        self.user: dict | None = None
        self.session_id: str | None = None
        self.decks: dict | None = None  # last published ``decks`` event for this sign-in
        # The deck and slide this seat's pane shows; None stops content polling.
        self.watch: dict | None = None
        self.snapshots: dict[str, dict] = {}  # last published event per WATCH_EVENTS type

    def clear_watch(self) -> None:
        self.watch, self.snapshots = None, {}

    def view(self) -> dict:
        return {"seat_id": self.seat_id, "signed_in": self.user is not None, "user": self.user}


class Gateway:
    """Seat, login and cluster logic, independent of HTTP so it can be tested directly."""

    def __init__(
        self,
        run_dir: Path | str = ROOT / "run",
        state_dir: Path | str = ROOT / "ui-state",
        *,
        chaos_enabled: bool = False,
        client_factory: Callable[..., AuthenticatedClient] = AuthenticatedClient,
        status_fetcher: Callable[[str], dict | None] = fetch_replica_status,
        retry_deadline: float = DEFAULT_RETRY_DEADLINE,
        retry_pause: float = 0.2,
    ) -> None:
        self.run_dir = Path(run_dir)
        self.state_dir = Path(state_dir)
        self.chaos_enabled = chaos_enabled
        self.cluster = ClusterDirectory(self.run_dir, status_fetcher)
        self.events = EventHub()
        self._client_factory = client_factory
        self._retry_deadline = retry_deadline
        self._retry_pause = retry_pause
        self._accounts_lock = threading.Lock()
        self._reserved_accounts: dict[str, str] = {}
        self._profiles = {
            str(user.profile.email): {
                "user_id": str(user.profile.user_id), "first_name": user.profile.first_name,
                "last_name": user.profile.last_name, "email": str(user.profile.email),
            }
            for user in load_account_catalog().users
        }
        self._profiles_by_id = {profile["user_id"]: profile for profile in self._profiles.values()}
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.state_dir, 0o700)
        self.seats: dict[str, Seat] = {}
        for seat_id in SEAT_IDS:
            seat = Seat(seat_id, self.state_dir / seat_id)
            # Seats always start signed out (ADR-020 §2.5): a stored credential may
            # belong to a cluster that no longer exists and is never resent.
            (seat.directory / "credential.json").unlink(missing_ok=True)
            self.seats[seat_id] = seat
        self._last_cluster: dict | None = None
        self._stop = threading.Event()
        self._pollers: list[threading.Thread] = []

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        for name, target in (("ui-cluster-poller", self._poll_cluster), ("ui-deck-poller", self._poll_decks),
                             ("ui-view-poller", self._poll_views)):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self._pollers.append(thread)

    def close(self) -> None:
        self._stop.set()
        for thread in self._pollers:
            thread.join(timeout=2)
        self.cluster.close()

    def _poll_cluster(self) -> None:
        while not self._stop.is_set():
            self.refresh_cluster()
            self._stop.wait(CLUSTER_POLL_INTERVAL)

    def _poll_decks(self) -> None:
        """Refresh each watched, signed-in seat's deck list (ADR-021 listing)."""
        while not self._stop.is_set():
            for seat in self.seats.values():
                if seat.user is not None and self.events.subscriber_count(seat.seat_id):
                    try:
                        self.list_decks(seat.seat_id)
                    except Exception:  # one seat's failure must not stop the poller
                        pass
            self._stop.wait(DECK_LIST_POLL_INTERVAL)

    def _poll_views(self) -> None:
        """Refresh each watched deck about twice a second (protected leader reads)."""
        while not self._stop.is_set():
            for seat in self.seats.values():
                if seat.watch is not None and self.events.subscriber_count(seat.seat_id):
                    try:
                        self.refresh_watch(seat.seat_id)
                    except Exception:
                        pass
            self._stop.wait(VIEW_POLL_INTERVAL)

    # -- views -------------------------------------------------------------

    def seat(self, seat_id: str) -> Seat | None:
        return self.seats.get(seat_id)

    def seat_views(self) -> list[dict]:
        return [seat.view() for seat in self.seats.values()]

    def cluster_view(self) -> dict:
        return {**self.cluster.snapshot(), "chaos_enabled": self.chaos_enabled}

    def refresh_cluster(self) -> dict:
        """Read every replica and publish a ``cluster`` event when anything changed."""

        snapshot = self.cluster_view()
        if snapshot != self._last_cluster:
            self._last_cluster = snapshot
            self.events.publish("cluster", snapshot)
        return snapshot

    def last_cluster(self) -> dict:
        return self._last_cluster if self._last_cluster is not None else self.refresh_cluster()

    # -- cluster calls -----------------------------------------------------

    def _client_for(self, seat: Seat, nodes: dict[str, str]) -> AuthenticatedClient:
        if seat.client is None or seat.client_nodes != nodes:
            seat.client = self._client_factory(seat.directory, nodes, self.run_dir / "ui_gateway.jsonl")
            seat.client_nodes = dict(nodes)
        return seat.client

    def _retry(self, attempt: Callable[[], dict]) -> dict:
        """Repeat one exact-ID attempt while it fails transiently, until the deadline."""

        deadline = time.monotonic() + self._retry_deadline
        while True:
            response = attempt()
            if not _is_transient(response) or time.monotonic() >= deadline:
                return response
            time.sleep(self._retry_pause)

    @staticmethod
    def _outcome(response: dict) -> str:
        if response.get("ok") and isinstance(response.get("result"), dict):
            return str(response["result"].get("status"))
        return _transport_status(response)

    # -- login / logout ----------------------------------------------------

    def login(self, seat_id: str, email: object, password: object) -> tuple[int, dict]:
        seat = self.seats.get(seat_id)
        if seat is None:
            return 404, {"status": "UNKNOWN_SEAT"}
        if not isinstance(email, str) or not isinstance(password, str) or not password:
            return 400, {"status": "INVALID_REQUEST"}
        try:
            email = normalize_registered_email(email)
        except ValueError:
            return 400, {"status": "INVALID_REQUEST"}
        with seat.lock:
            if seat.user is not None:
                return 409, {"status": "SEAT_ALREADY_SIGNED_IN", "seat": seat.view()}
            profile = self._profiles.get(email)
            if profile is not None and not self._reserve(profile["user_id"], seat_id):
                return 409, {"status": "SEAT_ACCOUNT_IN_USE", "seat": seat.view()}
            try:
                nodes = self.cluster.nodes()
                if nodes is None:
                    return 200, {"status": "CLUSTER_NOT_RUNNING", "seat": seat.view()}
                client = self._client_for(seat, nodes)
                request_id = f"ui-{seat_id}-login-{uuid4()}"
                response = self._retry(lambda: client.login(request_id, email, password))
                status = self._outcome(response)
                if status != "AUTHENTICATED":
                    return 200, {"status": status, "seat": seat.view()}
                user_id = str(response["result"]["user_id"])
                signed_in = self._profiles_by_id.get(user_id) or {
                    "user_id": user_id, "first_name": email, "last_name": "", "email": email,
                }
                if profile is None and not self._reserve(user_id, seat_id):
                    # Defensive: the catalog lookup missed but another seat holds the account.
                    client.logout(f"ui-{seat_id}-logout-{uuid4()}")
                    return 409, {"status": "SEAT_ACCOUNT_IN_USE", "seat": seat.view()}
                profile = signed_in
                seat.user, seat.session_id = dict(signed_in), str(uuid4())
            finally:
                if seat.user is None and profile is not None:
                    self._release(profile["user_id"], seat_id)
        self.events.publish("seat", seat.view(), seat_id=seat_id)
        threading.Thread(target=self.list_decks, args=(seat_id,), daemon=True).start()
        return 200, {"status": "AUTHENTICATED", "seat": seat.view()}

    def logout(self, seat_id: str) -> tuple[int, dict]:
        seat = self.seats.get(seat_id)
        if seat is None:
            return 404, {"status": "UNKNOWN_SEAT"}
        with seat.lock:
            if seat.user is None:
                return 200, {"status": "NOT_SIGNED_IN", "revoked": False, "seat": seat.view()}
            revoke_status = "CLUSTER_NOT_RUNNING"
            nodes = self.cluster.nodes()
            if nodes is not None and seat.client is not None:
                client = self._client_for(seat, nodes)
                request_id = f"ui-{seat_id}-logout-{uuid4()}"
                revoke_status = self._outcome(self._retry(lambda: client.logout(request_id)))
            revoked = revoke_status == "TOKEN_REVOKED"
            if not revoked:
                # The cluster could not revoke it (e.g. it was recreated): forget it locally.
                (seat.directory / "credential.json").unlink(missing_ok=True)
                seat.client, seat.client_nodes = None, None
            self._release(seat.user["user_id"], seat_id)
            seat.user, seat.session_id, seat.decks = None, None, None
            seat.clear_watch()
        self.events.publish("seat", seat.view(), seat_id=seat_id)
        return 200, {"status": "SIGNED_OUT", "revoked": revoked, "revoke_status": revoke_status,
                     "seat": seat.view()}

    # -- signed-in operations ----------------------------------------------

    def _signed_in_call(self, seat_id: str, operation: str, args: dict, *,
                        retry: bool = True) -> tuple[int, dict, Seat | None]:
        """Send one operation for a signed-in seat; returns (http code, response, seat)."""

        seat = self.seats.get(seat_id)
        if seat is None:
            return 404, {"ok": False, "error": "UNKNOWN_SEAT"}, None
        with seat.lock:
            if seat.user is None or seat.client is None:
                return 401, {"ok": False, "error": "NOT_SIGNED_IN"}, seat
            nodes = self.cluster.nodes()
            if nodes is None:
                return 200, {"ok": False, "error": "CLUSTER_NOT_RUNNING"}, seat
            client, user = self._client_for(seat, nodes), seat.user
        request_id = f"ui-{seat_id}-{operation}-{uuid4()}"
        attempt = lambda: client.call(request_id, operation, args)  # noqa: E731
        # Polling reads are not retried: the next cycle is the retry.
        response = self._retry(attempt) if retry else attempt()
        if not response.get("ok") and response.get("error") == "REAUTH_REQUIRED":
            self._expire_session(seat, user)
        return 200, response, seat

    def _expire_session(self, seat: Seat, user: dict) -> None:
        """The cluster no longer accepts this seat's bearer: sign the seat out locally."""

        with seat.lock:
            if seat.user is not user:
                return
            (seat.directory / "credential.json").unlink(missing_ok=True)
            seat.client, seat.client_nodes = None, None
            self._release(user["user_id"], seat.seat_id)
            seat.user, seat.session_id, seat.decks = None, None, None
            seat.clear_watch()
        self.events.publish("seat", {**seat.view(), "reason": "REAUTH_REQUIRED"}, seat_id=seat.seat_id)

    def _owner(self, user_id: str) -> dict:
        profile = self._profiles_by_id.get(user_id)
        if profile is None:
            return {"user_id": user_id, "first_name": None, "last_name": None}
        return {key: profile[key] for key in ("user_id", "first_name", "last_name")}

    def list_decks(self, seat_id: str) -> tuple[int, dict]:
        """``list_accessible_decks`` grouped as owned/shared; publishes ``decks`` on change."""

        code, response, seat = self._signed_in_call(seat_id, "list_accessible_decks", {})
        status = self._outcome(response)
        if status != "OK":
            body = {"status": "UNKNOWN_SEAT" if seat is None else status}
            return code, body
        result = response["result"]
        decks = [{**{key: entry[key] for key in (
            "deck_id", "name", "effective_access", "access_version", "deck_version")},
            "owner": self._owner(str(entry["owner_user_id"]))} for entry in result["decks"]]
        body = {
            "status": "OK", "applied_index": result["applied_index"], "truncated": result["truncated"],
            "owned": [deck for deck in decks if deck["effective_access"] == "OWNER"],
            "shared": [deck for deck in decks if deck["effective_access"] != "OWNER"],
        }
        comparable = {key: value for key, value in body.items() if key != "applied_index"}
        with seat.lock:
            changed = seat.user is not None and (
                seat.decks is None
                or {k: v for k, v in seat.decks.items() if k != "applied_index"} != comparable
            )
            if changed:
                seat.decks = body
        if changed:
            self.events.publish("decks", body, seat_id=seat_id)
        return 200, body

    def create_deck(self, seat_id: str, name: object) -> tuple[int, dict]:
        """Publish a private v3 deck owned by the seat's account with one blank slide."""

        if not isinstance(name, str) or not name.strip() or len(name.strip()) > MAX_DECK_NAME:
            return 400, {"status": "INVALID_REQUEST"}
        seat = self.seats.get(seat_id)
        if seat is None:
            return 404, {"status": "UNKNOWN_SEAT"}
        with seat.lock:
            user, session_id = seat.user, seat.session_id
        if user is None:
            return 401, {"status": "NOT_SIGNED_IN"}
        deck_id, slide_id = str(uuid4()), str(uuid4())
        width, height = NEW_DECK_SIZE
        presentation = {
            "schema_version": 3,
            "metadata": {"deck_id": deck_id, "name": name.strip(), "owner_session_id": session_id,
                         "owner_user_id": user["user_id"], "width_px": width, "height_px": height},
            "slides": [{"metadata": {"slide_id": slide_id, "background": NEW_SLIDE_BACKGROUND},
                        "elements": []}],
        }
        code, response, _ = self._signed_in_call(seat_id, "publish_deck", {"presentation": presentation})
        status = self._outcome(response)
        if status != "PUBLISHED":
            return code, {"status": status}
        self.list_decks(seat_id)
        return 200, {"status": "PUBLISHED", "deck": {"deck_id": deck_id, "name": name.strip()}}

    # -- watched deck: live content --------------------------------------------

    def set_watch(self, seat_id: str, deck_id: object, slide_id: object = None) -> tuple[int, dict]:
        """Choose which deck (and slide) a seat's pane shows; None stops content polling."""

        seat = self.seats.get(seat_id)
        if seat is None:
            return 404, {"status": "UNKNOWN_SEAT"}
        try:
            deck = None if deck_id is None else str(UUID(str(deck_id)))
            slide = None if slide_id is None or deck is None else str(UUID(str(slide_id)))
        except ValueError:
            return 400, {"status": "INVALID_REQUEST"}
        with seat.lock:
            if seat.user is None:
                return 401, {"status": "NOT_SIGNED_IN"}
            if deck is None:
                seat.clear_watch()
            else:
                previous = seat.watch
                seat.watch = {"deck_id": deck, "slide_id": slide}
                if previous is None or previous["deck_id"] != deck:
                    seat.snapshots = {}
                elif previous["slide_id"] != slide:
                    seat.snapshots.pop("slide", None)
                    seat.snapshots.pop("locks", None)
            watch = seat.watch
        if watch is not None:
            threading.Thread(target=self.refresh_watch, args=(seat_id,), daemon=True).start()
        return 200, {"status": "OK", "watch": watch}

    def _lock_holder(self, session_id: object) -> dict | None:
        for seat in self.seats.values():
            user = seat.user
            if user is not None and seat.session_id is not None and seat.session_id == session_id:
                return {"seat_id": seat.seat_id, "user_id": user["user_id"],
                        "first_name": user["first_name"], "last_name": user["last_name"],
                        "email": user["email"]}
        return None

    def _emit_watch(self, seat: Seat, watch: dict, event_type: str, data: dict) -> None:
        """Publish ``event_type`` only when it changed and the seat still watches ``watch``."""

        comparable = {key: value for key, value in data.items() if key != "applied_index"}
        with seat.lock:
            if seat.watch != watch:
                return
            previous = seat.snapshots.get(event_type)
            if previous is not None and {k: v for k, v in previous.items() if k != "applied_index"} == comparable:
                return
            seat.snapshots[event_type] = data
        self.events.publish(event_type, data, seat_id=seat.seat_id)

    def refresh_watch(self, seat_id: str) -> None:
        """One polling cycle: preview, the viewed slide, then lock status of its elements."""

        seat = self.seats.get(seat_id)
        if seat is None:
            return
        with seat.lock:
            watch = dict(seat.watch) if seat.watch is not None else None
            previous_deck = seat.snapshots.get("deck")
        if watch is None:
            return
        deck_id = watch["deck_id"]

        def read(operation: str, args: dict) -> dict | None:
            _, response, _ = self._signed_in_call(seat_id, operation, {"deck_id": deck_id, **args}, retry=False)
            return response["result"] if response.get("ok") and isinstance(response.get("result"), dict) else None

        preview = read("get_deck_preview", {})
        if preview is None:
            return  # transient: keep showing the last committed state
        if preview.get("status") != "OK":
            # ACCESS_DENIED: revoked, or never shared. Stop content polling at once.
            with seat.lock:
                if seat.watch != watch:
                    return
                seat.clear_watch()
            self.events.publish("denied", {"deck_id": deck_id, "status": preview.get("status")},
                                seat_id=seat_id)
            threading.Thread(target=self.list_decks, args=(seat_id,), daemon=True).start()
            return
        metadata = preview["metadata"]
        deck = {
            "deck_id": deck_id, "name": metadata["name"],
            "width_px": metadata["width_px"], "height_px": metadata["height_px"],
            "owner": self._owner(str(metadata.get("owner_user_id"))),
            "slide_ids": list(preview["slide_ids"]), "deck_version": preview["deck_version"],
            "deck_settings_version": preview.get("deck_settings_version", 0),
            "effective_access": preview["effective_access"], "access_version": preview["access_version"],
            "applied_index": preview["applied_index"],
        }
        # Only a change of this seat's own role is an access event; roster changes for
        # other users also bump access_version but leave this seat's role untouched.
        if previous_deck is not None and previous_deck["effective_access"] != deck["effective_access"]:
            self.events.publish("access", {
                "deck_id": deck_id, "effective_access": deck["effective_access"],
                "previous_access": previous_deck["effective_access"],
                "access_version": deck["access_version"],
            }, seat_id=seat_id)
        self._emit_watch(seat, watch, "deck", deck)

        slide_id = watch["slide_id"] if watch["slide_id"] in deck["slide_ids"] else (
            deck["slide_ids"][0] if deck["slide_ids"] else None)
        if slide_id is None:
            self._emit_watch(seat, watch, "slide", {"deck_id": deck_id, "slide_id": None, "slide": None,
                                                    "deck_version": deck["deck_version"],
                                                    "applied_index": deck["applied_index"]})
            self._emit_watch(seat, watch, "locks", {"deck_id": deck_id, "slide_id": None, "locks": {},
                                                    "applied_index": deck["applied_index"]})
            return
        slide = read("get_slide", {"slide_id": slide_id})
        if slide is None or slide.get("status") != "OK":
            return  # deleted between reads: the next preview shows the new slide list
        self._emit_watch(seat, watch, "slide", {
            "deck_id": deck_id, "slide_id": slide_id, "slide": slide["slide"],
            "deck_version": slide["deck_version"], "applied_index": slide["applied_index"],
        })
        locks: dict[str, dict] = {}
        applied = slide["applied_index"]
        for element in slide["slide"]["elements"]:
            status = read("read_lock_status", {"element_id": element["element_id"]})
            if status is None or status.get("status") != "OK":
                return  # incomplete lock picture: keep the previous one
            applied = max(applied, status["applied_index"])
            lock = status.get("lock")
            if lock:
                holder = self._lock_holder(lock.get("session_id"))
                locks[element["element_id"]] = {
                    "holder": holder, "mine": holder is not None and holder["seat_id"] == seat_id,
                    "fencing_token": lock.get("fencing_token"), "lease_epoch": lock.get("lease_epoch"),
                }
        self._emit_watch(seat, watch, "locks", {"deck_id": deck_id, "slide_id": slide_id, "locks": locks,
                                                "applied_index": applied})

    def _reserve(self, user_id: str, seat_id: str) -> bool:
        with self._accounts_lock:
            holder = self._reserved_accounts.get(user_id)
            if holder is not None and holder != seat_id:
                return False
            self._reserved_accounts[user_id] = seat_id
            return True

    def _release(self, user_id: str, seat_id: str) -> None:
        with self._accounts_lock:
            if self._reserved_accounts.get(user_id) == seat_id:
                del self._reserved_accounts[user_id]


# ---------------------------------------------------------------------------
# HTTP layer
# ---------------------------------------------------------------------------

def make_handler(gateway: Gateway, static_dir: Path) -> type[BaseHTTPRequestHandler]:
    static_root = static_dir.resolve()

    class Handler(BaseHTTPRequestHandler):
        server_version = "SlideDeckUIGateway/1"
        protocol_version = "HTTP/1.1"

        def log_message(self, *args: Any) -> None:  # requests are recorded in history instead
            pass

        # -- helpers -------------------------------------------------------

        def _json(self, code: int, body: dict) -> None:
            data = json.dumps(public(body)).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _read_json(self) -> dict | None:
            content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if content_type != "application/json":
                return None
            length = int(self.headers.get("Content-Length") or 0)
            if length > 64 * 1024:
                return None
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw or b"{}")
            except ValueError:
                return None
            return body if isinstance(body, dict) else None

        def _route(self) -> list[str]:
            return [part for part in urlsplit(self.path).path.split("/") if part]

        # -- verbs ---------------------------------------------------------

        def do_GET(self) -> None:  # noqa: N802 (http.server naming)
            parts = self._route()
            try:
                if parts[:1] != ["api"]:
                    return self._static(urlsplit(self.path).path)
                if parts == ["api", "cluster"]:
                    return self._json(200, gateway.last_cluster())
                if parts == ["api", "seats"]:
                    return self._json(200, {"status": "OK", "seats": gateway.seat_views()})
                if len(parts) >= 3 and parts[1] == "seats":
                    seat = gateway.seat(parts[2])
                    if seat is None:
                        return self._json(404, {"status": "UNKNOWN_SEAT"})
                    if len(parts) == 3:
                        return self._json(200, {"status": "OK", "seat": seat.view()})
                    if parts[3:] == ["events"]:
                        return self._events(seat)
                    if parts[3:] == ["decks"]:
                        return self._json(*gateway.list_decks(seat.seat_id))
                return self._json(404, {"status": "NOT_FOUND"})
            except (BrokenPipeError, ConnectionResetError):
                return None
            except Exception:
                return self._json(500, {"status": "GATEWAY_ERROR"})

        def do_POST(self) -> None:  # noqa: N802
            parts = self._route()
            try:
                if len(parts) != 4 or parts[:2] != ["api", "seats"] or parts[3] not in {
                        "login", "logout", "decks", "watch"}:
                    return self._json(404, {"status": "NOT_FOUND"})
                body = self._read_json()
                if body is None:
                    return self._json(415, {"status": "UNSUPPORTED_MEDIA_TYPE"})
                if parts[3] == "login":
                    code, result = gateway.login(parts[2], body.get("email"), body.get("password"))
                elif parts[3] == "decks":
                    code, result = gateway.create_deck(parts[2], body.get("name"))
                elif parts[3] == "watch":
                    code, result = gateway.set_watch(parts[2], body.get("deck_id"), body.get("slide_id"))
                else:
                    code, result = gateway.logout(parts[2])
                return self._json(code, result)
            except (BrokenPipeError, ConnectionResetError):
                return None
            except Exception:
                return self._json(500, {"status": "GATEWAY_ERROR"})

        # -- SSE -----------------------------------------------------------

        def _events(self, seat: Seat) -> None:
            subscriber = gateway.events.subscribe(seat.seat_id)
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                self.close_connection = True
                self._send_event({"type": "seat", "data": public(seat.view())})
                self._send_event({"type": "cluster", "data": public(gateway.last_cluster())})
                if seat.decks is not None:
                    self._send_event({"type": "decks", "data": public(seat.decks)})
                for event_type in WATCH_EVENTS:
                    snapshot = seat.snapshots.get(event_type)
                    if snapshot is not None:
                        self._send_event({"type": event_type, "data": public(snapshot)})
                while not gateway._stop.is_set():
                    try:
                        event = subscriber.get(timeout=SSE_KEEPALIVE)
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        continue
                    self._send_event(event)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                gateway.events.unsubscribe(seat.seat_id, subscriber)

        def _send_event(self, event: dict) -> None:
            payload = json.dumps(event["data"])
            self.wfile.write(f"event: {event['type']}\ndata: {payload}\n\n".encode("utf-8"))
            self.wfile.flush()

        # -- static files ----------------------------------------------------

        def _static(self, path: str) -> None:
            index = static_root / "index.html"
            if not index.exists():
                message = b"UI not built: run `npm install && npm run build` in ui/.\n"
                self.send_response(503)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(message)))
                self.end_headers()
                self.wfile.write(message)
                return
            candidate = (static_root / path.lstrip("/")).resolve()
            if not candidate.is_relative_to(static_root) or not candidate.is_file():
                candidate = index  # single-page app fallback (also for traversal attempts)
            data = candidate.read_bytes()
            content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler


def make_server(gateway: Gateway, *, port: int, static_dir: Path = ROOT / "ui" / "dist",
                host: str = HOST) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(gateway, static_dir))
    server.daemon_threads = True
    return server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Stage G local web UI gateway (ADR-020).")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--run-dir", type=Path, default=ROOT / "run")
    parser.add_argument("--state-dir", type=Path, default=ROOT / "ui-state")
    parser.add_argument("--chaos", action="store_true", help="enable replica fault controls in the UI")
    args = parser.parse_args(argv)
    gateway = Gateway(args.run_dir, args.state_dir, chaos_enabled=args.chaos)
    server = make_server(gateway, port=args.port)
    gateway.start()
    print(f"UI gateway on http://{HOST}:{args.port} (run dir {args.run_dir})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        gateway.close()


if __name__ == "__main__":
    main()
