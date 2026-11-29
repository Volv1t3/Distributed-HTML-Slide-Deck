<script lang="ts">
  import { untrack } from "svelte";
  import type { Preview } from "./PreviewTile.svelte";
  import SlideCanvas from "./SlideCanvas.svelte";
  import { api } from "../lib/api";
  import { describeStatus } from "../lib/messages";
  import type { SeatSession } from "../lib/session.svelte";
  let { session }: { session: SeatSession } = $props();
  const decks = $derived([...(session.state.drafts ?? []), ...(session.state.decks?.owned ?? []), ...(session.state.decks?.shared ?? [])]);
  const signature = $derived(JSON.stringify(decks.map(d => [d.deck_id, d.name, "deck_version" in d ? d.deck_version : d.slide_count])));
  let previews = $state<Preview[]>([]);
  let creating = $state(false);
  let name = $state("");
  let message = $state("");
  let busy = $state(false);
  function open(id: string) {
    session.open(id);
    location.hash = "#/seat/" + session.id + "/editor";
  }
  async function create(event: SubmitEvent) {
    event.preventDefault();
    busy = true;
    const result = await api.createDeck(session.id, name);
    busy = false;
    if (result.status === "DRAFT_CREATED") {
      open((result.deck as {deck_id: string}).deck_id);
    } else message = describeStatus(result.status);
  }
  let loading = $state(true);
  $effect(() => {
    signature;
    const online = session.online;
    const controller = new AbortController();
    // Fetch once per deck revision, with bounded concurrency. Never change the editor watch.
    const items = untrack(() => [...decks]);
    // Discard revoked decks immediately, but retain valid art during refresh.
    const ids = new Set(items.map(deck => deck.deck_id));
    previews = untrack(() => previews.filter(preview => ids.has(preview.deck_id)));
    const next: Preview[] = [];
    loading = true;
    void (async () => {
      for (let offset = 0; offset < items.length; offset += 4) {
        const batch = await Promise.all(items.slice(offset, offset + 4).map(async deck => {
          try {
            const response = await fetch("/api/seats/" + session.id + "/decks/" + encodeURIComponent(deck.deck_id) + "/thumbnail", { signal: controller.signal, cache: "no-store" });
            const data = await response.json();
            return data.status === "OK" ? { ...data, name: deck.name } as Preview : null;
          } catch { return null; }
        }));
        if (controller.signal.aborted) return;
        next.push(...batch.filter((p): p is Preview => p !== null));
      }
      if (!controller.signal.aborted) {
        previews = next;
        loading = false;
      }
    })();
    return () => controller.abort();
  });
</script>
<div class="library">
  <header>
    <div><h1>{session.state.seat.user?.first_name} {session.state.seat.user?.last_name}</h1><p>{session.state.seat.user?.email}</p></div>
    <button class="create-link" onclick={() => creating = !creating} aria-expanded={creating}>create new deck +</button>
  </header>
  {#if creating}
    <form class="create" onsubmit={create}>
      <label class="field">deck name<input bind:value={name} required maxlength="120" /></label>
      <button class="button" disabled={busy}>{busy ? "creating…" : "create draft"}</button>
    </form>
  {/if}
  {#if message}<p class="error" role="alert">{message}</p>{/if}
  {#if loading && !previews.length}<p role="status">loading presentations…</p>{/if}
  {#if decks.length === 0 && !loading}<p>your studio starts here · create a new deck</p>{/if}
  <div class="gallery" role="group" aria-label="your presentations">
    {#each decks as deck (deck.deck_id)}
      {@const preview = previews.find(p => p.deck_id === deck.deck_id)}
      <button class="card" onclick={() => open(deck.deck_id)}
        aria-label={"edit " + deck.name}>
        <div class="preview" aria-hidden="true">
          {#if preview?.slide}<SlideCanvas widthPx={preview.width_px} heightPx={preview.height_px} slide={preview.slide} locks={{}} />
          {:else}<span>{deck.name}</span>{/if}
        </div>
        <span class="caption"><strong>{deck.name}</strong><span>{"effective_access" in deck ? deck.effective_access === "OWNER" ? "your presentation" : "shared with you" : "private draft"}</span></span>
      </button>
    {/each}
  </div>
</div>
<style>
  .library { min-width: 0; overflow: clip; }
  header { display: flex; justify-content: space-between; gap: 2rem; align-items: center; padding-right: 3cqw; margin-bottom: 2rem; }
  h1 { font-weight: 300; font-size: clamp(2rem, 4cqw, 3.5rem); margin: 0; }
  header p { font-size: 1.2rem; margin: 0.25rem 0 0; }
  .create-link { background: none; border: 0; font-size: clamp(1.4rem, 3cqw, 2.5rem); font-weight: 600; padding: 0; }
  .create { display: flex; align-items: end; flex-wrap: wrap; gap: 1rem; max-width: 38rem; margin-bottom: 2rem; }
  .create .field { flex: 1; }
  .gallery { width: calc(100% + 8rem); min-height: 70dvh; display: grid; grid-template-columns: repeat(6, minmax(0,1fr)); grid-auto-rows: clamp(4rem, 10cqw, 10rem); grid-auto-flow: dense; gap: 1rem; align-content: start; }
  .card { position: relative; grid-column: span 2; grid-row: span 2; border: 0; background: #ffffff80; padding: 0; overflow: hidden; text-align: left; min-width: 0; }
  .card:nth-child(4n) { grid-column: span 3; }
  .card:hover, .card:focus-visible { outline: 2px solid var(--tone); outline-offset: -2px; }
  .preview { position: absolute; inset: 0; display: grid; place-items: center; }
  .preview :global(svg) { width: 100%; height: 100%; border-radius: 0; box-shadow: none; }
  .preview > span { font-size: 2rem; padding: 1rem; }
  .caption { position: absolute; inset-inline: 0; bottom: 0; display: grid; padding: 1rem; background: #ffffffdb; }
  .caption strong { font-size: 1.4rem; font-weight: 400; overflow-wrap: anywhere; }
  .caption > span { font-size: 0.85rem; }
  @container (max-width:620px) {
    header { flex-direction: column; align-items: start; }
    .gallery { width: calc(100% + 2rem); grid-template-columns: repeat(2,minmax(0,1fr)); grid-auto-rows: 7rem; }
    .card, .card:nth-child(4n) { grid-column: auto; grid-row: span 2; }
  }
</style>
