"""Stage G live acceptance (#73, testing decision 4): the UI gateway on three replicas.

Runs the gateway in-process with the real AuthenticatedClient and JournaledClient
(seats signed in as Sofia and Santiago) against a clean cluster:

1. Sofia drafts and publishes a deck; it is private until she shares it as EDIT.
2. A lock conflict between the two seats, named by holder.
3. Santiago edits offline; going online sends it under its original request ID.
4. Santiago queues an edit offline, Sofia revokes, and the edit is preserved.
5. Sofia regrants; Santiago reviews and resubmits with a fresh lock and new ID.
6. The leader is killed; the next edit commits after failover.
7. No request ID is committed twice; no password or bearer leaks.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scenarios") not in sys.path:
    sys.path.insert(0, str(ROOT / "scenarios"))

import chaos
import cluster
from secret_scanner import scan_artifacts
from stage_a_support import wait_for_leader
from stage_d_support import append_evidence, write_manifest
from stage_f_support import ACCOUNTS, PASSWORDS, committed_entries, wait_for_activation
from ui_gateway import Gateway

RECT = {"x": 2000, "y": 2000, "width": 20000, "height": 10000, "scale_basis_points": 10000,
        "rotation_centidegrees": 0, "fill": "#1F5BD6FF", "border_color": "#14202BFF",
        "border_style": "solid", "border_thickness": 200}


def expect(condition: bool, message: str, detail: object = None) -> None:
    if not condition:
        raise AssertionError(f"{message}: {detail!r}")


def main() -> None:
    scenario = "stage_g_ui_gateway"
    run = ROOT / "run"
    probes = run / f"{scenario}_probes.jsonl"
    config = cluster.load()
    leader = wait_for_leader(config)
    wait_for_activation(run)

    with TemporaryDirectory(prefix="stage-g-ui-state-") as state_dir:
        gateway = Gateway(run, Path(state_dir))
        gateway.refresh_cluster()
        sofia, santiago = "a", "b"
        for seat, name in ((sofia, "sofia"), (santiago, "santiago")):
            email, password, _ = ACCOUNTS[name]
            status = gateway.login(seat, email, password)[1]["status"]
            expect(status == "AUTHENTICATED", f"{name} signs in", status)
        santiago_id = ACCOUNTS["santiago"][2]

        # 1. Draft, publish, share.
        _, draft = gateway.create_deck(sofia, "Stage G live")
        deck_id = draft["deck"]["deck_id"]
        expect(gateway.publish_draft(sofia, deck_id)[1]["status"] == "PUBLISHED", "draft publishes")
        expect(not gateway.list_decks(santiago)[1]["shared"], "a new deck is private")
        roster = gateway.access_state(sofia, deck_id)[1]
        granted = gateway.change_access(sofia, deck_id, santiago_id, {
            "access_level": "EDIT", "expected_access_version": roster["access_version"]}, revoke=False)[1]
        expect(granted["status"] == "ACCESS_GRANTED", "Sofia shares as EDIT", granted)
        shared = gateway.list_decks(santiago)[1]["shared"]
        expect([d["deck_id"] for d in shared] == [deck_id], "Santiago sees the shared deck", shared)
        append_evidence(probes, "published_and_shared", deck_id=deck_id)

        def open_deck(seat: str) -> str:
            gateway.set_watch(seat, deck_id)
            time.sleep(0.3)
            gateway.refresh_watch(seat)
            return gateway.seat(seat).snapshots["slide"]["slide_id"]

        slide_id = open_deck(sofia)
        open_deck(santiago)

        # 2. Lock conflict, reported by holder name.
        created = gateway.create_element(sofia, deck_id, slide_id, {"kind": "rectangle", "configuration": RECT})[1]
        expect(created["status"] == "CREATED_AND_LOCKED", "Sofia creates a locked element", created)
        element_id = created["intention"]["element_id"]
        gateway.refresh_watch(santiago)
        conflict = gateway.element_action(santiago, deck_id, element_id, "acquire_lock", {})[1]
        expect(conflict["status"] == "LOCKED" and conflict["result"]["value"]["holder"]["first_name"] == "Sofia",
               "Santiago is told Sofia holds the lock", conflict)
        token = created["result"]["value"]["fencing_token"]
        released = gateway.element_action(sofia, deck_id, element_id, "release_lock", {"fencing_token": token})[1]
        expect(released["status"] == "RELEASED", "Sofia releases", released)

        # 3. Offline edit, sent under its original request ID.
        lock = gateway.element_action(santiago, deck_id, element_id, "acquire_lock", {})[1]
        expect(lock["status"] == "LOCK_ACQUIRED", "Santiago takes the lock", lock)
        fencing = lock["result"]["value"]["fencing_token"]
        gateway.refresh_watch(santiago)
        gateway.set_online(santiago, False)
        queued = gateway.update_element(santiago, deck_id, element_id, {
            "patch": {"x": 9000}, "fencing_token": fencing, "expected_version": 1})[1]
        expect(queued["status"] == "PENDING_SYNC", "an offline edit is journaled", queued)
        gateway.set_online(santiago, True)
        gateway.synchronize_journals(santiago)
        journal = gateway.journal_state(santiago, deck_id)[1]
        sent = next(i for i in journal["intentions"] if i["request_id"] == queued["intention"]["request_id"])
        expect(sent["status"] == "SAVED", "the offline edit commits under its original ID", sent)
        append_evidence(probes, "offline_edit_committed", request_id=sent["request_id"])

        # 4. Offline edit while Sofia revokes: preserved, not lost.
        gateway.refresh_watch(santiago)
        gateway.set_online(santiago, False)
        held = gateway.update_element(santiago, deck_id, element_id, {
            "patch": {"y": 4000}, "fencing_token": fencing, "expected_version": 2})[1]
        version = gateway.access_state(sofia, deck_id)[1]["access_version"]
        revoked = gateway.change_access(sofia, deck_id, santiago_id, {"expected_access_version": version},
                                        revoke=True)[1]
        expect(revoked["status"] == "ACCESS_REVOKED", "Sofia revokes", revoked)
        gateway.set_online(santiago, True)
        gateway.synchronize_journals(santiago)
        journal = gateway.journal_state(santiago, deck_id)[1]
        expect(held["intention"]["request_id"] in journal["denied"], "the denied edit is preserved", journal)
        expect(journal["gate"]["requires_explicit_reconciliation"], "sending pauses for review", journal["gate"])
        expect(not gateway.list_decks(santiago)[1]["shared"], "the deck leaves Santiago's list")
        append_evidence(probes, "revoked_edit_preserved", request_id=held["intention"]["request_id"])

        # 5. Regrant, review, resubmit with fresh preconditions and a new ID.
        version = gateway.access_state(sofia, deck_id)[1]["access_version"]
        gateway.change_access(sofia, deck_id, santiago_id, {"access_level": "EDIT",
                                                            "expected_access_version": version}, revoke=False)
        open_deck(santiago)
        review = gateway.review_intention(santiago, deck_id, held["intention"]["request_id"])[1]
        expect(review["proposed"] == {"y": 4000}, "review shows the held change", review)
        resubmitted = gateway.resubmit_intention(santiago, deck_id, held["intention"]["request_id"], {})[1]
        expect(resubmitted["status"] == "RESUBMITTED", "Santiago resubmits", resubmitted)
        replacement = resubmitted["intentions"][-1]
        expect(replacement["request_id"] != held["intention"]["request_id"] and replacement["status"] == "SAVED",
               "the reviewed edit commits under a new ID", replacement)
        expect(gateway.resume_journal(santiago, deck_id)[1]["status"] == "RESUMED", "editing resumes")
        append_evidence(probes, "regrant_resubmitted", replacement=replacement["request_id"])

        # 6. Leader failover; the next edit still commits.
        chaos.main(["kill", leader])
        new_leader = wait_for_leader(config, exclude={leader})
        gateway.refresh_cluster()
        gateway.refresh_watch(santiago)
        snapshots = gateway.seat(santiago).snapshots
        current = snapshots["locks"]["locks"][element_id]
        version = next(e["version"] for e in snapshots["slide"]["slide"]["elements"] if e["element_id"] == element_id)
        after = gateway.update_element(santiago, deck_id, element_id, {
            "patch": {"width": 24000}, "fencing_token": current["fencing_token"], "expected_version": version})[1]
        expect(after["status"] == "SAVED", "an edit commits after leader failover", after)
        append_evidence(probes, "failover_edit", killed=leader, new_leader=new_leader)
        chaos.main(["start", leader])
        wait_for_leader(config)

        # 7. No duplicates; no secrets in public artifacts or journals.
        entries, _ = committed_entries(run, new_leader)
        keys = [(e["command"]["client_id"], e["command"]["request_id"]) for e in entries
                if not e["command"]["client_id"].startswith("_")]
        expect(len(keys) == len(set(keys)), "no request ID is committed twice")
        tokens = [json.loads(path.read_text())["access_token"]
                  for path in Path(state_dir).glob("*/credential.json")]
        leaks = scan_artifacts(run, PASSWORDS + tokens)
        leaks += scan_artifacts(Path(state_dir), PASSWORDS) + [
            path for path in scan_artifacts(Path(state_dir), tokens) if path.name != "credential.json"]
        expect(not leaks, "no password or bearer leaks", leaks)
        write_manifest(run / f"{scenario}_manifest.jsonl", scenario=scenario, deck_id=deck_id,
                       committed_entries=len(entries), killed_leader=leader, new_leader=new_leader)
        gateway.close()
    print(f"[{scenario}] PASSED", flush=True)


if __name__ == "__main__":
    main()
