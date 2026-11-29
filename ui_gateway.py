"""Stage G local web UI gateway (ADR-020).

Holds one ``AuthenticatedClient`` per browser seat, so bearer material never
reaches the browser, and exposes a small JSON API plus a Server-Sent Events
stream. The gateway adds no business rules: the cluster stays the authority.

    python3 ui_gateway.py [--port 8080] [--run-dir run] [--state-dir ui-state] [--chaos]
"""

from __future__ import annotations

import argparse
from collections import deque
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from copy import deepcopy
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
from client_journal import EDIT_OPERATIONS, Intention, JournaledClient, Lifecycle, LocalIntentionRejected
from command_dto import (
    DeckSettingsPatchDTO, PresentationElementDTO, SlideMetadataDTO, SlideSettingsPatchDTO,
)


ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
SEAT_IDS = ("a", "b")
DEFAULT_RETRY_DEADLINE = 10.0
CLUSTER_POLL_INTERVAL = 1.0
DECK_LIST_POLL_INTERVAL = 2.0
VIEW_POLL_INTERVAL = 0.5
LOCK_RENEWAL_INTERVAL = float(os.environ.get("LOCK_RENEWAL_INTERVAL", "3.0"))
JOURNAL_EVENT_LIMIT = 50
ACTIVITY_LIMIT = 50
CHAOS_ACTIONS = frozenset({"kill", "start", "pause", "heal", "partition"})
# Event types derived from a seat's watched deck; cached so a reconnecting stream
# can be sent the current state straight away.
WATCH_EVENTS = ("deck", "slide", "locks", "journal")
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
        # Journal-backed editing (ADR-004/016): one JournaledClient per deck for this sign-in.
        self.journals: dict[str, JournaledClient] = {}
        self.edit_lock = threading.Lock()  # serializes journal access for this seat
        # Locks this seat holds and keeps renewing: (deck_id, element_id) -> fencing token.
        self.held_locks: dict[tuple[str, str], int] = {}
        self.online = True
        # Gateway calls made for this seat, newest last (spec decision 35).
        self.activity: deque = deque(maxlen=ACTIVITY_LIMIT)
        self.emitted = 0  # content events sent to this seat; tells a poll that changed something
        # Private local drafts (ADR-012): last published ``drafts`` event and, per draft,
        # a strictly increasing revision used as the events' applied_index.
        self.drafts: dict | None = None
        self.draft_revisions: dict[str, int] = {}
        # Local copy of committed reads, per deck, so decks open while offline:
        # deck_id -> {"deck": event, "slides": {slide_id: event}, "locks": {slide_id: event}}.
        self.cache: dict[str, dict] = {}

    def reset_session(self) -> None:
        """Forget per-sign-in state. Journals stay on disk for the account."""
        self.journals, self.held_locks, self.cache = {}, {}, {}
        self.drafts, self.draft_revisions = None, {}
        self.clear_watch()

    def clear_watch(self) -> None:
        self.watch, self.snapshots = None, {}

    def view(self) -> dict:
        return {"seat_id": self.seat_id, "signed_in": self.user is not None, "user": self.user,
                "online": self.online}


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
        self._activity_ids = 0
        # Its own lock: activity is recorded from paths that already hold a seat lock.
        self._activity_lock = threading.Lock()
        self._stop = threading.Event()
        self._pollers: list[threading.Thread] = []

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        for name, target in (("ui-cluster-poller", self._poll_cluster), ("ui-deck-poller", self._poll_decks),
                             ("ui-view-poller", self._poll_views), ("ui-lock-renewer", self._renew_locks)):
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
                if seat.user is not None and seat.online and self.events.subscriber_count(seat.seat_id):
                    try:
                        self.list_decks(seat.seat_id, quiet=True)
                    except Exception:  # one seat's failure must not stop the poller
                        pass
            self._stop.wait(DECK_LIST_POLL_INTERVAL)

    def _poll_views(self) -> None:
        """Refresh each watched deck about twice a second (protected leader reads)."""
        while not self._stop.is_set():
            for seat in self.seats.values():
                if not self.events.subscriber_count(seat.seat_id):
                    continue
                try:
                    if seat.watch is not None:
                        self.refresh_watch(seat.seat_id)
                    self.synchronize_journals(seat.seat_id)
                except Exception:
                    pass
            self._stop.wait(VIEW_POLL_INTERVAL)

    def _renew_locks(self) -> None:
        """Renew this gateway's held locks while their seat's stream is connected (decision 27)."""
        while not self._stop.wait(LOCK_RENEWAL_INTERVAL):
            for seat in self.seats.values():
                if seat.online and seat.held_locks and self.events.subscriber_count(seat.seat_id):
                    try:
                        self.renew_held_locks(seat.seat_id)
                    except Exception:
                        pass

    # -- views -------------------------------------------------------------

    def seat(self, seat_id: str) -> Seat | None:
        return self.seats.get(seat_id)

    def seat_views(self) -> list[dict]:
        return [seat.view() for seat in self.seats.values()]

    def cluster_view(self) -> dict:
        return {**self.cluster.snapshot(), "chaos_enabled": self.chaos_enabled}

    def refresh_cluster(self) -> dict:
        """Read every replica and publish a ``cluster`` event when anything changed."""

        try:
            snapshot = self.cluster_view()
        except RuntimeError:  # the status pool is shut down: the gateway is closing
            return self._last_cluster or {"status": "CLUSTER_NOT_RUNNING", "replicas": [], "leader": None}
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
                started = time.monotonic()
                response = self._retry(lambda: client.login(request_id, email, password))
                status = self._outcome(response)
                self.record_activity(seat, "login", request_id, status, started, kind="auth")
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
                seat.reset_session()
                seat.online = True
            finally:
                if seat.user is None and profile is not None:
                    self._release(profile["user_id"], seat_id)
        self.events.publish("seat", seat.view(), seat_id=seat_id)
        threading.Thread(target=self.list_decks, args=(seat_id,), daemon=True).start()
        self._publish_drafts(seat)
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
            seat.reset_session()
        self.events.publish("seat", seat.view(), seat_id=seat_id)
        return 200, {"status": "SIGNED_OUT", "revoked": revoked, "revoke_status": revoke_status,
                     "seat": seat.view()}

    # -- signed-in operations ----------------------------------------------

    def _signed_in_call(self, seat_id: str, operation: str, args: dict, *,
                        retry: bool = True, quiet: bool = False) -> tuple[int, dict, Seat | None]:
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
        started = time.monotonic()
        response = self._retry(attempt) if retry else attempt()
        if not quiet:
            self.record_activity(seat, operation, request_id, self._outcome(response), started)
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
            seat.reset_session()
        self.events.publish("seat", {**seat.view(), "reason": "REAUTH_REQUIRED"}, seat_id=seat.seat_id)

    def _owner(self, user_id: str) -> dict:
        profile = self._profiles_by_id.get(user_id)
        if profile is None:
            return {"user_id": user_id, "first_name": None, "last_name": None}
        return {key: profile[key] for key in ("user_id", "first_name", "last_name")}

    def list_decks(self, seat_id: str, *, quiet: bool = False) -> tuple[int, dict]:
        """``list_accessible_decks`` grouped as owned/shared; publishes ``decks`` on change."""

        code, response, seat = self._signed_in_call(seat_id, "list_accessible_decks", {}, quiet=quiet)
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

    def deck_thumbnail(self, seat_id: str, deck_id: str) -> tuple[int, dict]:
        """Read a first slide without changing the seat's watch or taking locks."""
        seat = self.seats.get(seat_id)
        if seat is None:
            return 404, {"status": "UNKNOWN_SEAT"}
        try:
            deck_id = str(UUID(deck_id))
        except ValueError:
            return 400, {"status": "INVALID_REQUEST"}
        with seat.lock:
            if seat.user is None:
                return 401, {"status": "NOT_SIGNED_IN"}
            user_id = seat.user["user_id"]
            online = seat.online
        draft = self._load_draft(seat, deck_id)
        if draft is not None:
            metadata = draft["metadata"]
            slide = deepcopy(draft["slides"][0]) if draft["slides"] else None
        elif not online:
            with seat.lock:
                entry = seat.cache.get(deck_id, {})
                deck = entry.get("deck")
                first = deck["slide_ids"][0] if deck and deck["slide_ids"] else None
                saved = entry.get("slides", {}).get(first)
                if not deck or not saved:
                    return 404, {"status": "PREVIEW_UNAVAILABLE"}
                metadata, slide = deck, deepcopy(saved["slide"])
        else:
            _, response, _ = self._signed_in_call(seat_id, "get_deck_preview", {"deck_id": deck_id}, quiet=True)
            if self._outcome(response) != "OK":
                return 403, {"status": self._outcome(response)}
            preview = response["result"]
            metadata = preview["metadata"]
            slide = None
            if preview["slide_ids"]:
                _, response, _ = self._signed_in_call(seat_id, "get_slide",
                    {"deck_id": deck_id, "slide_id": preview["slide_ids"][0]}, quiet=True)
                if self._outcome(response) != "OK":
                    return 403, {"status": self._outcome(response)}
                slide = response["result"]["slide"]
        with seat.lock:
            if seat.user is None or seat.user["user_id"] != user_id:
                return 401, {"status": "NOT_SIGNED_IN"}
        if slide is not None:
            slide["elements"].sort(key=lambda e: (e["configuration"].get("z_index", 0),
                                                  e.get("creation_sequence", 0)))
        return 200, {"status": "OK", "deck_id": deck_id,
                     "width_px": metadata["width_px"], "height_px": metadata["height_px"], "slide": slide}

    def create_deck(self, seat_id: str, name: object) -> tuple[int, dict]:
        """Create a private local draft (ADR-012) owned by the seat's account, online or offline.

        Nothing is sent to the cluster; ``publish_draft`` publishes it later.
        """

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
        with seat.lock:
            client = seat.client
        if client is None:
            return 401, {"status": "NOT_SIGNED_IN"}
        try:
            client.create_draft(presentation)
        except (ValueError, PermissionError, FileExistsError) as error:
            return 400, {"status": "INVALID_REQUEST", "detail": _first_error(error)}
        self._publish_drafts(seat)
        return 200, {"status": "DRAFT_CREATED", "deck": {"deck_id": deck_id, "name": name.strip()}}

    # -- activity feed (spec decision 35) -------------------------------------------

    def record_activity(self, seat: Seat, operation: str, request_id: str | None, status: str,
                        started: float, *, kind: str = "read", **extra: Any) -> None:
        with self._activity_lock:
            self._activity_ids += 1
            entry = {
                "id": self._activity_ids, "at": time.time(), "kind": kind, "operation": operation,
                "request_id": request_id[-8:] if request_id else None, "status": status,
                "replica": (self._last_cluster or {}).get("leader"),
                "latency_ms": round((time.monotonic() - started) * 1000), **extra,
            }
            seat.activity.append(entry)
        self.events.publish("activity", {"entries": [entry]}, seat_id=seat.seat_id)

    # -- sharing (ADR-013, ADR-018 §3/§5) -------------------------------------------

    def _profile(self, user_id: str) -> dict:
        profile = self._profiles_by_id.get(user_id)
        return profile if profile else {"user_id": user_id, "first_name": None, "last_name": None, "email": None}

    def access_state(self, seat_id: str, deck_id: object) -> tuple[int, dict]:
        """OWNER-only roster with catalog names; everyone else gets the cluster's bare denial."""
        try:
            deck_id = str(UUID(str(deck_id)))
        except ValueError:
            return 400, {"status": "INVALID_REQUEST"}
        code, response, seat = self._signed_in_call(seat_id, "query_access_state", {"deck_id": deck_id})
        status = self._outcome(response)
        if status != "OK":
            return code, {"status": "UNKNOWN_SEAT" if seat is None else status}
        result = response["result"]
        return 200, {"status": "OK", "deck_id": deck_id, "access_version": result["access_version"],
                     "grants": [{**self._profile(str(grant["target_user_id"])),
                                 "access_level": grant["access_level"]} for grant in result["grants"]]}

    def resolve_user(self, seat_id: str, deck_id: object, email: object) -> tuple[int, dict]:
        try:
            deck_id = str(UUID(str(deck_id)))
            if not isinstance(email, str) or not email.strip():
                raise ValueError("email")
        except ValueError:
            return 400, {"status": "INVALID_REQUEST"}
        code, response, seat = self._signed_in_call(seat_id, "resolve_registered_user",
                                                    {"deck_id": deck_id, "email": email})
        status = self._outcome(response)
        body: dict[str, Any] = {"status": status}
        if status == "OK":
            body["user"] = response["result"]["user"]
        return code, body

    def change_access(self, seat_id: str, deck_id: object, user_id: object, body: dict, *,
                      revoke: bool) -> tuple[int, dict]:
        """grant_access / revoke_access with the owner's rendered access_version."""
        try:
            args: dict[str, Any] = {"deck_id": str(UUID(str(deck_id))), "target_user_id": str(UUID(str(user_id))),
                                    "expected_access_version": int(body["expected_access_version"])}
            if not revoke:
                if body.get("access_level") not in {"VIEW", "EDIT"}:
                    raise ValueError("access_level")
                args["access_level"] = body["access_level"]
        except (KeyError, TypeError, ValueError):
            return 400, {"status": "INVALID_REQUEST"}
        code, response, seat = self._signed_in_call(seat_id, "revoke_access" if revoke else "grant_access", args)
        status = self._outcome(response)
        if seat is not None and response.get("ok"):
            threading.Thread(target=self.refresh_watch, args=(seat_id,), daemon=True).start()
        return code, {"status": status, "result": (response.get("result") or {}).get("value")}

    # -- permission loss, receipts and regrant review (ADR-015/016, spec decisions 19-20) -

    def _open_journal(self, seat_id: str, deck_id: object) -> tuple[Seat | None, str | None, JournaledClient | None, tuple[int, dict] | None]:
        seat = self.seats.get(seat_id)
        if seat is None:
            return None, None, None, (404, {"status": "UNKNOWN_SEAT"})
        try:
            deck_id = str(UUID(str(deck_id)))
        except ValueError:
            return seat, None, None, (400, {"status": "INVALID_REQUEST"})
        if seat.user is None or seat.client is None:
            return seat, None, None, (401, {"status": "NOT_SIGNED_IN"})
        if not seat.online:
            return seat, None, None, (409, {"status": "REVIEW_NEEDS_ONLINE"})
        with seat.edit_lock:
            journal = self._journal(seat, deck_id)
        return seat, deck_id, journal, None

    def _journal_reply(self, seat: Seat, deck_id: str, journal: JournaledClient, status: str,
                       **extra: Any) -> tuple[int, dict]:
        self._publish_journal(seat, deck_id, journal)
        threading.Thread(target=self.refresh_watch, args=(seat.seat_id,), daemon=True).start()
        return 200, {"status": status, **self._journal_view(deck_id, journal), **extra}

    def check_receipt(self, seat_id: str, deck_id: object, request_id: str) -> tuple[int, dict]:
        """Classify an uncertain intention from its receipt alone; never resends it."""
        seat, deck_id, journal, error = self._open_journal(seat_id, deck_id)
        if error:
            return error
        with seat.edit_lock:
            try:
                intention = journal.check_receipt(request_id)
            except KeyError:
                return 404, {"status": "NOT_FOUND"}
        outcome = {"COMMITTED_SUCCESS": "COMMITTED", "COMMITTED_REJECTED": "NOT_COMMITTED"}.get(
            (intention.result or {}).get("status"), "UNKNOWN")
        return self._journal_reply(seat, deck_id, journal, "OK", receipt=outcome)

    def review_intention(self, seat_id: str, deck_id: object, request_id: str) -> tuple[int, dict]:
        """What a held or conflicted intention would change, next to the current committed value."""
        seat, deck_id, journal, error = self._open_journal(seat_id, deck_id)
        if error:
            return error
        with seat.edit_lock:
            self._refresh_gate(journal)
            try:
                intention = journal.outbox.get(request_id)
            except KeyError:
                return 404, {"status": "NOT_FOUND"}
        current = None
        element_id = intention.arguments.get("element_id")
        if element_id:
            _, response, _ = self._signed_in_call(seat_id, "get_element", {"deck_id": deck_id, "element_id": element_id})
            result = response.get("result") if response.get("ok") else None
            if isinstance(result, dict) and result.get("status") == "OK":
                current = {"version": result["element_version"], "configuration": result["element"]["configuration"]}
            elif isinstance(result, dict):
                current = {"status": result.get("status")}
        return 200, {"status": "OK", "intention": _intention_summary(intention),
                     "proposed": intention.arguments.get("patch") or intention.arguments.get("element"),
                     "current": current}

    @staticmethod
    def _refresh_gate(journal: JournaledClient) -> None:
        """Observe this account's current role so review decisions use fresh permission."""
        journal.refresh_permission()

    def resubmit_intention(self, seat_id: str, deck_id: object, request_id: str, body: dict) -> tuple[int, dict]:
        """Send a reviewed intention again under a new request ID and fresh preconditions.

        Conflicts use the journal's reconciliation API. Intentions held after access
        loss are approved as replacements; element edits first take a fresh lock and
        read the current version, so an old fencing token is never resent.
        """
        seat, deck_id, journal, error = self._open_journal(seat_id, deck_id)
        if error:
            return error
        patch = body.get("patch")
        with seat.edit_lock:
            self._refresh_gate(journal)
            try:
                original = journal.outbox.get(request_id)
            except KeyError:
                return 404, {"status": "NOT_FOUND"}
            if journal.outbox.gate["last_observed_access"] not in {"OWNER", "EDIT"}:
                return 409, {"status": "ACCESS_DENIED"}
            try:
                if original.lifecycle is Lifecycle.NEEDS_MANUAL_RECONCILIATION:
                    if original.operation == "update_element":
                        journal.prepare_reconciliation(request_id)
                        journal.submit_reconciled_update(request_id, patch or original.arguments["patch"])
                    else:
                        journal.submit_reconciled_settings(request_id, patch or original.arguments["patch"])
                elif original.lifecycle is Lifecycle.PENDING_SYNC or (
                        original.lifecycle is Lifecycle.REJECTED_FINAL
                        and (original.result or {}).get("status") == "ACCESS_DENIED"):
                    arguments = self._fresh_preconditions(seat, deck_id, original, patch)
                    if arguments is None:
                        return 409, {"status": "LOCKED"}
                    journal.approve_reconciled_intention(request_id, original.operation, arguments)
                    if original.lifecycle is Lifecycle.REJECTED_FINAL:
                        self._mark_reviewed(journal, request_id)
                else:
                    return 409, {"status": "NOT_REVIEWABLE"}
            except LocalIntentionRejected as rejected:
                return 409, {"status": "LOCAL_REJECTED", "detail": str(rejected)}
            journal.synchronize()
        for intention in journal.outbox.intentions():
            self._track_locks(seat, deck_id, intention)
        return self._journal_reply(seat, deck_id, journal, "RESUBMITTED")

    def _fresh_preconditions(self, seat: Seat, deck_id: str, original: Intention, patch: object) -> dict | None:
        arguments = {key: value for key, value in original.arguments.items() if key != "session_id"}
        if isinstance(patch, dict) and patch and original.operation == "update_element":
            arguments["patch"] = patch
        operation = original.operation
        if operation in {"update_element", "delete_element", "release_lock"}:
            # Lock maintenance, not a data edit: take a fresh lock, then read the current version.
            _, response, _ = self._signed_in_call(seat.seat_id, "acquire_lock", {
                "deck_id": deck_id, "element_id": arguments["element_id"], "session_id": seat.session_id})
            result = response.get("result") if response.get("ok") else None
            if not isinstance(result, dict) or result.get("status") not in {"LOCK_ACQUIRED", "ALREADY_HELD"}:
                return None
            arguments["fencing_token"] = result["value"]["fencing_token"]
            with seat.lock:
                seat.held_locks[(deck_id, arguments["element_id"])] = arguments["fencing_token"]
            if operation != "release_lock":
                _, read, _ = self._signed_in_call(seat.seat_id, "get_element", {
                    "deck_id": deck_id, "element_id": arguments["element_id"]})
                element = read.get("result") if read.get("ok") else None
                if isinstance(element, dict) and element.get("status") == "OK":
                    arguments["expected_version"] = element["element_version"]
        elif operation in {"create_slide", "delete_slide", "reorder_slides", "update_deck_settings",
                           "update_slide_settings"}:
            _, response, _ = self._signed_in_call(seat.seat_id, "get_deck_preview", {"deck_id": deck_id})
            preview = response.get("result") if response.get("ok") else None
            if isinstance(preview, dict) and preview.get("status") == "OK":
                if "expected_deck_version" in arguments:
                    arguments["expected_deck_version"] = preview["deck_version"]
                if "expected_deck_settings_version" in arguments:
                    arguments["expected_deck_settings_version"] = preview.get("deck_settings_version", 0)
        return arguments

    def discard_intention(self, seat_id: str, deck_id: object, request_id: str) -> tuple[int, dict]:
        seat, deck_id, journal, error = self._open_journal(seat_id, deck_id)
        if error:
            return error
        with seat.edit_lock:
            try:
                original = journal.outbox.get(request_id)
                if original.lifecycle is Lifecycle.REJECTED_FINAL and (
                        original.result or {}).get("status") == "ACCESS_DENIED":
                    # A denial is terminal history; dismissing it only hides it from review.
                    self._mark_reviewed(journal, request_id)
                else:
                    journal.discard(request_id)
            except KeyError:
                return 404, {"status": "NOT_FOUND"}
            except LocalIntentionRejected as rejected:
                return 409, {"status": "LOCAL_REJECTED", "detail": str(rejected)}
        return self._journal_reply(seat, deck_id, journal, "DISCARDED")

    def resume_journal(self, seat_id: str, deck_id: object) -> tuple[int, dict]:
        """Reopen the gate once every held edit was resubmitted or discarded; never automatic."""
        seat, deck_id, journal, error = self._open_journal(seat_id, deck_id)
        if error:
            return error
        with seat.edit_lock:
            self._refresh_gate(journal)
            try:
                journal.resume_after_reconciliation()
            except LocalIntentionRejected as rejected:
                return 409, {"status": "REVIEW_INCOMPLETE", "detail": str(rejected)}
            journal.synchronize()
        return self._journal_reply(seat, deck_id, journal, "RESUMED")

    # -- chaos controls (spec decision 22, --chaos only) ---------------------------------

    def chaos(self, body: dict) -> tuple[int, dict]:
        """Run one chaos.py fault against the local cluster. Refused unless started with --chaos."""
        if not self.chaos_enabled:
            return 403, {"status": "CHAOS_DISABLED"}
        action = body.get("action")
        nodes = self.cluster.nodes() or {}
        if action not in CHAOS_ACTIONS:
            return 400, {"status": "INVALID_REQUEST"}
        if action in {"kill", "start", "pause"}:
            target = body.get("target")
            if target != "leader" and target not in nodes:
                return 400, {"status": "INVALID_REQUEST"}
            argv = [action, target]
        elif action == "partition":
            minority = body.get("minority")
            if minority not in nodes:
                return 400, {"status": "INVALID_REQUEST"}
            argv = ["partition", minority, "/", *sorted(slot for slot in nodes if slot != minority)]
        else:
            argv = ["heal"]
        # Output goes to a log file, not pipes: `start` launches a long-lived replica that
        # would inherit the pipes and keep this call waiting for them to close.
        log_path = self.run_dir / "ui_chaos.log"
        with open(log_path, "a", encoding="utf-8") as log:
            log.write(f"$ chaos.py {' '.join(argv)}\n")
            log.flush()
            # A restarted replica inherits this environment; node.py honours PORT/NODE_ID, so
            # drop per-process settings (the gateway's own PORT would hijack the replica's port).
            env = {key: value for key, value in os.environ.items()
                   if key not in {"PORT", "NODE_ID", "NODES", "RUN_DIR"}}
            completed = subprocess.run([sys.executable, str(ROOT / "chaos.py"), *argv], cwd=ROOT, env=env,
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                       timeout=30)
        self.events.publish("chaos", {"action": " ".join(argv), "ok": completed.returncode == 0})
        threading.Thread(target=self.refresh_cluster, daemon=True).start()
        return 200, {"status": "OK" if completed.returncode == 0 else "CHAOS_FAILED", "command": " ".join(argv)}

    # -- private local drafts (ADR-012) ------------------------------------------

    @staticmethod
    def _draft_file(seat: Seat, deck_id: str) -> Path:
        return seat.directory / "drafts" / f"{deck_id}.json"

    def _load_draft(self, seat: Seat, deck_id: str) -> dict | None:
        """This account's draft, or None (no draft, or one owned by another account)."""
        client = seat.client
        if client is None or not self._draft_file(seat, deck_id).exists():
            return None
        try:
            return client.load_draft(deck_id)
        except (PermissionError, ValueError, OSError):
            return None

    def _drafts(self, seat: Seat) -> list[dict]:
        directory = seat.directory / "drafts"
        drafts = []
        for path in sorted(directory.glob("*.json")) if directory.exists() else ():
            try:
                deck_id = str(UUID(path.stem))
            except ValueError:
                continue
            draft = self._load_draft(seat, deck_id)
            if draft is not None:
                drafts.append({"deck_id": deck_id, "name": draft["metadata"]["name"],
                               "slide_count": len(draft["slides"])})
        return sorted(drafts, key=lambda draft: (draft["name"], draft["deck_id"]))

    def _publish_drafts(self, seat: Seat) -> None:
        body = {"drafts": self._drafts(seat)}
        with seat.lock:
            if seat.user is None:
                return
            seat.drafts = body
        self.events.publish("drafts", body, seat_id=seat.seat_id)

    def _draft_revision(self, seat: Seat, deck_id: str, *, bump: bool = False) -> int:
        """Strictly increasing per draft, so the UI never drops a draft view as stale."""
        with seat.lock:
            current = seat.draft_revisions.get(deck_id)
            if current is None or bump:
                current = max((current or 0) + 1, time.time_ns() // 1000)
                seat.draft_revisions[deck_id] = current
            return current

    def _serve_draft(self, seat: Seat, watch: dict, draft: dict) -> None:
        deck_id = watch["deck_id"]
        revision = self._draft_revision(seat, deck_id)
        metadata = draft["metadata"]
        slide_ids = [slide["metadata"]["slide_id"] for slide in draft["slides"]]
        self._emit_watch(seat, watch, "deck", {
            "deck_id": deck_id, "name": metadata["name"], "width_px": metadata["width_px"],
            "height_px": metadata["height_px"], "owner": self._owner(str(metadata["owner_user_id"])),
            "slide_ids": slide_ids, "deck_version": 0, "deck_settings_version": 0,
            "effective_access": "OWNER", "access_version": 0, "applied_index": revision, "draft": True,
        })
        slide_id = watch["slide_id"] if watch["slide_id"] in slide_ids else (slide_ids[0] if slide_ids else None)
        if slide_id is None:
            self._emit_watch(seat, watch, "slide", {"deck_id": deck_id, "slide_id": None, "slide": None,
                                                    "deck_version": 0, "applied_index": revision})
            return
        ordinal = slide_ids.index(slide_id)
        slide = deepcopy(draft["slides"][ordinal])
        slide["metadata"]["ordinal"] = ordinal
        for index, element in enumerate(slide["elements"]):
            element["creation_sequence"] = index + 1
        slide["elements"].sort(key=lambda element: (element["configuration"].get("z_index", 0),
                                                    element["creation_sequence"]))
        self._emit_watch(seat, watch, "slide", {"deck_id": deck_id, "slide_id": slide_id, "slide": slide,
                                                "deck_version": 0, "applied_index": revision})
        # A private draft has a single writer, so it has no locks.
        self._emit_watch(seat, watch, "locks", {"deck_id": deck_id, "slide_id": slide_id, "locks": {},
                                                "applied_index": revision})

    def _edit_draft(self, seat: Seat, deck_id: str, operation: str, arguments: dict) -> tuple[int, dict]:
        """Apply one edit to the local draft snapshot; no lock, journal or network (ADR-012 §2)."""

        with seat.edit_lock:
            draft = self._load_draft(seat, deck_id)
            if draft is None:
                return 404, {"status": "NOT_FOUND"}
            slides = draft["slides"]
            changes: dict[str, Any] = {}

            def slide_by_id(slide_id: str) -> dict:
                return next(slide for slide in slides if slide["metadata"]["slide_id"] == slide_id)

            def element_by_id(element_id: str) -> tuple[dict, dict]:
                return next((slide, element) for slide in slides for element in slide["elements"]
                            if element["element_id"] == element_id)

            result: dict[str, Any] = {"status": "DRAFT_SAVED"}
            try:
                if operation in {"acquire_lock", "release_lock"}:
                    return 200, result  # nothing to lock in a single-writer draft
                if operation == "create_element":
                    slide_by_id(arguments["slide_id"])["elements"].append(arguments["element"])
                    result["element_id"] = arguments["element"]["element_id"]
                elif operation == "update_element":
                    _, element = element_by_id(arguments["element_id"])
                    validated = PresentationElementDTO.model_validate({
                        "element_id": element["element_id"], "kind": element["kind"],
                        "configuration": {**element["configuration"], **arguments["patch"]}})
                    element["configuration"] = validated.configuration.model_dump(mode="json")
                elif operation == "delete_element":
                    slide, element = element_by_id(arguments["element_id"])
                    slide["elements"].remove(element)
                elif operation == "create_slide":
                    after = arguments.get("insert_after_slide_id")
                    ids = [slide["metadata"]["slide_id"] for slide in slides]
                    slides.insert(ids.index(after) + 1 if after in ids else len(slides), arguments["slide"])
                elif operation == "delete_slide":
                    slides.remove(slide_by_id(arguments["slide_id"]))
                elif operation == "reorder_slides":
                    order = arguments["slide_ids"]
                    if sorted(order) != sorted(slide["metadata"]["slide_id"] for slide in slides):
                        return 409, {"status": "STRUCTURE_VERSION_CONFLICT"}
                    slides.sort(key=lambda slide: order.index(slide["metadata"]["slide_id"]))
                elif operation == "update_slide_settings":
                    slide_by_id(arguments["slide_id"])["metadata"].update(arguments["patch"])
                elif operation == "update_deck_settings":
                    changes.update(arguments["patch"])
                else:
                    return 400, {"status": "INVALID_REQUEST"}
                changes["slides"] = slides
                seat.client.update_draft(deck_id, changes)
            except StopIteration:
                return 404, {"status": "NOT_FOUND"}
            except (ValueError, KeyError, TypeError) as error:
                return 400, {"status": "INVALID_ELEMENT", "detail": _first_error(error)}
        self._draft_revision(seat, deck_id, bump=True)
        if operation == "update_deck_settings" or operation in {"create_slide", "delete_slide"}:
            self._publish_drafts(seat)
        threading.Thread(target=self.refresh_watch, args=(seat.seat_id,), daemon=True).start()
        return 200, result

    def publish_draft(self, seat_id: str, deck_id: object) -> tuple[int, dict]:
        """Publish a draft through authenticated Raft publication; needs the seat online."""

        seat = self.seats.get(seat_id)
        if seat is None:
            return 404, {"status": "UNKNOWN_SEAT"}
        try:
            deck_id = str(UUID(str(deck_id)))
        except ValueError:
            return 400, {"status": "INVALID_REQUEST"}
        with seat.lock:
            if seat.user is None or seat.client is None:
                return 401, {"status": "NOT_SIGNED_IN"}
            online, client = seat.online, seat.client
        if not online:
            return 409, {"status": "PUBLISH_NEEDS_ONLINE"}
        draft = self._load_draft(seat, deck_id)
        if draft is None:
            return 404, {"status": "NOT_FOUND"}
        if self.cluster.nodes() is None:
            return 200, {"status": "CLUSTER_NOT_RUNNING"}
        request_id = f"ui-{seat_id}-publish-{uuid4()}"
        response = self._retry(lambda: client.publish_draft(deck_id, request_id))
        status = self._outcome(response)
        if status in {"PUBLISHED", "DECK_ALREADY_PUBLISHED"}:
            archive = seat.directory / "drafts" / "published"
            archive.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._draft_file(seat, deck_id).replace(archive / f"{deck_id}.json")
            with seat.lock:
                seat.draft_revisions.pop(deck_id, None)
                if seat.watch is not None and seat.watch["deck_id"] == deck_id:
                    seat.snapshots = {}  # it is a shared deck now: read it from the leader
            self._publish_drafts(seat)
            self.list_decks(seat_id)
            threading.Thread(target=self.refresh_watch, args=(seat_id,), daemon=True).start()
        return 200, {"status": status, "deck": {"deck_id": deck_id, "name": draft["metadata"]["name"]}}

    # -- offline switch (spec decision 18) -------------------------------------

    def set_online(self, seat_id: str, online: bool) -> tuple[int, dict]:
        """Offline: no sends, reads or renewals for this seat; edits still journal.

        Going online resumes polling and synchronizes every journal in enqueue
        order under the intentions' original request IDs.
        """
        seat = self.seats.get(seat_id)
        if seat is None:
            return 404, {"status": "UNKNOWN_SEAT"}
        with seat.lock:
            if seat.user is None:
                return 401, {"status": "NOT_SIGNED_IN"}
            going_offline = seat.online and not online
        cached = self.prefetch_for_offline(seat_id) if going_offline else None
        with seat.lock:
            changed = seat.online != online
            seat.online = online
        if changed:
            self.events.publish("seat", seat.view(), seat_id=seat_id)
            if online:
                threading.Thread(target=self._resume, args=(seat_id,), daemon=True).start()
        body = {"status": "ONLINE" if online else "OFFLINE", "seat": seat.view()}
        if cached is not None:
            body["decks_saved_for_offline"] = cached
        return 200, body

    def _resume(self, seat_id: str) -> None:
        self.synchronize_journals(seat_id)
        self.refresh_watch(seat_id)
        self.list_decks(seat_id)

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
                seat.watch = {"deck_id": deck, "slide_id": slide}
                # Every watch request asks for a fresh view, even of the same deck and
                # slide: forget what was sent so the next refresh re-sends everything.
                seat.snapshots = {}
            watch = seat.watch
        if watch is not None:
            if self._load_draft(seat, deck) is None:
                # Load this account's journal for the deck so its history and queue show at once.
                with seat.edit_lock:
                    journal = self._journal(seat, deck)
                    if seat.online and journal.outbox.gate["suspended"]:
                        try:
                            journal.refresh_permission()  # a regrant shows as reviewable at once
                        except Exception:
                            pass
                self._publish_journal(seat, deck, journal)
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
            seat.emitted += 1
        self.events.publish(event_type, data, seat_id=seat.seat_id)

    def _deck_event(self, deck_id: str, preview: dict) -> dict:
        metadata = preview["metadata"]
        return {
            "deck_id": deck_id, "name": metadata["name"],
            "width_px": metadata["width_px"], "height_px": metadata["height_px"],
            "owner": self._owner(str(metadata.get("owner_user_id"))),
            "slide_ids": list(preview["slide_ids"]), "deck_version": preview["deck_version"],
            "deck_settings_version": preview.get("deck_settings_version", 0),
            "effective_access": preview["effective_access"], "access_version": preview["access_version"],
            "applied_index": preview["applied_index"],
        }

    def _cache(self, seat: Seat, deck_id: str, kind: str, data: dict, slide_id: str | None = None) -> None:
        with seat.lock:
            entry = seat.cache.setdefault(deck_id, {"deck": None, "slides": {}, "locks": {}})
            if kind == "deck":
                entry["deck"] = data
            else:
                entry[kind][slide_id] = data

    def prefetch_for_offline(self, seat_id: str) -> int:
        """Read every deck this seat can see (preview and all slides) into its local copy.

        Called just before going offline, so any of those decks can then be
        opened, and any slide shown, without contacting the cluster.
        """
        seat = self.seats.get(seat_id)
        if seat is None or seat.decks is None:
            return 0
        decks = [deck["deck_id"] for deck in seat.decks["owned"] + seat.decks["shared"]][:32]
        cached = 0
        for deck_id in decks:
            _, response, _ = self._signed_in_call(seat_id, "get_deck_preview", {"deck_id": deck_id}, retry=False)
            preview = response.get("result") if response.get("ok") else None
            if not isinstance(preview, dict) or preview.get("status") != "OK":
                continue
            self._cache(seat, deck_id, "deck", self._deck_event(deck_id, preview))
            for slide_id in preview["slide_ids"]:
                _, response, _ = self._signed_in_call(
                    seat_id, "get_slide", {"deck_id": deck_id, "slide_id": slide_id}, retry=False)
                slide = response.get("result") if response.get("ok") else None
                if isinstance(slide, dict) and slide.get("status") == "OK":
                    self._cache(seat, deck_id, "slides", {
                        "deck_id": deck_id, "slide_id": slide_id, "slide": slide["slide"],
                        "deck_version": slide["deck_version"], "applied_index": slide["applied_index"],
                    }, slide_id)
            cached += 1
        return cached

    def _serve_cached(self, seat: Seat) -> None:
        """Offline: show the watched deck from the local copy; never contacts the cluster."""

        with seat.lock:
            watch = dict(seat.watch) if seat.watch is not None else None
            entry = seat.cache.get(watch["deck_id"]) if watch else None
        if watch is None:
            return
        deck_id = watch["deck_id"]
        if entry is None or entry["deck"] is None:
            self.events.publish("unavailable", {"deck_id": deck_id}, seat_id=seat.seat_id)
            return
        deck = entry["deck"]
        self._emit_watch(seat, watch, "deck", deck)
        cached_slides = [slide_id for slide_id in deck["slide_ids"] if slide_id in entry["slides"]]
        slide_id = watch["slide_id"] if watch["slide_id"] in cached_slides else (
            cached_slides[0] if cached_slides else None)
        slide = entry["slides"].get(slide_id) if slide_id else None
        if slide is None:
            self._emit_watch(seat, watch, "slide", {"deck_id": deck_id, "slide_id": None, "slide": None,
                                                    "deck_version": deck["deck_version"],
                                                    "applied_index": deck["applied_index"]})
            return
        self._emit_watch(seat, watch, "slide", slide)
        self._emit_watch(seat, watch, "locks", entry["locks"].get(slide_id) or {
            "deck_id": deck_id, "slide_id": slide_id, "locks": {}, "applied_index": slide["applied_index"]})
        self._record_projection(seat, deck_id, deck, slide)

    def refresh_watch(self, seat_id: str) -> None:
        """One polling cycle: preview, the viewed slide, then lock status of its elements."""

        seat = self.seats.get(seat_id)
        if seat is None:
            return
        with seat.lock:
            watching = seat.watch["deck_id"] if seat.watch is not None else None
        draft = self._load_draft(seat, watching) if watching else None
        if draft is not None:
            with seat.lock:
                watch = dict(seat.watch) if seat.watch is not None else None
            if watch is not None and watch["deck_id"] == watching:
                self._serve_draft(seat, watch, draft)  # private draft: local, never the cluster
            return
        if not seat.online:
            self._serve_cached(seat)  # offline: the local copy, no protected reads
            return
        with seat.lock:
            watch = dict(seat.watch) if seat.watch is not None else None
            previous_deck = seat.snapshots.get("deck")
        if watch is None:
            return
        deck_id = watch["deck_id"]

        reads: list[str] = []
        started = time.monotonic()
        emitted_before = seat.emitted

        def read(operation: str, args: dict) -> dict | None:
            if not seat.online:
                return None  # went offline mid-cycle: stop reading at once
            _, response, _ = self._signed_in_call(seat_id, operation, {"deck_id": deck_id, **args},
                                                  retry=False, quiet=True)
            reads.append(self._outcome(response))
            return response["result"] if response.get("ok") and isinstance(response.get("result"), dict) else None

        try:
            self._refresh_from_leader(seat, watch, previous_deck, deck_id, read)
        finally:
            # One line per poll that changed something or failed; quiet polls stay out of the feed.
            changed = seat.emitted != emitted_before
            worst = next((status for status in reads if status != "OK"), "OK")
            if reads and (changed or worst != "OK"):
                self.record_activity(seat, "sync", None, worst, started, kind="sync", reads=len(reads),
                                     changed=changed)

    def _refresh_from_leader(self, seat: Seat, watch: dict, previous_deck: dict | None, deck_id: str,
                             read: Callable[[str, dict], dict | None]) -> None:
        seat_id = seat.seat_id
        preview = read("get_deck_preview", {})
        if preview is None:
            return  # transient: keep showing the last committed state
        if preview.get("status") != "OK":
            # ACCESS_DENIED: revoked, or never shared. Stop content polling at once.
            with seat.lock:
                if seat.watch != watch:
                    return
                seat.clear_watch()
            journal = seat.journals.get(deck_id)
            preserved = None
            if journal is not None:
                with seat.edit_lock:
                    preserved = self._journal_view(deck_id, journal)
            self.events.publish("denied", {"deck_id": deck_id, "status": preview.get("status"),
                                           "journal": preserved}, seat_id=seat_id)
            threading.Thread(target=self.list_decks, args=(seat_id,), daemon=True).start()
            return
        deck = self._deck_event(deck_id, preview)
        self._cache(seat, deck_id, "deck", deck)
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
        slide_event = {
            "deck_id": deck_id, "slide_id": slide_id, "slide": slide["slide"],
            "deck_version": slide["deck_version"], "applied_index": slide["applied_index"],
        }
        self._cache(seat, deck_id, "slides", slide_event, slide_id)
        self._emit_watch(seat, watch, "slide", slide_event)
        self._record_projection(seat, deck_id, deck, slide)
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
        with seat.lock:
            # Stop renewing locks this seat no longer holds on the viewed slide.
            for element in slide["slide"]["elements"]:
                key = (deck_id, element["element_id"])
                held = locks.get(element["element_id"])
                if key in seat.held_locks and not (held and held["mine"]):
                    seat.held_locks.pop(key, None)
        self._cache(seat, deck_id, "locks", {"deck_id": deck_id, "slide_id": slide_id, "locks": locks,
                                             "applied_index": applied}, slide_id)
        self._emit_watch(seat, watch, "locks", {"deck_id": deck_id, "slide_id": slide_id, "locks": locks,
                                                "applied_index": applied})

    # -- journal-backed editing (ADR-004, ADR-016, ADR-020) ----------------------

    def _journal(self, seat: Seat, deck_id: str) -> JournaledClient:
        """This sign-in's journal for one deck; files persist per account and deck."""

        journal = seat.journals.get(deck_id)
        if journal is not None:
            return journal
        user, client = seat.user, seat.client
        directory = seat.directory / "journals" / user["user_id"]
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        replica = (self._last_cluster or {}).get("leader") or sorted(seat.client_nodes or {"n1": ""})[0]
        transport = _JournalTransport(self, client, seat)
        journal = JournaledClient(
            client.client_id, directory / f"{deck_id}.jsonl", seat.session_id,
            request_sender=transport.send, local_replica=replica, leader_replica=replica,
            user_id=user["user_id"], deck_id=deck_id,
        )
        seat.journals[deck_id] = journal
        return journal

    def _record_projection(self, seat: Seat, deck_id: str, deck: dict, slide: dict | None) -> None:
        """Tell the deck's journal which slides and elements exist, from the latest reads."""

        journal = seat.journals.get(deck_id)
        if journal is None:
            return
        slides = {slide_id: {"metadata": {"slide_id": slide_id}, "elements": []}
                  for slide_id in deck["slide_ids"]}
        applied = deck["applied_index"]
        if slide is not None and slide.get("slide"):
            slides[slide["slide"]["metadata"]["slide_id"]] = slide["slide"]
            applied = max(applied, slide["applied_index"])
        with seat.edit_lock:
            journal.outbox.record_base_projection({
                "deck_id": deck_id, "applied_index": applied, "deck_version": deck["deck_version"],
                "deck_settings_version": deck.get("deck_settings_version"), "slide_ids": deck["slide_ids"],
                "metadata": None, "slides": slides, "elements": {}, "locks": {},
            })

    @staticmethod
    def _reviewed_file(journal: JournaledClient) -> Path:
        return journal.outbox.journal_path.with_suffix(".reviewed.json")

    def _reviewed(self, journal: JournaledClient) -> set[str]:
        """Denied intentions the user already resubmitted or dismissed (kept as history)."""
        try:
            return set(json.loads(self._reviewed_file(journal).read_text()))
        except (OSError, ValueError):
            return set()

    def _mark_reviewed(self, journal: JournaledClient, request_id: str) -> None:
        reviewed = self._reviewed(journal) | {request_id}
        self._reviewed_file(journal).write_text(json.dumps(sorted(reviewed)))

    def _journal_view(self, deck_id: str, journal: JournaledClient) -> dict:
        intentions = journal.outbox.intentions()[-JOURNAL_EVENT_LIMIT:]
        return {
            "deck_id": deck_id,
            "gate": {key: journal.outbox.gate[key] for key in (
                "suspended", "requires_explicit_reconciliation", "last_observed_access")},
            "intentions": [_intention_summary(intention) for intention in intentions],
            # The outbox's own local-only view of what is not yet committed.
            "speculative": journal.outbox.speculative_projection,
            "receipt_required": journal.outbox.receipt_required(),
            "denied": [intention.request_id for intention in journal.outbox.denied_recovery_view()
                       if intention.request_id not in self._reviewed(journal)],
        }

    def _publish_journal(self, seat: Seat, deck_id: str, journal: JournaledClient) -> None:
        view = self._journal_view(deck_id, journal)
        with seat.lock:
            if seat.snapshots.get("journal") == view:
                return
            if seat.watch is not None and seat.watch["deck_id"] == deck_id:
                seat.snapshots["journal"] = view
        self.events.publish("journal", view, seat_id=seat.seat_id)

    def _track_locks(self, seat: Seat, deck_id: str, intention: Intention) -> None:
        """Keep renewing locks this seat's committed intentions acquired; stop on release."""

        if intention.lifecycle is not Lifecycle.COMMITTED:
            return
        element_id = intention.arguments.get("element_id") or (
            intention.arguments.get("element") or {}).get("element_id")
        value = (intention.result or {}).get("value") or {}
        key = (deck_id, str(element_id))
        with seat.lock:
            if intention.operation in {"create_element", "acquire_lock"} and isinstance(
                    value.get("fencing_token"), int):
                seat.held_locks[key] = value["fencing_token"]
            elif intention.operation in {"release_lock", "delete_element"}:
                seat.held_locks.pop(key, None)

    def _ensure_permission(self, journal: JournaledClient) -> None:
        """Open a fresh journal's gate with a current role read (it starts suspended)."""

        gate = journal.outbox.gate
        if gate["suspended"] and not gate["requires_explicit_reconciliation"]:
            journal.refresh_permission()

    def edit(self, seat_id: str, deck_id: object, operation: str, arguments: dict) -> tuple[int, dict]:
        """Journal one editing intention and try to send it now (spec decisions 15-17)."""

        seat = self.seats.get(seat_id)
        if seat is None:
            return 404, {"status": "UNKNOWN_SEAT"}
        if operation not in EDIT_OPERATIONS or operation == "renew_lock":
            return 400, {"status": "INVALID_REQUEST"}
        try:
            deck_id = str(UUID(str(deck_id)))
        except ValueError:
            return 400, {"status": "INVALID_REQUEST"}
        with seat.lock:
            if seat.user is None or seat.client is None:
                return 401, {"status": "NOT_SIGNED_IN"}
        if self._load_draft(seat, deck_id) is not None:
            return self._edit_draft(seat, deck_id, operation, arguments)
        with seat.lock:
            watching = seat.watch is not None and seat.watch["deck_id"] == deck_id
            deck, slide = seat.snapshots.get("deck"), seat.snapshots.get("slide")
            online = seat.online
        if not watching or deck is None:
            return 409, {"status": "DECK_NOT_OPEN"}
        with seat.edit_lock:
            journal = self._journal(seat, deck_id)
        self._record_projection(seat, deck_id, deck, slide)
        with seat.edit_lock:
            try:
                if online:
                    self._ensure_permission(journal)
                if operation in {"update_element", "delete_element", "release_lock"} and arguments.get("fencing_token") is None:
                    if online:
                        return 409, {"status": "STALE_TOKEN"}
                    # Selection is local offline. Record an acquisition prerequisite only
                    # when an edit is saved; it is not sent until synchronization resumes.
                    pending = journal.outbox.intentions()
                    element_id = arguments["element_id"]
                    has_creator = any(i.operation == "create_element" and
                        i.arguments.get("element", {}).get("element_id") == element_id and
                        i.lifecycle is Lifecycle.PENDING_SYNC for i in pending)
                    has_acquire = any(i.operation == "acquire_lock" and
                        i.arguments.get("element_id") == element_id and
                        i.lifecycle is Lifecycle.PENDING_SYNC for i in pending)
                    if not has_creator and not has_acquire:
                        journal.enqueue("acquire_lock", {"deck_id": deck_id, "element_id": element_id})
                intention = journal.enqueue(operation, {"deck_id": deck_id, **arguments})
            except LocalIntentionRejected as error:
                return 409, {"status": "LOCAL_REJECTED", "detail": str(error)}
            if online:
                journal.synchronize()
            intention = journal.outbox.get(intention.request_id)
        self._track_locks(seat, deck_id, intention)
        self._publish_journal(seat, deck_id, journal)
        threading.Thread(target=self.refresh_watch, args=(seat_id,), daemon=True).start()
        result = intention.result if intention.lifecycle is not Lifecycle.PENDING_SYNC else None
        status = (result or {}).get("status") or intention.lifecycle.value
        body = {"status": status, "intention": _intention_summary(intention)}
        if result is not None:
            body["result"] = self._public_result(result)
        return 200, body

    def _public_result(self, result: dict) -> dict:
        """A committed result for the browser: lock owners by name, never by session."""

        value = dict(result.get("value") or {})
        owner_session = value.pop("owner_session", None)
        if owner_session is not None:
            holder = self._lock_holder(owner_session)
            value["holder"] = None if holder is None else {
                key: holder[key] for key in ("seat_id", "first_name", "last_name", "email")}
        return {**result, "value": value}

    def synchronize_journals(self, seat_id: str) -> None:
        """Send any eligible queued intentions (poll tick); publishes journal changes."""

        seat = self.seats.get(seat_id)
        if seat is None or not seat.online or seat.user is None:
            return
        for deck_id, journal in list(seat.journals.items()):
            with seat.edit_lock:
                pending = [i for i in journal.outbox.intentions() if i.lifecycle is Lifecycle.PENDING_SYNC]
                if not pending:
                    continue
                self._ensure_permission(journal)
                sent = journal.synchronize()
            for intention in sent:
                self._track_locks(seat, deck_id, journal.outbox.get(intention.request_id))
            self._publish_journal(seat, deck_id, journal)

    def journal_state(self, seat_id: str, deck_id: object) -> tuple[int, dict]:
        seat = self.seats.get(seat_id)
        if seat is None:
            return 404, {"status": "UNKNOWN_SEAT"}
        try:
            deck_id = str(UUID(str(deck_id)))
        except ValueError:
            return 400, {"status": "INVALID_REQUEST"}
        if seat.user is None:
            return 401, {"status": "NOT_SIGNED_IN"}
        with seat.edit_lock:
            journal = self._journal(seat, deck_id)
            return 200, {"status": "OK", **self._journal_view(deck_id, journal)}

    def renew_held_locks(self, seat_id: str) -> None:
        """One renewal pass. Renewal is lock maintenance, not a journaled edit."""

        seat = self.seats.get(seat_id)
        if seat is None or not seat.online:
            return  # offline: locks are left to expire; a later edit reports STALE_TOKEN
        with seat.lock:
            held = dict(seat.held_locks)
            session_id = seat.session_id
        for (deck_id, element_id), token in held.items():
            _, response, _ = self._signed_in_call(seat_id, "renew_lock", {
                "deck_id": deck_id, "element_id": element_id, "session_id": session_id,
                "fencing_token": token}, retry=False, quiet=True)
            if not response.get("ok"):
                continue  # transient: try again next interval; expiry is the server's call
            if response["result"].get("status") != "RENEWED":
                with seat.lock:
                    if seat.held_locks.get((deck_id, element_id)) == token:
                        seat.held_locks.pop((deck_id, element_id), None)
                threading.Thread(target=self.refresh_watch, args=(seat_id,), daemon=True).start()

    # -- edit request validation (before anything is journaled) ------------------

    def _element_config(self, seat_id: str, element_id: str) -> tuple[str, dict] | None:
        slide = (self.seats[seat_id].snapshots.get("slide") or {}).get("slide") or {}
        for element in slide.get("elements", ()):
            if element["element_id"] == element_id:
                return element["kind"], element["configuration"]
        return None

    def create_element(self, seat_id: str, deck_id: object, slide_id: object, body: dict) -> tuple[int, dict]:
        try:
            element = PresentationElementDTO.model_validate({
                "element_id": str(uuid4()), "kind": body.get("kind"), "version": 1,
                "configuration": body.get("configuration")}).model_dump(mode="json")
            slide = str(UUID(str(slide_id)))
        except (ValueError, TypeError) as error:
            return 400, {"status": "INVALID_ELEMENT", "detail": _first_error(error)}
        return self.edit(seat_id, deck_id, "create_element", {"slide_id": slide, "element": element})

    def update_element(self, seat_id: str, deck_id: object, element_id: object, body: dict) -> tuple[int, dict]:
        try:
            element = str(UUID(str(element_id)))
            patch, expected = body["patch"], int(body["expected_version"])
            token = None if body.get("fencing_token") is None else int(body["fencing_token"])
            if not isinstance(patch, dict) or not patch:
                raise ValueError("patch must be a non-empty object")
        except (KeyError, TypeError, ValueError):
            return 400, {"status": "INVALID_REQUEST"}
        current = self._element_config(seat_id, element)
        if current is not None:
            try:
                PresentationElementDTO.model_validate({
                    "element_id": element, "kind": current[0], "configuration": {**current[1], **patch}})
            except ValueError as error:
                return 400, {"status": "INVALID_ELEMENT", "detail": _first_error(error)}
        return self.edit(seat_id, deck_id, "update_element", {
            "element_id": element, "fencing_token": token, "expected_version": expected, "patch": patch})

    def element_action(self, seat_id: str, deck_id: object, element_id: object, operation: str,
                       body: dict) -> tuple[int, dict]:
        """acquire_lock, release_lock and delete_element."""
        try:
            arguments: dict[str, Any] = {"element_id": str(UUID(str(element_id)))}
            if operation in {"release_lock", "delete_element"}:
                arguments["fencing_token"] = None if body.get("fencing_token") is None else int(body["fencing_token"])
            if operation == "delete_element":
                arguments["expected_version"] = int(body["expected_version"])
        except (KeyError, TypeError, ValueError):
            return 400, {"status": "INVALID_REQUEST"}
        return self.edit(seat_id, deck_id, operation, arguments)

    def slide_action(self, seat_id: str, deck_id: object, operation: str, slide_id: object,
                     body: dict) -> tuple[int, dict]:
        """create_slide, delete_slide, reorder_slides and update_slide_settings."""
        try:
            if operation == "update_slide_settings":
                patch = SlideSettingsPatchDTO.model_validate(body.get("patch")).model_dump(mode="json")
                arguments: dict[str, Any] = {
                    "slide_id": str(UUID(str(slide_id))), "patch": patch,
                    "expected_slide_settings_version": int(body["expected_slide_settings_version"])}
            else:
                arguments = {"expected_deck_version": int(body["expected_deck_version"])}
                if operation == "create_slide":
                    metadata = SlideMetadataDTO.model_validate({
                        "slide_id": str(uuid4()), "background": body.get("background", "#FFFFFFFF")})
                    arguments["slide"] = {"metadata": metadata.model_dump(mode="json"), "elements": []}
                    after = body.get("insert_after_slide_id")
                    arguments["insert_after_slide_id"] = None if after is None else str(UUID(str(after)))
                elif operation == "delete_slide":
                    arguments["slide_id"] = str(UUID(str(slide_id)))
                elif operation == "reorder_slides":
                    arguments["slide_ids"] = [str(UUID(str(item))) for item in body["slide_ids"]]
        except (KeyError, TypeError, ValueError) as error:
            return 400, {"status": "INVALID_REQUEST", "detail": _first_error(error)}
        return self.edit(seat_id, deck_id, operation, arguments)

    def update_deck_settings(self, seat_id: str, deck_id: object, body: dict) -> tuple[int, dict]:
        try:
            patch = DeckSettingsPatchDTO.model_validate(body.get("patch")).model_dump(mode="json", exclude_none=True)
            expected = int(body["expected_deck_settings_version"])
        except (KeyError, TypeError, ValueError) as error:
            return 400, {"status": "INVALID_REQUEST", "detail": _first_error(error)}
        return self.edit(seat_id, deck_id, "update_deck_settings",
                         {"expected_deck_settings_version": expected, "patch": patch})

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


class _JournalTransport:
    """The sender a seat's journals call; it exposes the account checks JournaledClient expects.

    Sends go through the gateway's exact-ID retry, so a journal sees a transient
    failure only after the deadline and keeps the intention queued.
    """

    def __init__(self, gateway: Gateway, client: AuthenticatedClient, seat: Seat | None = None) -> None:
        self._gateway, self._client, self._seat = gateway, client, seat

    @property
    def client_id(self) -> str:
        return self._client.client_id

    @property
    def current_user_id(self) -> str | None:
        return self._client.current_user_id

    def register_deck_gate(self, user_id: str, deck_id: str, gate: object) -> None:
        self._client.register_deck_gate(user_id, deck_id, gate)

    def send(self, operation: str, arguments: dict, request_id: str, node: str) -> dict:
        started = time.monotonic()
        response = self._gateway._retry(lambda: self._client.call(request_id, operation, arguments))
        if self._seat is not None and not request_id.startswith("local-read-"):
            self._gateway.record_activity(self._seat, operation, request_id, self._gateway._outcome(response),
                                          started, kind="edit")
        return response


def _intention_summary(intention: Intention) -> dict:
    arguments = intention.arguments
    summary = {
        "request_id": intention.request_id, "operation": intention.operation,
        "lifecycle": intention.lifecycle.value, "status": (intention.result or {}).get("status"),
        "reason": intention.reason,
        "element_id": arguments.get("element_id") or (arguments.get("element") or {}).get("element_id"),
        "slide_id": arguments.get("slide_id"),
        # The element version a committed edit produced, ahead of the next slide read.
        "element_version": ((intention.result or {}).get("value") or {}).get("element_version"),
    }
    # What an unsent edit would change, so the UI can draw it over committed state.
    if intention.operation == "create_element":
        summary["element"] = arguments.get("element")
    elif intention.operation == "create_slide":
        summary["slide"] = arguments.get("slide")
        summary["slide_id"] = (arguments.get("slide") or {}).get("metadata", {}).get("slide_id")
        summary["insert_after_slide_id"] = arguments.get("insert_after_slide_id")
    elif intention.operation == "reorder_slides":
        summary["slide_ids"] = arguments.get("slide_ids")
    elif intention.operation in {"update_slide_settings", "update_element"}:
        summary["patch"] = arguments.get("patch")
        summary["expected_version"] = arguments.get("expected_version")
    if intention.operation in {"create_slide", "delete_slide", "reorder_slides"}:
        summary["expected_deck_version"] = arguments.get("expected_deck_version")
        summary["deck_version"] = ((intention.result or {}).get("value") or {}).get("deck_version")
    return summary


def _first_error(error: Exception) -> str:
    errors = getattr(error, "errors", None)
    if callable(errors):
        try:
            first = errors()[0]
            return str(first.get("msg", error))
        except Exception:
            pass
    return str(error).splitlines()[0] if str(error) else type(error).__name__


# ---------------------------------------------------------------------------
# HTTP layer
# ---------------------------------------------------------------------------

Route = Callable[[Gateway, str, dict], tuple[int, dict]]


def _mutation_route(method: str, rest: list[str]) -> Route | None:
    """Map ``/api/seats/{seat}/<rest>`` to a gateway call; None when nothing matches."""

    match (method, rest):
        case ("POST", ["login"]):
            return lambda g, seat, b: g.login(seat, b.get("email"), b.get("password"))
        case ("POST", ["logout"]):
            return lambda g, seat, b: g.logout(seat)
        case ("POST", ["online"]):
            return lambda g, seat, b: g.set_online(seat, True)
        case ("POST", ["offline"]):
            return lambda g, seat, b: g.set_online(seat, False)
        case ("POST", ["watch"]):
            return lambda g, seat, b: g.set_watch(seat, b.get("deck_id"), b.get("slide_id"))
        case ("POST", ["decks"]):
            return lambda g, seat, b: g.create_deck(seat, b.get("name"))
        case ("POST", ["decks", deck, "access", "resolve"]):
            return lambda g, seat, b: g.resolve_user(seat, deck, b.get("email"))
        case ("PUT", ["decks", deck, "access", user]):
            return lambda g, seat, b: g.change_access(seat, deck, user, b, revoke=False)
        case ("DELETE", ["decks", deck, "access", user]):
            return lambda g, seat, b: g.change_access(seat, deck, user, b, revoke=True)
        case ("POST", ["decks", deck, "journal", "resume"]):
            return lambda g, seat, b: g.resume_journal(seat, deck)
        case ("POST", ["decks", deck, "journal", request_id, "receipt"]):
            return lambda g, seat, b: g.check_receipt(seat, deck, request_id)
        case ("POST", ["decks", deck, "journal", request_id, "review"]):
            return lambda g, seat, b: g.review_intention(seat, deck, request_id)
        case ("POST", ["decks", deck, "journal", request_id, "resubmit"]):
            return lambda g, seat, b: g.resubmit_intention(seat, deck, request_id, b)
        case ("POST", ["decks", deck, "journal", request_id, "discard"]):
            return lambda g, seat, b: g.discard_intention(seat, deck, request_id)
        case ("POST", ["decks", deck, "publish"]):
            return lambda g, seat, b: g.publish_draft(seat, deck)
        case ("PATCH", ["decks", deck, "settings"]):
            return lambda g, seat, b: g.update_deck_settings(seat, deck, b)
        case ("POST", ["decks", deck, "slides"]):
            return lambda g, seat, b: g.slide_action(seat, deck, "create_slide", None, b)
        case ("DELETE", ["decks", deck, "slides", slide]):
            return lambda g, seat, b: g.slide_action(seat, deck, "delete_slide", slide, b)
        case ("PUT", ["decks", deck, "slide-order"]):
            return lambda g, seat, b: g.slide_action(seat, deck, "reorder_slides", None, b)
        case ("PATCH", ["decks", deck, "slides", slide, "settings"]):
            return lambda g, seat, b: g.slide_action(seat, deck, "update_slide_settings", slide, b)
        case ("POST", ["decks", deck, "slides", slide, "elements"]):
            return lambda g, seat, b: g.create_element(seat, deck, slide, b)
        case ("POST", ["decks", deck, "elements", element, "lock"]):
            return lambda g, seat, b: g.element_action(seat, deck, element, "acquire_lock", b)
        case ("DELETE", ["decks", deck, "elements", element, "lock"]):
            return lambda g, seat, b: g.element_action(seat, deck, element, "release_lock", b)
        case ("PATCH", ["decks", deck, "elements", element]):
            return lambda g, seat, b: g.update_element(seat, deck, element, b)
        case ("DELETE", ["decks", deck, "elements", element]):
            return lambda g, seat, b: g.element_action(seat, deck, element, "delete_element", b)
    return None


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
                    if len(parts) == 6 and parts[3] == "decks" and parts[5] == "thumbnail":
                        return self._json(*gateway.deck_thumbnail(seat.seat_id, parts[4]))
                    if len(parts) == 6 and parts[3] == "decks" and parts[5] == "access":
                        return self._json(*gateway.access_state(seat.seat_id, parts[4]))
                    if len(parts) == 6 and parts[3] == "decks" and parts[5] == "journal":
                        return self._json(*gateway.journal_state(seat.seat_id, parts[4]))
                return self._json(404, {"status": "NOT_FOUND"})
            except (BrokenPipeError, ConnectionResetError):
                return None
            except Exception:
                return self._json(500, {"status": "GATEWAY_ERROR"})

        def do_POST(self) -> None:  # noqa: N802
            self._mutate("POST")

        def do_PUT(self) -> None:  # noqa: N802
            self._mutate("PUT")

        def do_PATCH(self) -> None:  # noqa: N802
            self._mutate("PATCH")

        def do_DELETE(self) -> None:  # noqa: N802
            self._mutate("DELETE")

        def _mutate(self, method: str) -> None:
            """Every state-changing request: JSON body required (ADR-020 §2.8)."""
            parts = self._route()
            try:
                if method == "POST" and parts == ["api", "cluster", "chaos"]:
                    body = self._read_json()
                    if body is None:
                        return self._json(415, {"status": "UNSUPPORTED_MEDIA_TYPE"})
                    return self._json(*gateway.chaos(body))
                if len(parts) < 4 or parts[:2] != ["api", "seats"]:
                    return self._json(404, {"status": "NOT_FOUND"})
                route = _mutation_route(method, parts[3:])
                if route is None:
                    return self._json(404, {"status": "NOT_FOUND"})
                body = self._read_json()
                if body is None:
                    return self._json(415, {"status": "UNSUPPORTED_MEDIA_TYPE"})
                return self._json(*route(gateway, parts[2], body))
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
                if seat.drafts is not None:
                    self._send_event({"type": "drafts", "data": public(seat.drafts)})
                if seat.activity:
                    self._send_event({"type": "activity", "data": public({"entries": list(seat.activity)})})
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
