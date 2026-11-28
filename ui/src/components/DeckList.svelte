<script lang="ts">
  import { api } from "../lib/api";
  import { describeStatus } from "../lib/messages";
  import { ownerName } from "../lib/seatState";
  import type { SeatSession } from "../lib/session.svelte";
  import type { DeckSummary } from "../lib/types";
  import RoleBadge from "./RoleBadge.svelte";

  let { session }: { session: SeatSession } = $props();

  let name = $state("");
  let busy = $state(false);
  let message = $state<{ text: string; error: boolean } | null>(null);

  const decks = $derived(session.state.decks);

  async function create(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    busy = true;
    message = null;
    const result = await api.createDeck(session.id, name);
    busy = false;
    if (result.status === "DRAFT_CREATED") {
      const deck = result.deck as { deck_id: string; name: string };
      message = { text: `Created the draft “${deck.name}”. It stays on this seat until you publish it.`, error: false };
      name = "";
      session.open(deck.deck_id);
    } else {
      message = { text: describeStatus(result.status), error: true };
    }
  }
</script>

{#snippet group(title: string, items: DeckSummary[], empty: string, shared: boolean)}
  <section class="group" aria-label={title}>
    <h3 class="eyebrow">{title} <span class="mono count">{items.length}</span></h3>
    {#if items.length === 0}
      <p class="empty">{empty}</p>
    {:else}
      <ul>
        {#each items as deck (deck.deck_id)}
          <li>
            <button
              type="button"
              class="deck"
              aria-current={deck.deck_id === session.state.openDeckId}
              onclick={() => session.open(deck.deck_id)}
            >
              <span class="deck-name">{deck.name}</span>
              <span class="meta">
                {#if shared}<span>from {ownerName(deck)}</span>{/if}
                <RoleBadge role={deck.effective_access} />
              </span>
            </button>
          </li>
        {/each}
      </ul>
    {/if}
  </section>
{/snippet}

<div class="decks">
  <form class="create" onsubmit={create}>
    <label class="field">New deck<input bind:value={name} maxlength="120" placeholder="Deck name" required /></label>
    <button class="button" type="submit" disabled={busy}>{busy ? "Creating…" : "Create draft"}</button>
  </form>
  {#if message}<p class:error={message.error} class="message" role="status">{message.text}</p>{/if}

  {#if session.state.drafts?.length}
    <section class="group" aria-label="Drafts">
      <h3 class="eyebrow">Drafts on this seat <span class="mono count">{session.state.drafts.length}</span></h3>
      <ul>
        {#each session.state.drafts as draft (draft.deck_id)}
          <li>
            <button type="button" class="deck draft" aria-current={draft.deck_id === session.state.openDeckId}
              onclick={() => session.open(draft.deck_id)}>
              <span class="deck-name">{draft.name}</span>
              <span class="meta"><span>{draft.slide_count} slide{draft.slide_count === 1 ? "" : "s"}</span><span class="chip">Draft</span></span>
            </button>
          </li>
        {/each}
      </ul>
    </section>
  {/if}

  {#if decks === null}
    <p class="empty">{session.online ? "Loading decks from the leader…" : "Published decks load when this seat is online."}</p>
  {:else}
    {@render group("Your decks", decks.owned, "No decks yet. Create one above.", false)}
    {@render group("Shared with you", decks.shared, "Nothing shared with you yet. An owner can share a deck with you.", true)}
    {#if decks.truncated}<p class="empty">Showing the first 256 decks.</p>{/if}
  {/if}
</div>

<style>
  .decks { display: grid; gap: 1.1rem; align-content: start; }
  .create { display: flex; flex-wrap: wrap; gap: 0.5rem; align-items: end; }
  .create .field { flex: 1 1 12rem; }
  .message { margin: -0.5rem 0 0; font-size: 0.9rem; }
  .group h3 { margin: 0 0 0.45rem; display: flex; gap: 0.45rem; align-items: baseline; }
  .count { color: var(--ink); font-size: 0.75rem; }
  ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 0.35rem; }
  .deck {
    width: 100%;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 0.75rem;
    padding: 0.55rem 0.7rem;
    background: var(--surface);
    border: 1.5px solid var(--rule);
    border-radius: var(--radius);
    text-align: left;
    cursor: pointer;
  }
  .deck[aria-current="true"] { border-color: var(--tone); box-shadow: inset 4px 0 0 var(--tone); }
  .deck-name { font-weight: 600; overflow-wrap: anywhere; }
  .meta { display: flex; gap: 0.5rem; align-items: center; font-size: 0.82rem; color: var(--graphite); white-space: nowrap; }
  .empty { margin: 0; color: var(--graphite); font-size: 0.9rem; }
  .deck.draft { border-style: dashed; }
  .chip {
    font-family: var(--display); font-stretch: 112%; font-size: 0.7rem; font-weight: 700;
    letter-spacing: 0.06em; text-transform: uppercase; padding: 0.12rem 0.45rem; border-radius: 3px;
    border: 1.5px dashed var(--graphite); color: var(--graphite);
  }
</style>
