<script lang="ts">
  import { api } from "../lib/api";
  import { accountTone } from "../lib/accounts";
  import { describeStatus } from "../lib/messages";
  import type { SeatSession } from "../lib/session.svelte";
  import type { SeatView } from "../lib/types";
  import DeckList from "./DeckList.svelte";
  import ActivityFeed from "./ActivityFeed.svelte";
  import DeckView from "./DeckView.svelte";
  import LoginPicker from "./LoginPicker.svelte";

  let { session, standalone = false }: { session: SeatSession; standalone?: boolean } = $props();

  const seat = $derived(session.state.seat);
  const tone = $derived(accountTone(seat.user?.email));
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
        <button
          class="switch"
          class:offline={!session.online}
          type="button"
          aria-pressed={!session.online}
          onclick={() => session.setOnline(!session.online)}
        >
          <span class="dot" aria-hidden="true"></span>{session.online ? "Online" : "Offline"}
        </button>
        <button class="button quiet" type="button" onclick={signOut} disabled={signingOut}>
          {signingOut ? "Signing out…" : "Sign out"}
        </button>
      {/if}
    </div>
  </header>
  {#if error}<p class="error pad" role="alert">{error}</p>{/if}
  {#if seat.user && !session.online}
    <p class="offline-banner" role="status">
      Offline. Decks open from this seat's local copy, saved when it went offline. Edits are kept in this
      seat's journal and sent, in order, when you go online. Elements you were already editing stay editable;
      new selections wait for the cluster.
    </p>
  {/if}

  <div class="pane-body">
    {#if !seat.signed_in}
      <LoginPicker {session} notice={session.state.notice} />
    {:else}
      <DeckList {session} />
      <DeckView {session} />
      <div class="feed-row"><ActivityFeed {session} /></div>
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
    container-type: inline-size;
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
  .switch {
    display: inline-flex;
    align-items: center;
    gap: 0.4rem;
    padding: 0.45rem 0.8rem;
    border: 1.5px solid var(--ink);
    border-radius: 999px;
    background: var(--surface);
    font-weight: 600;
    cursor: pointer;
  }
  .switch .dot { width: 0.6rem; height: 0.6rem; border-radius: 50%; background: var(--tone); }
  .switch.offline { border-style: dashed; color: var(--graphite); }
  .switch.offline .dot { background: transparent; border: 1.5px solid var(--graphite); }
  .offline-banner {
    margin: 0;
    padding: 0.6rem 1.25rem;
    background: repeating-linear-gradient(-45deg, var(--surface) 0 8px, #e3e8ed 8px 9px);
    border-bottom: 1.5px dashed var(--graphite);
    font-size: 0.88rem;
  }
  .pad { padding: 0.75rem 1.25rem 0; }
  .pane-body {
    display: grid;
    grid-template-columns: minmax(14rem, 0.75fr) minmax(0, 1.6fr);
    gap: 1.25rem;
    padding: 1.1rem 1.25rem 1.4rem;
    flex: 1;
    align-content: start;
  }
  .pane-body:has(> :global(form.login)) { grid-template-columns: 1fr; }
  .pane-body > :global(*) { min-width: 0; }
  .feed-row { grid-column: 1 / -1; }
  /* Side by side only when the pane itself is wide; otherwise the canvas gets the full width. */
  @container (max-width: 60rem) {
    .pane-body { grid-template-columns: 1fr; }
  }
</style>
