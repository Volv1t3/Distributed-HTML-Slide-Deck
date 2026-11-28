<script lang="ts">
  import { moveSlide, newElement, type NewElementKind } from "../lib/editing";
  import { currentSlideId } from "../lib/seatState";
  import type { SeatSession } from "../lib/session.svelte";

  let { session }: { session: SeatSession } = $props();

  const deck = $derived(session.state.deck);
  const slideId = $derived(currentSlideId(session.state));
  const index = $derived(deck && slideId ? deck.slide_ids.indexOf(slideId) : -1);
  let confirmDelete = $state(false);

  const kinds: { kind: NewElementKind; label: string }[] = [
    { kind: "text_box", label: "Text" },
    { kind: "rectangle", label: "Rectangle" },
    { kind: "circle", label: "Circle" },
    { kind: "triangle", label: "Triangle" },
  ];

  function add(kind: NewElementKind): void {
    if (deck) void session.createElement(newElement(kind, deck.width_px, deck.height_px));
  }

  function move(direction: -1 | 1): void {
    if (!deck || !slideId) return;
    const order = moveSlide(deck.slide_ids, slideId, direction);
    if (order) void session.reorderSlides(order);
  }

  async function removeSlide(): Promise<void> {
    confirmDelete = false;
    if (slideId) await session.deleteSlide(slideId);
  }
</script>

<div class="toolbar" role="toolbar" aria-label="Edit the deck">
  <div class="group">
    <span class="eyebrow">Add</span>
    {#each kinds as item (item.kind)}
      <button type="button" class="tool" disabled={session.busy || !slideId} onclick={() => add(item.kind)}>{item.label}</button>
    {/each}
  </div>
  <div class="group">
    <span class="eyebrow">Slide</span>
    <button type="button" class="tool" disabled={session.busy} onclick={() => session.addSlide()}>New slide</button>
    <button type="button" class="tool" disabled={session.busy || index <= 0} onclick={() => move(-1)}>Move left</button>
    <button
      type="button"
      class="tool"
      disabled={session.busy || index < 0 || index >= (deck?.slide_ids.length ?? 0) - 1}
      onclick={() => move(1)}>Move right</button
    >
    {#if confirmDelete}
      <button type="button" class="tool danger" onclick={removeSlide}>Confirm delete</button>
      <button type="button" class="tool" onclick={() => (confirmDelete = false)}>Keep</button>
    {:else}
      <button
        type="button"
        class="tool danger-text"
        disabled={session.busy || !slideId || (deck?.slide_ids.length ?? 0) <= 1}
        onclick={() => (confirmDelete = true)}>Delete slide</button
      >
    {/if}
  </div>
</div>

<style>
  .toolbar { display: flex; flex-wrap: wrap; gap: 0.5rem 1.25rem; }
  .group { display: flex; flex-wrap: wrap; align-items: center; gap: 0.35rem; }
  .tool {
    padding: 0.3rem 0.65rem;
    border: 1.5px solid var(--rule);
    border-radius: 4px;
    background: var(--surface);
    font-size: 0.85rem;
    cursor: pointer;
  }
  .tool:hover:not(:disabled) { border-color: var(--ink); }
  .tool:disabled { opacity: 0.45; cursor: not-allowed; }
  .danger { background: var(--danger); border-color: var(--danger); color: var(--surface); }
  .danger-text { color: var(--danger); }
</style>
