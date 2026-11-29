<script lang="ts">
  import type { SeatSession } from "../lib/session.svelte";
  import type { IntentionSummary, Lifecycle } from "../lib/types";

  let { session, embedded = false }: { session: SeatSession; embedded?: boolean } = $props();

  const journal = $derived(session.state.journal);
  const intentions = $derived([...(journal?.intentions ?? [])].reverse());
  const waiting = $derived(intentions.filter((i) => i.lifecycle === "PENDING_SYNC" || i.lifecycle === "IN_FLIGHT").length);

  const OPERATION: Record<string, string> = {
    create_element: "Add element", update_element: "Edit element", delete_element: "Delete element",
    acquire_lock: "Take lock", release_lock: "Release lock", renew_lock: "Renew lock",
    create_slide: "Add slide", delete_slide: "Delete slide", reorder_slides: "Reorder slides",
    update_deck_settings: "Deck settings", update_slide_settings: "Slide background", publish_deck: "Publish deck",
  };
  const LIFECYCLE: Record<Lifecycle, string> = {
    PENDING_SYNC: "Waiting", IN_FLIGHT: "Sending", COMMITTED: "Committed", REJECTED_FINAL: "Rejected",
    SUPERSEDED: "Superseded", NEEDS_MANUAL_RECONCILIATION: "Needs review",
  };

  function gateText(): string {
    if (!session.online) return "offline · intentions stay on this seat until you go online";
    if (!journal) return "";
    const { suspended, requires_explicit_reconciliation, last_observed_access } = journal.gate;
    if (requires_explicit_reconciliation) return "Paused: access changed, so queued edits need review before sending.";
    if (suspended) return last_observed_access === "UNKNOWN"
      ? "Paused until this seat's access is confirmed."
      : `Paused: access is ${last_observed_access.toLowerCase()}.`;
    return `Open: sending as ${last_observed_access.toLowerCase()}.`;
  }

  function why(intention: IntentionSummary): string | null {
    if (intention.lifecycle === "PENDING_SYNC" && intention.reason) return intention.reason.replaceAll("_", " ");
    return null;
  }
</script>

<details class="journal" class:embedded open={embedded || waiting > 0}>
  <summary>
    <span class="eyebrow">Journal</span>
    <span class="mono count">{intentions.length} intention{intentions.length === 1 ? "" : "s"}{#if waiting} · {waiting} waiting{/if}</span>
  </summary>
  {#if !journal}
    <p class="empty">No edits from this seat on this deck yet.</p>
  {:else}
    <p class="gate" class:paused={journal.gate.suspended}>{gateText()}</p>
    {#if intentions.length === 0}
      <p class="empty">No edits from this seat on this deck yet.</p>
    {:else}
      <ol>
        {#each intentions as intention (intention.request_id)}
          <li>
            <span class={`chip ${intention.lifecycle.toLowerCase()}`}>{LIFECYCLE[intention.lifecycle]}</span>
            <span class="what">{OPERATION[intention.operation] ?? intention.operation}</span>
            <span class="mono status">{intention.status ?? ""}</span>
            <span class="mono id" title={intention.request_id}>{intention.request_id.slice(0, 8)}</span>
            {#if why(intention)}<span class="why">{why(intention)}</span>{/if}
          </li>
        {/each}
      </ol>
    {/if}
  {/if}
</details>

<style>
  .journal { border: 1.5px solid var(--rule); border-radius: var(--radius); background: var(--surface); padding: 0.5rem 0.8rem; }
  summary { cursor: pointer; display: flex; gap: 0.6rem; align-items: baseline; }
  .count { font-size: 0.75rem; color: var(--graphite); }
  .gate { margin: 0.5rem 0; font-size: 0.85rem; }
  .gate.paused { color: var(--danger-ink); }
  .empty { margin: 0.5rem 0 0.2rem; font-size: 0.85rem; color: var(--graphite); }
  ol { list-style: none; margin: 0; padding: 0; display: grid; gap: 0.25rem; max-height: 14rem; overflow: auto; }
  li {
    display: grid;
    grid-template-columns: 6.5rem 1fr auto auto;
    gap: 0.5rem;
    align-items: baseline;
    font-size: 0.85rem;
    padding: 0.2rem 0;
    border-bottom: 1px solid var(--paper);
  }
  .status, .id { font-size: 0.72rem; color: var(--graphite); }
  .why { grid-column: 2 / -1; font-size: 0.75rem; color: var(--graphite); }
  .chip {
    font-family: var(--display);
    font-stretch: 112%;
    font-size: 0.66rem;
    font-weight: 700;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    text-align: center;
    padding: 0.08rem 0.3rem;
    border-radius: 3px;
    border: 1.5px solid currentColor;
  }
  .pending_sync, .in_flight { color: var(--signal-ink); }
  .committed { color: var(--ink); }
  .rejected_final, .needs_manual_reconciliation { color: var(--danger-ink); }
  .superseded { color: var(--graphite); }
  .embedded { border: 0; padding: 0; background: none; }
  .embedded > summary { display: none; }
</style>
