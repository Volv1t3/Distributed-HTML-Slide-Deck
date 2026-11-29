<script lang="ts">
  import { untrack } from "svelte";
  import PreviewTile, { type Preview } from "./PreviewTile.svelte";
  import { hubTiles } from "../lib/hub";
  import type { SeatSession } from "../lib/session.svelte";
  let { session, href }: { session: SeatSession; href: string } = $props();
  const tiles = $derived(hubTiles(session.state.drafts, session.state.decks));
  const decks = $derived([...(session.state.drafts ?? []), ...(session.state.decks?.owned ?? []), ...(session.state.decks?.shared ?? [])]);
  const signature = $derived(JSON.stringify(decks.map(d => [d.deck_id, d.name, "deck_version" in d ? d.deck_version : d.slide_count])));
  let previews = $state<Preview[]>([]);
  let paused = $state(false);
  let hovering = $state(false);
  let focused = $state(false);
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

<section class="hub" aria-label="presentations">
  <div class="heading">
    <a class="hub-title" {href}>edit your presentations <span aria-hidden="true">→</span></a>
    <button class="motion" aria-pressed={paused} onclick={() => paused = !paused}>{paused ? "resume live tiles" : "pause live tiles"}</button>
  </div>
  <div class="mosaic" role="group" aria-label="your decks" onmouseenter={() => hovering = true}
    onmouseleave={() => hovering = false} onfocusin={() => focused = true} onfocusout={() => focused = false}>
    {#each tiles as tile, index (tile.deck_id)}
      <PreviewTile {tile} {index} preview={previews.find((p) => p.deck_id === tile.deck_id) ?? null}
        href={href.replace("/presentations", "/editor")} paused={paused || hovering || focused}
        onOpen={(id) => session.open(id)} />
    {/each}
    <a class="tile-new" class:wide={tiles.length === 0} {href} aria-label="create a new deck">
      <span class="plus" aria-hidden="true">+</span>
      <span class="new-label">new deck</span>
    </a>
  </div>
  {#if loading && tiles.length}<p class="status" role="status">loading slide previews…</p>{/if}
</section>

<style>
  .hub { min-width: 0; display: flex; flex-direction: column; position: relative; }
  .heading { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 0.5rem; padding-right: 3cqw; margin-bottom: 1.25rem; }
  .hub-title { display: flex; gap: 0.75rem; font: var(--type-title); font-weight: 600; letter-spacing: var(--tight); text-decoration: none; }
  .hub-title:hover { color: var(--tone-ink); }
  .motion { border: 0; padding: 0; background: none; font: var(--type-caption); color: var(--graphite); text-decoration: underline; text-underline-offset: 0.2em; }
  /* Metro start-screen grid: square medium tiles, a wide first tile, a 12px gutter. */
  .mosaic {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(9rem, 1fr)); grid-auto-flow: dense;
    gap: var(--gutter); padding-right: var(--margin); align-content: start;
  }
  .tile-new {
    aspect-ratio: 1; min-width: 0; min-height: 0; overflow: hidden; display: flex; flex-direction: column; justify-content: space-between;
    padding: var(--gutter); background: var(--tone); color: white; text-decoration: none;
  }
  .tile-new.wide { grid-column: span 2; aspect-ratio: 2; }
  .tile-new:active { transform: scale(0.97); }
  .plus { font: var(--type-pivot); line-height: 0.8; }
  .new-label { font: var(--type-caption); font-weight: 600; }
  .status { margin: 0.75rem 0 0; font: var(--type-caption); color: var(--graphite); }
  @container (max-width: 620px) {
    .heading { padding-right: var(--margin); }
  }
</style>
