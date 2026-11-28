<script lang="ts">
  import { controlsFor, ROLE_LABEL } from "../lib/roles";
  import { currentSlideId, ownerName, pendingCount, selectedElement } from "../lib/seatState";
  import type { SeatSession } from "../lib/session.svelte";
  import EditToolbar from "./EditToolbar.svelte";
  import PropertyPanel from "./PropertyPanel.svelte";
  import RoleBadge from "./RoleBadge.svelte";
  import SettingsPanel from "./SettingsPanel.svelte";
  import SlideCanvas from "./SlideCanvas.svelte";
  import SlideRail from "./SlideRail.svelte";

  let { session }: { session: SeatSession } = $props();

  const state = $derived(session.state);
  const deck = $derived(state.deck);
  const controls = $derived(controlsFor(deck?.effective_access));
  const slide = $derived(state.slide);
  const lockCount = $derived(Object.keys(state.locks?.locks ?? {}).length);
  const selected = $derived(selectedElement(state));
  const pending = $derived(pendingCount(state));
  const pendingElements = $derived(new Set(
    (state.journal?.intentions ?? [])
      .filter((i) => (i.lifecycle === "PENDING_SYNC" || i.lifecycle === "IN_FLIGHT") && i.element_id)
      .map((i) => i.element_id as string),
  ));

  function moved(elementId: string, dx: number, dy: number): void {
    const element = state.slide?.slide?.elements.find((candidate) => candidate.element_id === elementId);
    if (!element) return;
    void session.updateSelected({ x: element.configuration.x + dx, y: element.configuration.y + dy });
  }
</script>

<section class="deck-view" aria-label="Open deck">
  {#if state.removed && !state.openDeckId}
    <div class="removed" role="status">
      <span class="eyebrow">Access removed</span>
      <h3 class="deck-title">{state.removed.name}</h3>
      <p>You no longer have access to this deck, so its content is hidden. The owner can share it with you again.</p>
    </div>
  {:else if !state.openDeckId}
    <p class="placeholder">Choose a deck to open it.</p>
  {:else if !deck}
    <p class="placeholder">Reading the deck from the leader…</p>
  {:else}
    <header>
      <span class="eyebrow">Open deck</span>
      <h3 class="deck-title">{deck.name}</h3>
      <p class="meta">
        <RoleBadge role={deck.effective_access} />
        <span>Owned by {deck.effective_access === "OWNER" ? "you" : ownerName(deck)}</span>
        <span class="mono versions">deck v{deck.deck_version} · access v{deck.access_version} · as of index {deck.applied_index}</span>
      </p>
    </header>

    {#if state.accessChange}
      <p class="notice" role="status">
        Your access changed from {ROLE_LABEL[state.accessChange.previous_access]} to
        {ROLE_LABEL[state.accessChange.effective_access]}.
      </p>
    {/if}
    {#if !controls.canEdit}
      <p class="notice quiet">You can view this deck. Editing is turned off.</p>
    {/if}

    <SlideRail slideIds={deck.slide_ids} current={currentSlideId(state)} onSelect={(id) => session.selectSlide(id)} />
    {#if controls.canEdit}<EditToolbar {session} />{/if}

    {#if session.editMessage}
      <p class="edit-message" class:failed={!session.editMessage.ok} role="status">{session.editMessage.text}</p>
    {/if}

    {#if slide?.slide}
      <SlideCanvas
        widthPx={deck.width_px}
        heightPx={deck.height_px}
        slide={slide.slide}
        locks={state.locks?.locks ?? {}}
        editable={controls.canEdit}
        selectedId={state.selectedElementId}
        pending={pendingElements}
        onSelect={(id) => (id === null ? session.deselect() : session.select(id))}
        onMove={moved}
      />
      <p class="caption mono">
        {slide.slide.elements.length} element{slide.slide.elements.length === 1 ? "" : "s"} · {lockCount}
        locked · {deck.width_px}×{deck.height_px}{#if pending} · {pending} waiting to send{/if}
      </p>
      {#if controls.canEdit && selected}
        <PropertyPanel {session} element={selected} />
      {:else if controls.canEdit}
        <p class="placeholder">Select an element to edit it. Selecting takes its lock, so others see it's yours.</p>
      {/if}
      {#if controls.canEdit}<SettingsPanel {session} />{/if}
    {:else if deck.slide_ids.length === 0}
      <p class="placeholder">This deck has no slides.</p>
    {:else}
      <p class="placeholder">Reading the slide…</p>
    {/if}
  {/if}
</section>

<style>
  .deck-view { display: grid; gap: 0.7rem; align-content: start; min-width: 0; }
  .deck-title { margin: 0.1rem 0 0.35rem; font-size: 1.4rem; overflow-wrap: anywhere; }
  .meta { display: flex; flex-wrap: wrap; gap: 0.6rem; align-items: center; margin: 0; font-size: 0.85rem; color: var(--graphite); }
  .versions { font-size: 0.75rem; }
  .notice {
    margin: 0;
    padding: 0.45rem 0.7rem;
    border-left: 4px solid var(--tone);
    background: var(--surface);
    font-size: 0.9rem;
  }
  .notice.quiet { border-left-color: var(--graphite); color: var(--graphite); }
  .caption { margin: 0; font-size: 0.75rem; color: var(--graphite); }
  .edit-message {
    margin: 0;
    padding: 0.4rem 0.7rem;
    border-left: 4px solid var(--tone);
    background: var(--surface);
    font-size: 0.9rem;
  }
  .edit-message.failed { border-left-color: var(--danger); }
  .placeholder { color: var(--graphite); font-size: 0.9rem; margin: 0; }
  .removed {
    border: 1.5px dashed var(--danger);
    border-radius: var(--radius);
    padding: 0.9rem 1rem;
    background: var(--surface);
  }
  .removed .eyebrow { color: var(--danger); }
  .removed p { margin: 0; font-size: 0.9rem; color: var(--graphite); }
</style>
