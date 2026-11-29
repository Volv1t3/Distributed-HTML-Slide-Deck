<script lang="ts">
  import { visibleSlide } from "../lib/seatState";
  import { diffPatch, fromColorInput, toColorInput } from "../lib/editing";
  import type { SeatSession } from "../lib/session.svelte";

  let { session, embedded = false }: { session: SeatSession; embedded?: boolean } = $props();

  const deck = $derived(session.state.deck);
  const slide = $derived(visibleSlide(session.state)?.slide ?? null);
  let name = $state("");
  let widthPx = $state(1280);
  let heightPx = $state(720);
  let background = $state("#ffffff");

  // Reset the form when the committed settings change.
  $effect(() => {
    if (!deck) return;
    void deck.deck_settings_version;
    name = deck.name;
    widthPx = deck.width_px;
    heightPx = deck.height_px;
  });
  $effect(() => {
    if (slide) background = toColorInput(slide.metadata.background);
  });

  async function saveDeck(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (!deck) return;
    const patch = diffPatch(
      { name: deck.name, width_px: deck.width_px, height_px: deck.height_px },
      { name: name.trim(), width_px: Math.round(widthPx), height_px: Math.round(heightPx) },
    );
    if (Object.keys(patch).length) await session.saveDeckSettings(patch);
  }

  async function saveBackground(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (slide) await session.saveSlideBackground(fromColorInput(background, slide.metadata.background));
  }
</script>

<details class="settings" class:embedded open={embedded}>
  <summary class="eyebrow">Deck and slide settings</summary>
  <form class="row" onsubmit={saveDeck}>
    <label class="field name">Deck name<input bind:value={name} required maxlength="120" /></label>
    <label class="field">Width (px)<input type="number" min="320" max="3840" bind:value={widthPx} /></label>
    <label class="field">Height (px)<input type="number" min="320" max="3840" bind:value={heightPx} /></label>
    <button class="button" type="submit" disabled={session.busy}>Save deck settings</button>
  </form>
  {#if slide}
    <form class="row" onsubmit={saveBackground}>
      <label class="field">Slide background<input type="color" bind:value={background} /></label>
      <button class="button" type="submit" disabled={session.busy}>Save background</button>
    </form>
  {/if}
</details>

<style>
  .settings { border: 1.5px solid var(--rule); border-radius: var(--radius); background: var(--surface); padding: 0.5rem 0.8rem; }
  summary { cursor: pointer; }
  .row { display: flex; flex-wrap: wrap; align-items: end; gap: 0.5rem; margin-top: 0.6rem; }
  .name { flex: 1 1 12rem; }
  .field input[type="number"] { width: 6.5rem; }
  .field input[type="color"] { padding: 0.15rem; height: 2.3rem; width: 4rem; }
  .embedded { border: 0; padding: 0; background: none; }
  .embedded > summary { display: none; }
</style>
