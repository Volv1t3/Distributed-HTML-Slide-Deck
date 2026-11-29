<script lang="ts">
  import { reviewApi } from "../lib/api";
  import { describeStatus } from "../lib/messages";
  import { heldLockIntentions, RECEIPT_LABEL, reviewItems } from "../lib/review";
  import type { SeatSession } from "../lib/session.svelte";

  let { session, deckId }: { session: SeatSession; deckId: string } = $props();

  const journal = $derived(session.state.journal);
  const items = $derived(reviewItems(journal));
  const lockOnly = $derived(heldLockIntentions(journal));
  const api = $derived(reviewApi(session.id, deckId));
  let details = $state<Record<string, { proposed: unknown; current: unknown }>>({});
  let receipts = $state<Record<string, string>>({});
  let message = $state<{ text: string; ok: boolean } | null>(null);
  let busy = $state(false);

  const OPERATION: Record<string, string> = {
    create_element: "Add element", update_element: "Edit element", delete_element: "Delete element",
    create_slide: "Add slide", delete_slide: "Delete slide", reorder_slides: "Reorder slides",
    update_deck_settings: "Deck settings", update_slide_settings: "Slide background",
  };
  const WHY = { held: "Held when access changed", denied: "Denied after access was removed", conflict: "Someone saved first" };

  async function act(action: Promise<{ status: string; receipt?: unknown }>, ok: string[], text: string): Promise<{ status: string; receipt?: unknown }> {
    busy = true;
    const result = await action;
    busy = false;
    message = { text: ok.includes(result.status) ? text : describeStatus(result.status), ok: ok.includes(result.status) };
    return result;
  }

  async function review(requestId: string): Promise<void> {
    const result = await api.review(requestId);
    if (result.status === "OK") details = { ...details, [requestId]: { proposed: result.proposed, current: result.current } };
    else message = { text: describeStatus(result.status), ok: false };
  }

  async function receipt(requestId: string): Promise<void> {
    const result = await act(api.receipt(requestId), ["OK"], "Checked the operation's receipt.");
    if (result.status === "OK") receipts = { ...receipts, [requestId]: result.receipt as string };
  }

  async function resume(): Promise<void> {
    for (const intention of lockOnly) await api.discard(intention.request_id);
    await act(api.resume(), ["RESUMED"], "Editing resumed. Reviewed edits were sent with fresh locks and new request IDs.");
  }

  const show = (value: unknown) => JSON.stringify(value, null, 1)?.slice(0, 400) ?? "—";
</script>

<section class="review" aria-label="Review held edits">
  <header>
    <span class="eyebrow">Review held edits</span>
    {#if journal?.gate.requires_explicit_reconciliation}
      <span class="note">Sending is paused for this deck until you review. Nothing is resent automatically.</span>
    {/if}
  </header>
  {#if !session.online}
    <p class="note">Go online to review: each decision is checked against the deck's current state.</p>
  {/if}
  {#each items as item (item.intention.request_id)}
    {@const id = item.intention.request_id}
    <article class="item">
      <div class="line">
        <strong>{OPERATION[item.intention.operation] ?? item.intention.operation}</strong>
        <span class="why">{WHY[item.reason]}</span>
        <span class="mono id">{id.slice(0, 8)}</span>
      </div>
      {#if details[id]}
        <div class="diff">
          <div><span class="eyebrow">Your change</span><pre>{show(details[id].proposed)}</pre></div>
          <div><span class="eyebrow">Now in the deck</span><pre>{show(details[id].current)}</pre></div>
        </div>
      {/if}
      {#if receipts[id]}<p class="note">{RECEIPT_LABEL[receipts[id]]}</p>{/if}
      <div class="actions">
        <button class="button quiet" type="button" disabled={busy || !session.online} onclick={() => review(id)}>Review</button>
        {#if item.needsReceipt}
          <button class="button quiet" type="button" disabled={busy || !session.online} onclick={() => receipt(id)}>Check outcome</button>
        {/if}
        <button class="button" type="button" disabled={busy || !session.online}
          onclick={() => act(api.resubmit(id), ["RESUBMITTED"], "Resubmitted with a fresh lock, current version and new request ID.")}>Resubmit</button>
        <button class="button quiet danger-text" type="button" disabled={busy || !session.online}
          onclick={() => act(api.discard(id), ["DISCARDED"], "Discarded. It stays in the journal as history.")}>Discard</button>
      </div>
    </article>
  {/each}
  {#if journal?.gate.requires_explicit_reconciliation}
    <button class="button" type="button" disabled={busy || !session.online || items.some((i) => i.reason === "held")} onclick={resume}>
      Resume editing
    </button>
  {/if}
  {#if message}<p class="message" class:failed={!message.ok} role="status">{message.text}</p>{/if}
</section>

<style>
  .review { display: grid; gap: 0.6rem; padding: 0.8rem 0.9rem; border: 1.5px solid var(--danger); border-radius: var(--radius); background: var(--surface); }
  header { display: grid; gap: 0.2rem; }
  .note { margin: 0; font-size: 0.85rem; color: var(--graphite); }
  .item { border-top: 1px solid var(--rule); padding-top: 0.5rem; display: grid; gap: 0.4rem; }
  .line { display: flex; flex-wrap: wrap; gap: 0.6rem; align-items: baseline; }
  .why { font-size: 0.82rem; color: var(--danger-ink); }
  .id { font-size: 0.72rem; color: var(--graphite); margin-left: auto; }
  .diff { display: grid; grid-template-columns: 1fr 1fr; gap: 0.5rem; }
  pre { margin: 0.2rem 0 0; font-family: var(--mono); font-size: 0.72rem; white-space: pre-wrap; background: var(--paper); padding: 0.4rem; border-radius: 4px; max-height: 9rem; overflow: auto; }
  .actions { display: flex; flex-wrap: wrap; gap: 0.4rem; }
  .message { margin: 0; font-size: 0.88rem; }
  .message.failed { color: var(--danger-ink); }
  .danger-text { color: var(--danger-ink); border-color: var(--danger); }
</style>
