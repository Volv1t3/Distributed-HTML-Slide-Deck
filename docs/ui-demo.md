# Stage G web UI demonstration

A scripted presentation of the replicated slide editor through its web UI:
two people, Santiago and Sofia, work on one deck while the cluster elects
leaders, loses replicas and heals. Each step says what to do and what the
screen should show. The same flow runs unattended as the
`stage_g_ui_gateway` live scenario
(`python3 scenarios/run_stage_f.py --scenario stage_g_ui_gateway`).

## Running the UI

```sh
python3 cluster.py up --local            # three replicas
(cd ui && npm install && npm run build)  # once, and after UI changes
python3 ui_gateway.py --chaos            # http://127.0.0.1:8080
```

The cluster page always displays the controlled testing panel. When the gateway
runs without `--chaos`, the buttons are disabled and the panel shows the enabling
command. With `--chaos`, every replica offers kill, pause, and restart; the scenario
panel offers leader failure, one-replica partition, and healing. Healing restores
links and resumes paused replicas. Restart killed replicas separately.

For UI development, run `npm run dev` in `ui/` while the gateway runs; Vite
proxies `/api` to it.

## Demo accounts

The web UI offers exactly two preprovisioned accounts from
`fixtures/auth/catalog-v1.json`:

| Account | Email | Demo password |
| --- | --- | --- |
| Santiago | `santiago@example.test` | `Santiago-Classroom-4` |
| Sofia | `sofia@example.test` | `Sofia-Classroom-1` |

These are test-only classroom credentials; the Stage E/F scenarios scan every
artifact for them. Mateo and Elena remain in the catalog for the existing
scenarios and tests but are not offered by the UI.

### Catalog fingerprint change

Stage G appended Santiago to the frozen catalog, which changes its
fingerprint. Replicas activate the catalog through a replicated command, so a
replica whose disk still holds the earlier activation reports
`AUTH_CATALOG_MISMATCH` and never becomes auth-ready. Start the demo from a
clean cluster:

```sh
python3 cluster.py down
python3 cluster.py up --local
```

To upgrade an existing cluster in place instead (as the Stage F legacy
upgrade scenario does), start the upgraded replicas with
`AUTH_CATALOG_PATH` pointing at the catalog that cluster originally
activated. That cluster then keeps its earlier accounts and has no Santiago.

## Walkthrough

Start from a clean cluster and the gateway with fault controls
(`python3 ui_gateway.py --chaos`), then open http://127.0.0.1:8080. The top
menu opens **view cluster status** on a separate page: one panel per replica
with its role, term, commit and applied index; the amber diamond marks the leader. The commit index lights up
whenever an entry commits.

### 1. Two people sign in

Seat A: pick **Santiago**, **Sign in**. Seat B: pick **Sofia**, **Sign in**.

*Expect:* each pane takes its person's colour (cobalt, magenta). The commit
index rises by one per sign-in: logins are Raft commands. Trying Sofia on
seat A while she is on seat B says the account is already signed in there.

### 2. Draft privately, then publish

Sofia: **edit your presentations**, **create new deck**, type a name, **create draft**.
The library shows first-slide previews. Opening a presentation enters the editor. Editing, properties, settings, sharing, and
journal controls are above the canvas.

*Expect:* the deck appears under **Drafts on this seat** with a Draft chip.
Nothing commits; the commit index does not move. Add a rectangle and a text
box: no locks, because a draft has one writer.

Sofia: **Publish deck**.

*Expect:* the draft moves to **Your decks** as Owner; the commit index moves.
Santiago's lists stay empty: publication does not share.

### 3. Share

Sofia: in **Sharing**, enter `santiago@example.test`, **Find**, **Give edit
access**.

*Expect:* within two seconds the deck appears under Santiago's **Shared with
you** with *Can edit* and *from Sofia Vega*. The roster shows Santiago.

### 4. Locks and live edits

Both open the deck. Sofia clicks the rectangle.

*Expect:* a solid magenta **You** outline on Sofia's slide; a dashed magenta
**Sofia** outline on Santiago's. Santiago clicks the same rectangle and is
told *Sofia is editing this element.*

Sofia changes the fill and **Save changes**, then drags it.

*Expect:* Santiago's slide updates within about half a second per change; each
change is one line in Sofia's **Activity** feed (`update_element · SAVED`).
**Done** releases the lock; Santiago can now take it.

### 5. Work offline

Santiago chooses **go offline**, then selects an element and edits it (or adds
a shape). Selection and deselection are local while offline and make no lock RPC.
Edits are durably queued in the gateway journal. For an element without a held
token, the journal records a pending lock acquisition prerequisite; reconnecting
must obtain a real fencing token before sending the dependent edits. A busy lock
keeps the edits pending. Existing captured tokens retain their stale-token checks;
version conflicts still require review. Multiple edits to a newly created offline
element wait for its creation result and then use successive versions.

*Expect:* a hatched offline banner; his edits show a dashed **Not sent**
outline; the **Journal** lists them as *Waiting*. Sofia sees nothing. Back
**Online**, they are sent in order under their original request IDs. An edit
whose lock expired while offline (after 10 s) comes back `STALE_TOKEN`:
fencing refuses the old token.

Offline, **Create draft** still works, and any deck the seat could see opens
from its local copy.

### 6. Revoke while edits are held

Santiago goes **Offline** and edits the element he holds. Sofia **Remove**s
Santiago in **Sharing**. Santiago goes **Online**.

*Expect:* Santiago's pane shows **Access removed** with *1 edit preserved*.
Nothing of the deck's content is shown. The edit is kept in his journal.

### 7. Regrant and review

Sofia gives Santiago edit access again. Santiago opens the deck.

*Expect:* **Review held edits** lists the denied edit; sending stays paused.
**Review** shows the change next to the deck's current value. **Resubmit**
takes a fresh lock, reads the current version and sends it under a new
request ID; **Discard** keeps it only as history. **Resume editing** reopens
the journal once nothing is held.

### 8. Lose the leader

Click **Kill the leader** in the fault controls.

*Expect:* that lane turns hatched (*No answer*); within a second or two
another replica becomes leader in a higher term. Editing continues; requests
in flight retry under the same request ID. **Restart** brings the replica
back and its commit index catches up.

### 9. Partition and heal

Choose **n1 alone**, **Apply partition**.

*Expect:* if n1 was leader, a new leader is elected among n2 and n3, and the
old one cannot commit. **Heal everything** reconnects n1; it rejoins as a
follower and catches up.

### What to point at

- The cluster is the only authority: every change goes write → Raft commit →
  leader ReadIndex read → gateway → the other seat. Seats never talk directly.
- Bearer tokens never reach the browser; the gateway holds them (ADR-020).
- Each seat's **Activity** feed shows the operation, short request ID, result,
  leader and latency of every call; polling folds into one *sync* line.
