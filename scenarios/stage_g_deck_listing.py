"""Stage G: ``list_accessible_decks`` follows grants and revocation across leader failover."""

from __future__ import annotations

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scenarios") not in sys.path:
    sys.path.insert(0, str(ROOT / "scenarios"))

import chaos
import cluster
from authenticated_client import AuthenticatedClient
from stage_a_support import wait_for_leader
from stage_d_support import append_evidence, require_status, stable_uuid, write_manifest
from stage_f_support import ACCOUNTS, assert_no_leaks, owned_deck, wait_for_activation


def main() -> None:
    scenario = "stage_g_deck_listing"
    run = ROOT / "run"
    history = run / f"{scenario}.jsonl"
    probes = run / f"{scenario}_probes.jsonl"
    manifest = run / f"{scenario}_manifest.jsonl"
    run_id = str(uuid4())

    config = cluster.load()
    assert len(config["names"]) == 3, config
    nodes = config["host_nodes"]
    leader = wait_for_leader(config)
    wait_for_activation(run)
    deck_id = stable_uuid(f"{run_id}:deck")
    slide_id = stable_uuid(f"{run_id}:slide")
    sofia_id, santiago_id = ACCOUNTS["sofia"][2], ACCOUNTS["santiago"][2]

    with TemporaryDirectory(prefix="stage-g-listing-clients-") as private_dir:
        clients = {name: AuthenticatedClient(Path(private_dir) / name, nodes, history)
                   for name in ("sofia", "santiago")}
        tokens = []
        for name, client in clients.items():
            email, password, user_id = ACCOUNTS[name]
            login = require_status(client.login(f"{run_id}:login-{name}", email, password), "AUTHENTICATED")
            assert login["user_id"] == user_id, login
            tokens.append(login["access_token"])
        sofia, santiago = clients["sofia"], clients["santiago"]

        def listing(client: AuthenticatedClient, step: str) -> list[tuple[str, str]]:
            result = require_status(client.call(f"{run_id}:list-{step}", "list_accessible_decks", {}), "OK")
            assert result["truncated"] is False, result
            return [(entry["deck_id"], entry["effective_access"]) for entry in result["decks"]]

        require_status(sofia.call(f"{run_id}:publish", "publish_deck", {
            "deck_id": deck_id, **owned_deck(deck_id, [slide_id], name="Stage G listing",
                                             owner_user_id=sofia_id),
        }), "PUBLISHED")
        assert listing(sofia, "owner") == [(deck_id, "OWNER")]
        assert listing(santiago, "before-grant") == []

        require_status(sofia.call(f"{run_id}:grant", "grant_access", {
            "deck_id": deck_id, "target_user_id": santiago_id, "access_level": "EDIT",
            "expected_access_version": 0,
        }), "ACCESS_GRANTED")
        assert listing(santiago, "after-grant") == [(deck_id, "EDIT")]
        append_evidence(probes, "listing_after_grant", leader=leader, deck_id=deck_id)

        # The grant is committed state, so a new leader's ReadIndex must still list it.
        chaos.main(["kill", leader])
        new_leader = wait_for_leader(config, exclude={leader})
        assert listing(santiago, "after-failover") == [(deck_id, "EDIT")]
        append_evidence(probes, "listing_after_failover", killed=leader, new_leader=new_leader)

        require_status(sofia.call(f"{run_id}:revoke", "revoke_access", {
            "deck_id": deck_id, "target_user_id": santiago_id, "expected_access_version": 1,
        }), "ACCESS_REVOKED")
        assert listing(santiago, "after-revoke") == []
        assert listing(sofia, "owner-after-revoke") == [(deck_id, "OWNER")]
        append_evidence(probes, "listing_after_revoke", leader=new_leader)

        chaos.main(["start", leader])
        wait_for_leader(config)
        leaks = assert_no_leaks(run, tokens)
        write_manifest(manifest, scenario=scenario, run_id=run_id, deck_id=deck_id,
                       killed_leader=leader, new_leader=new_leader, leaks=leaks)
    print(f"[{scenario}] PASSED", flush=True)


if __name__ == "__main__":
    main()
