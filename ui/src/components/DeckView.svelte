<script lang="ts">
  import { controlsFor, ROLE_LABEL } from "../lib/roles";
  import { overlayElements } from "../lib/pending";
  import { currentSlideId, ownerName, pendingCount } from "../lib/seatState";
  import type { SeatSession } from "../lib/session.svelte";
  import EditToolbar from "./EditToolbar.svelte";
  import JournalPanel from "./JournalPanel.svelte";
  import ReviewPanel from "./ReviewPanel.svelte";
  import SharingPanel from "./SharingPanel.svelte";
  import { needsReview } from "../lib/review";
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
  const pending = $derived(pendingCount(state));
  // Committed elements with this seat's unsent edits applied (offline or queued).
  const overlay = $derived(overlayElements(slide?.slide?.elements ?? [], slide?.slide_id ?? null, state.journal));
  const shownSlide = $derived(slide?.slide ? { ...slide.slide, elements: overlay.map((item) => item.element) } : null);
  const pendingKinds = $derived(new Map(
    overlay.filter((item) => item.pending).map((item) => [item.element.element_id, item.pending!] as const),
  ));
  // The panel shows the selected element as this seat will see it once its queue is sent;
  // its version stays the committed one, which saves chain from.
  const selected = $derived(overlay.find((item) => item.element.element_id === state.selectedElementId)?.element ?? null);

  function moved(elementId: string, dx: number, dy: number): void {
    // Start from the position the seat shows, including its own unsent moves.
    const element = overlay.find((item) => item.element.element_id === elementId)?.element;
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
      {#if state.removed.preserved}
        <p class="kept"><strong>{state.removed.preserved} edit{state.removed.preserved === 1 ? "" : "s"} preserved</strong> in this
          seat's journal. If access returns, you can review each one before anything is sent.</p>
      {/if}
    </div>
  {:else if !state.openDeckId}
    <p class="placeholder">Choose a deck to open it.</p>
  {:else if !deck && state.unavailable}
    <p class="placeholder">
      This deck has no offline copy on this seat, so it can't open while offline. Go online to open it.
    </p>
  {:else if !deck}
    <p class="placeholder">{session.online ? "Reading the deck from the leader…" : "Opening this seat's offline copy…"}</p>
  {:else}
    <header>
      <span class="eyebrow">Open deck</span>
      <h3 class="deck-title">{deck.name}</h3>
      {#if deck.draft}
        <p class="meta"><span class="draft-chip">Draft</span><span>Only on this seat. Nobody else can see it until you publish it.</span></p>
      {:else}
        <p class="meta">
          <RoleBadge role={deck.effective_access} />
          <span>Owned by {deck.effective_access === "OWNER" ? "you" : ownerName(deck)}</span>
          <span class="mono versions">deck v{deck.deck_version} · access v{deck.access_version} · as of index {deck.applied_index}</span>
        </p>
      {/if}
    </header>
    {#if deck.draft}
      <div class="publish">
        <button class="button" type="button" disabled={session.busy || !session.online} onclick={() => session.publishDraft()}>
          Publish deck
        </button>
        <span>{session.online
          ? "Publishing sends this draft through the cluster. It stays private to you until you share it."
          : "Publishing needs the cluster. Keep editing; go online to publish."}</span>
      </div>
    {/if}

    {#if state.accessChange}
      <p class="notice" role="status">
        Your access changed from {ROLE_LABEL[state.accessChange.previous_access]} to
        {ROLE_LABEL[state.accessChange.effective_access]}.
      </p>
    {/if}
    {#if !controls.canEdit}
      <p class="notice quiet">You can view this deck. Editing is turned off.</p>
    {/if}
    {#if !deck.draft && needsReview(state.journal)}<ReviewPanel {session} deckId={deck.deck_id} />{/if}

    <SlideRail slideIds={deck.slide_ids} current={currentSlideId(state)} onSelect={(id) => session.selectSlide(id)} />
    {#if controls.canEdit}<EditToolbar {session} />{/if}

    {#if session.editMessage}
      <p class="edit-message" class:failed={!session.editMessage.ok} role="status">{session.editMessage.text}</p>
    {/if}

    {#if slide?.slide && shownSlide}
      <SlideCanvas
        widthPx={deck.width_px}
        heightPx={deck.height_px}
        slide={shownSlide}
        locks={state.locks?.locks ?? {}}
        editable={controls.canEdit}
        selectedId={state.selectedElementId}
        pending={pendingKinds}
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
      {#if controls.canManageSharing && !deck.draft && session.online}<SharingPanel {session} deckId={deck.deck_id} />{/if}
      {#if !deck.draft}<JournalPanel {session} />{/if}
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
  .draft-chip {
    font-family: var(--display); font-stretch: 112%; font-size: 0.7rem; font-weight: 700; letter-spacing: 0.06em;
    text-transform: uppercase; padding: 0.12rem 0.45rem; border-radius: 3px; border: 1.5px dashed var(--ink); color: var(--ink);
  }
  .publish {
    display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem 0.8rem; padding: 0.6rem 0.8rem;
    border: 1.5px dashed var(--tone); border-radius: var(--radius); background: var(--surface); font-size: 0.88rem;
  }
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
  .removed .kept { margin-top: 0.5rem; color: var(--ink); }
</style>
