# ADR-021 — Self-Only Accessible-Deck Listing Through Leader ReadIndex

- **Status:** Accepted
- **Date:** 2026-11-27
- **Stage:** G — demonstration web UI (issue #66, specification #64)
- **Depends on:** ADR-012 (immutable deck owner), ADR-013 (grants and access version), ADR-015 (leader-only linearizable read boundary), ADR-017 (authorized ReadIndex pipeline and self-permission discovery), ADR-018 (legacy quarantine)
- **Related:** ADR-020 (UI gateway, Stage G)

## 1. Context

Since Stage F, every shared-deck read is leader-bound and rechecks the bearer and the caller's role after a fresh ReadIndex barrier (ADR-017). Only one of those reads is self-permission discovery: `query_grants`. It answers for a single deck ID the caller already knows.

The Stage G web UI must show a signed-in user the decks they own and the decks shared with them, and must update that list when a grant or revocation commits. With only `query_grants`, a client has to learn deck IDs some other way, for example from a registry outside the cluster. That registry would not be replicated state and would miss decks published by other clients.

## 2. Decision

Add one protected read, `list_accessible_decks`.

| Property | Decision |
| --- | --- |
| Arguments | None besides the wire-only `_auth`. Any other argument returns `INVALID_REQUEST` before a ReadIndex starts. |
| Serving replica | Leader only, through the ADR-017 pipeline: fresh current-term ReadIndex, then the apply fence, the auth-readiness check, and the bearer recheck against the applied state. Followers and leaderless replicas fail exactly as for every other protected read. |
| Who may call | Any validly authenticated actor, including one with no role on any deck. Like `query_grants`, it is self-permission discovery. |
| Result | `{status: "OK", applied_index, decks: [...], truncated}` |
| Entry fields | `deck_id`, `name`, `owner_user_id`, `effective_access` (`OWNER`/`EDIT`/`VIEW`), `access_version`, `deck_version` |
| Inclusion | Schema-3 decks where the caller's effective role at the read's applied index is not `NONE`. Unknown decks, decks with role `NONE`, and quarantined ownerless v2 decks are omitted and not counted. |
| Ordering | By `name`, then `deck_id`. |
| Size | At most `MAX_ACCESSIBLE_DECKS = 256` entries. `truncated` is `true` only when more qualify. |
| Durability | A read: no Raft entry, no dedup record, no operation receipt. |

It is implemented as `KeyValueStateMachine.list_accessible_decks` beside `query_grants`, and dispatched from `App._progress_protected_reads`.

## 3. No new disclosure

Every entry field is already available to a caller with that role:

- `get_deck_preview` returns `metadata` (including `name` and `owner_user_id`), `deck_version`, `effective_access` and `access_version` to any `VIEW`-or-higher caller.
- `query_grants` returns `effective_access` and `access_version`.

The listing reveals nothing about other users' grants, other accounts' profiles, or decks where the caller has role `NONE`. An empty list for a caller who never had access looks the same as an empty list for a caller whose last deck was revoked. The cap and the `truncated` flag count only the caller's own accessible decks.

## 4. Consistency and checker classification

The read runs through the same ReadIndex pipeline as `query_grants`, so it is linearizable: a grant or revocation committed before the read's barrier is reflected in the result.

The repository checker (`check.py`, an instructor-owned file this stage does not edit) groups histories per object, and the reference model in `spec.py` keeps one deck per object. A projection over all decks cannot be grouped that way. So `spec.GUARANTEE` classifies the operation as `linearizable_cross_deck`, which the checker places in neither its linearizability pass nor its convergence pass.

`spec.apply` still models one deck's contribution to the listing, so unit tests can cover the per-deck rule. End-to-end freshness is checked by the `stage_g_deck_listing` live scenario across grant, leader failover and revocation.

## 5. Consequences

- The UI gateway (ADR-020) can rely on the cluster as the only source of which decks a user can open. It needs no deck registry of its own.
- Polling the listing adds one leader ReadIndex per call. The gateway's polling interval controls this load.
- Pagination is deferred. If a real deployment needs more than 256 accessible decks per user, a cursor argument can be added without changing entry fields.
