<script lang="ts">
  import { api } from "../lib/api";
  import { accountTone } from "../lib/accounts";
  import { describeStatus } from "../lib/messages";
  import { openDeck, ownerName } from "../lib/seatState";
  import type { SeatSession } from "../lib/session.svelte";
  import type { SeatView } from "../lib/types";
  import DeckList from "./DeckList.svelte";
  import LoginPicker from "./LoginPicker.svelte";
  import RoleBadge from "./RoleBadge.svelte";

  let { session, standalone = false }: { session: SeatSession; standalone?: boolean } = $props();

  const seat = $derived(session.state.seat);
  const tone = $derived(accountTone(seat.user?.email));
  const deck = $derived(openDeck(session.state));
  let signingOut = $state(false);
  let error = $state<string | null>(null);

  async function signOut(): Promise<void> {
    signingOut = true;
    error = null;
    const result = await api.logout(session.id);
    signingOut = false;
    if (result.status === "SIGNED_OUT" || result.status === "NOT_SIGNED_IN") {
      session.applySeat(result.seat as SeatView);
    } else {
      error = describeStatus(result.status);
    }
  }
</script>

<article class={`pane tone-${tone}`} aria-label={`Seat ${session.id.toUpperCase()}`}>
  <header class="pane-head">
    <div class="who">
      <span class="eyebrow">
        Seat {session.id.toUpperCase()}
        {#if !session.connected}<span class="offline">· reconnecting</span>{/if}
      </span>
      {#if seat.user}
        <h2 class="display name">{seat.user.first_name}</h2>
        <span class="mono email">{seat.user.email}</span>
      {:else}
        <h2 class="display name">Signed out</h2>
      {/if}
    </div>
    <div class="actions">
      {#if !standalone}
        <a class="popout" href={`#/seat/${session.id}`} target="_blank" rel="noopener">Open in its own window</a>
      {/if}
      {#if seat.user}
        <button class="button quiet" type="button" onclick={signOut} disabled={signingOut}>
          {signingOut ? "Signing out…" : "Sign out"}
        </button>
      {/if}
    </div>
  </header>
  {#if error}<p class="error pad" role="alert">{error}</p>{/if}

  <div class="pane-body">
    {#if !seat.signed_in}
      <LoginPicker {session} notice={session.state.notice} />
    {:else}
      <DeckList {session} />
      <section class="open-deck" aria-label="Open deck">
        {#if deck}
          <span class="eyebrow">Open deck</span>
          <h3 class="deck-title">{deck.name}</h3>
          <p class="deck-meta">
            <RoleBadge role={deck.effective_access} />
            <span>Owned by {deck.effective_access === "OWNER" ? "you" : ownerName(deck)}</span>
            <span class="mono">deck v{deck.deck_version} · access v{deck.access_version}</span>
          </p>
          <p class="placeholder">The slide canvas is not built yet. This deck's role and versions update live.</p>
        {:else}
          <p class="placeholder">Choose a deck to open it.</p>
        {/if}
      </section>
    {/if}
  </div>
</article>

<style>
  .pane {
    background: var(--paper);
    border: 1.5px solid var(--rule);
    border-top: 8px solid var(--tone);
    border-radius: var(--radius);
    min-width: 0;
    display: flex;
    flex-direction: column;
  }
  .pane-head {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 1rem;
    padding: 1rem 1.25rem 0.9rem;
    background: var(--surface);
    border-bottom: 1.5px solid var(--rule);
  }
  .who { display: grid; gap: 0.1rem; min-width: 0; }
  .offline { color: var(--danger); }
  .name { margin: 0; font-size: clamp(2rem, 4.2vw, 3.1rem); line-height: 1; color: var(--tone); }
  .email { font-size: 0.8rem; color: var(--graphite); }
  .actions { display: flex; flex-wrap: wrap; justify-content: flex-end; align-items: center; gap: 0.75rem; }
  .popout { font-size: 0.85rem; color: var(--graphite); }
  .pad { padding: 0.75rem 1.25rem 0; }
  .pane-body {
    display: grid;
    grid-template-columns: minmax(15rem, 1fr) minmax(0, 1.2fr);
    gap: 1.25rem;
    padding: 1.1rem 1.25rem 1.4rem;
    flex: 1;
  }
  .pane-body:has(> :global(form.login)) { grid-template-columns: 1fr; }
  .open-deck {
    border: 1.5px dashed var(--rule);
    border-radius: var(--radius);
    padding: 0.9rem 1rem;
    align-self: start;
    min-height: 10rem;
  }
  .deck-title { margin: 0.15rem 0 0.4rem; font-size: 1.4rem; overflow-wrap: anywhere; }
  .deck-meta { display: flex; flex-wrap: wrap; gap: 0.6rem; align-items: center; margin: 0; font-size: 0.85rem; color: var(--graphite); }
  .placeholder { color: var(--graphite); font-size: 0.9rem; margin: 0.8rem 0 0; }
  @media (max-width: 70rem) {
    .pane-body { grid-template-columns: 1fr; }
  }
</style>
