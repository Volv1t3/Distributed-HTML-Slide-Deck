# ADR-020 — Browser UI Through a Credential-Owning Local Gateway

- **Status:** Accepted
- **Date:** 2026-11-27
- **Stage:** G — demonstration web UI (issue #67, specification #64)
- **Depends on:** ADR-004 (intention-preserving outbox), ADR-010 (user–client session boundary), ADR-011 (bearer rotation and revocation), ADR-016 (permission-aware client synchronization), ADR-017 (leader-bound protected reads)
- **Related:** ADR-021 (accessible-deck listing)

## 1. Context

Stage G adds a browser UI in which two demo accounts, Santiago and Sofia, sign in side by side. The replicas serve a single `POST /client` endpoint through the starter's `node.py`. That file is instructor-owned, sends no CORS headers, and is not something this stage changes.

All client-side protocol behavior lives in Python:

- **`AuthenticatedClient`:**
  - Puts the bearer token on the wire as `_auth` only at transport time.
  - Writes history with secrets redacted.
  - Fails over to another replica and follows leader redirects.
  - Keeps a durable `client_id` across restarts.
- **`JournaledClient`:** handles durable intentions, the per-deck permission gate, receipts and reconciliation.

A browser calling the replicas directly would need CORS changes in `node.py`, a TypeScript copy of that protocol, and bearer tokens held in browser storage.

## 2. Decision

Run a local gateway, `ui_gateway.py`, between the browser and the cluster.

1. **Process.** One standard-library `ThreadingHTTPServer` bound to `127.0.0.1` (default port 8080). It serves the JSON API under `/api/` and the built Svelte app from `ui/dist`. It reads replica URLs from `<run-dir>/cluster.json` each time it needs them, so it can start before the cluster and keeps working after `cluster.py down`/`up`.
2. **Seats.** A fixed set of browser seats (`a`, `b`). Each seat owns:
   - one `AuthenticatedClient` whose private directory is `ui-state/<seat>/` (mode 0700, gitignored, outside `run/`), giving each seat a stable `client_id`;
   - while signed in, a catalog profile and a fresh random `session_id` per sign-in. That ID is the lock session for element operations and `owner_session_id` for publication.
3. **Credentials never leave the gateway.**
   - The browser identifies itself only by seat ID.
   - Every JSON response and SSE event passes through a sanitizer that drops `access_token`, `credential_id`, `credential_generation`, `_auth`, passwords and every key that `is_auth_secret_key` matches.
   - Gateway requests are recorded in `<run-dir>/ui_gateway.jsonl` through the existing redacted history writer, so the Stage E/F secret scanners also cover the gateway.
4. **One account per seat.** Two seats cannot be signed in to the same account at once (`SEAT_ACCOUNT_IN_USE`, HTTP 409). The account is reserved before the login request is sent, so two concurrent sign-ins cannot both succeed. A seat must sign out before signing in again (`SEAT_ALREADY_SIGNED_IN`). This keeps lock holders and journal ownership unambiguous during a demo.
5. **Sign-out.**
   - Sign-out revokes the current credential through `revoke_access_token` with its generation fence.
   - If the cluster cannot revoke it (for example, the cluster was recreated and never issued it), the gateway still forgets it locally and reports `revoked: false`.
   - When the gateway starts, it forgets any stored seat credential, so seats always start signed out. A forgotten credential stays valid in the cluster until that client signs in again (which rotates it) or the cluster is recreated. The gateway never resends it.
6. **Request identity and retries.**
   - Each user action gets one request ID, and the gateway retries only transient failures with that same ID until a deadline (10 s by default). Transient failures are: no leader, a redirect it could not follow, quorum or ReadIndex unavailable, `AUTH_BUSY`, auth not ready, an unreachable replica, and timeouts.
   - Results from the cluster, including denials and conflicts, are returned with HTTP 200 and their own `status`.
   - Transport failures that outlast the deadline come back as typed statuses (`NO_LEADER`, `CLUSTER_UNREACHABLE`, `timeout`, ...), never as HTTP 500.
   - Malformed gateway input gets HTTP 400/404/415.
7. **Live updates.**
   - `GET /api/seats/{seat}/events` is a Server-Sent Events stream. It starts with `seat` and `cluster` snapshots, then sends typed events only when something changes, plus a keepalive comment every 15 s.
   - A background poller reads `GET /status` from every replica about once a second, in parallel with short timeouts, so a paused replica cannot stall the others. It emits `cluster` events with each replica's role, term, commit and apply indexes and auth readiness, plus the leader (the reachable `leader` with the highest term).
   - Later slices add deck events to the same stream.
8. **Same-origin only.** API requests that change state must send `Content-Type: application/json`, which an HTML form on another site cannot send without a CORS preflight that the gateway never grants. Together with the loopback bind, this is the gateway's whole browser-security boundary. It is a demonstration tool, not a multi-user server.

## 3. Consequences

- The UI reuses the tested Python client protocol unchanged. The gateway adds no business rules: it maps endpoints to operations and leaves authorization, version checks and lock fencing to the cluster.
- Data between seats always goes through the cluster: write, Raft commit, leader ReadIndex read, gateway poll, SSE. The demo shows that path, at the cost of one poll interval of latency.
- Protected reads are leader-bound, so gateway polling adds leader load that grows with the number of seats and open decks. That is acceptable for two seats, and the intervals can be configured.
- The gateway is a single point of failure for the UI but not for the cluster. Killing it loses only volatile session state; journals and seat `client_id`s persist under `ui-state/`.
