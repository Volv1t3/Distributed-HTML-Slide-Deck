<script lang="ts">
  import { controlsFor, ROLE_LABEL } from "../lib/roles";
  import { overlayElements, projectedSlideIds } from "../lib/pending";
  import { currentSlideId, visibleSlide, ownerName, pendingCount } from "../lib/seatState";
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

  const viewState = $derived(session.state);
  const deck = $derived(viewState.deck);
  const controls = $derived(controlsFor(deck?.effective_access));
  const slide = $derived(visibleSlide(viewState));
  const lockCount = $derived(Object.keys(viewState.locks?.locks ?? {}).length);
  const pending = $derived(pendingCount(viewState));
  // Committed elements with this seat's unsent edits applied (offline or queued).
  const overlay = $derived(overlayElements(slide?.slide?.elements ?? [], slide?.slide_id ?? null, viewState.journal));
  const shownSlide = $derived(slide?.slide ? { ...slide.slide, elements: overlay.map((item) => item.element) } : null);
  const pendingKinds = $derived(new Map(
    overlay.filter((item) => item.pending).map((item) => [item.element.element_id, item.pending!] as const),
  ));
  // The panel shows the selected element as this seat will see it once its queue is sent;
  // its version stays the committed one, which saves chain from.
  const selected = $derived(overlay.find((item) => item.element.element_id === viewState.selectedElementId)?.element ?? null);

  type ToolTab = "insert" | "format" | "design" | "sharing" | "journal" | "review";
  let activeTab = $state<ToolTab>("insert");
  const tabs = $derived(deck ? [
    ...(controls.canEdit ? [{id:"insert", label:"insert"}, {id:"format", label:"format"}, {id:"design", label:"design"}] : []),
    ...(controls.canManageSharing && !deck?.draft && session.online ? [{id:"sharing",label:"sharing"}] : []),
    ...(!deck?.draft ? [{id:"journal",label:"journal"}] : []),
    ...(needsReview(viewState.journal) ? [{id:"review",label:"review edits"}] : []),
  ] as {id:ToolTab;label:string}[] : []);
  $effect(() => {
    if (!tabs.some(tab => tab.id === activeTab) && tabs.length) activeTab = tabs[0].id;
  });
  let lastSelection: string | null = null;
  $effect(() => {
    const id = viewState.selectedElementId;
    if (id && id !== lastSelection && controls.canEdit) activeTab = "format";
    lastSelection = id;
  });
  function tabKey(event: KeyboardEvent, index: number) {
    let next = index;
    if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
    else if (event.key === "ArrowLeft") next = (index + tabs.length - 1) % tabs.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = tabs.length - 1;
    else return;
    event.preventDefault();
    activeTab = tabs[next].id;
    const list = (event.currentTarget as HTMLElement).parentElement;
    (list?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next])?.focus();
  }

  function moved(elementId: string, dx: number, dy: number): void {
    // Start from the position the seat shows, including its own unsent moves.
    const element = overlay.find((item) => item.element.element_id === elementId)?.element;
    if (!element) return;
    void session.updateSelected({ x: element.configuration.x + dx, y: element.configuration.y + dy });
  }
</script>

<section class="deck-view" aria-label="Open deck">
  {#if viewState.removed && !viewState.openDeckId}
    <div class="removed" role="status">
      <span class="eyebrow">Access removed</span>
      <h3 class="deck-title">{viewState.removed.name}</h3>
      <p>You no longer have access to this deck, so its content is hidden. The owner can share it with you again.</p>
      {#if viewState.removed.preserved}
        <p class="kept"><strong>{viewState.removed.preserved} edit{viewState.removed.preserved === 1 ? "" : "s"} preserved</strong> in this
          seat's journal. If access returns, you can review each one before anything is sent.</p>
      {/if}
    </div>
  {:else if !viewState.openDeckId}
    <p class="placeholder">Choose a deck to open it.</p>
  {:else if !deck && viewState.unavailable}
    <p class="placeholder">
      This deck has no offline copy on this seat, so it can't open while offline. Go online to open it.
    </p>
  {:else if !deck}
    <p class="placeholder">{session.online ? "Reading the deck from the leader…" : "Opening this seat's offline copy…"}</p>
  {:else}
    <header class="document-head">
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

    {#if viewState.accessChange}
      <p class="notice" role="status">
        Your access changed from {ROLE_LABEL[viewState.accessChange.previous_access]} to
        {ROLE_LABEL[viewState.accessChange.effective_access]}.
      </p>
    {/if}
    {#if !controls.canEdit}
      <p class="notice quiet">You can view this deck. Editing is turned off.</p>
    {/if}

    <div class="tool-ribbon">
      <div class="tool-tabs pivot" role="tablist" aria-label="editor tools">
        {#each tabs as tab, index (tab.id)}
          <button role="tab" id={"tab-" + session.id + "-" + tab.id}
            aria-controls={"tools-" + session.id + "-" + tab.id}
            aria-selected={activeTab === tab.id} tabindex={activeTab === tab.id ? 0 : -1}
            onclick={() => activeTab = tab.id} onkeydown={(event) => tabKey(event,index)}>
            {tab.label}{#if tab.id === "journal" && pending}<span class="pending-count">{pending}</span>{/if}
          </button>
        {/each}
      </div>
      {#each tabs as tab (tab.id)}
        <div class="ribbon-panel" role="tabpanel" id={"tools-" + session.id + "-" + tab.id}
          aria-labelledby={"tab-" + session.id + "-" + tab.id} hidden={activeTab !== tab.id} tabindex="0">
          {#if tab.id === "insert"}
            <h4 class="tool-heading">elements &amp; slides</h4>
            <EditToolbar {session} />
          {:else if tab.id === "format"}
            {#if selected}<PropertyPanel {session} element={selected} compact />
            {:else}<h4 class="tool-heading">element properties</h4><p class="tool-hint">select an element on the slide to format its text, appearance, or position</p>{/if}
          {:else if tab.id === "design"}
            <SettingsPanel {session} embedded />
          {:else if tab.id === "sharing" && deck}
            <SharingPanel {session} deckId={deck.deck_id} embedded />
          {:else if tab.id === "journal"}
            <JournalPanel {session} embedded />
          {:else if tab.id === "review" && deck}
            <ReviewPanel {session} deckId={deck.deck_id} />
          {/if}
        </div>
      {/each}
    </div>

    <div class="slide-navigation">
      <SlideRail slideIds={projectedSlideIds(deck, viewState.journal)} current={currentSlideId(viewState)} onSelect={(id) => session.selectSlide(id)} />
      <span>{session.online ? "online" : "offline · changes queued locally"}</span>
    </div>
    {#if session.editMessage}
      <p class="edit-message" class:failed={!session.editMessage.ok} role="status">{session.editMessage.text}</p>
    {/if}

    {#if slide?.slide && shownSlide}
      <div class="canvas-stage">
      <SlideCanvas
        widthPx={deck.width_px}
        heightPx={deck.height_px}
        slide={shownSlide}
        locks={viewState.locks?.locks ?? {}}
        editable={controls.canEdit}
        selectedId={viewState.selectedElementId}
        pending={pendingKinds}
        onSelect={(id) => (id === null ? session.deselect() : session.select(id))}
        onMove={moved}
      />
      </div>
      <p class="caption mono">
        {overlay.length} element{overlay.length === 1 ? "" : "s"} · {lockCount}
        locked · {deck.width_px}×{deck.height_px}{#if pending} · {pending} waiting to send{/if}
      </p>
    {:else if deck.slide_ids.length === 0}
      <p class="placeholder">This deck has no slides.</p>
    {:else}
      <p class="placeholder">Reading the slide…</p>
    {/if}
  {/if}
</section>

<style>
  .deck-view {
    display: grid; gap: 0.5rem; align-content: start; min-width: 0;
    padding-top: 1rem; padding-right: clamp(1rem, 3cqw, 3rem);
  }
  .document-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0.5rem 1.5rem; padding: 0.25rem 0; }
  /* Metro pivot over a flat panel: no box around the headers, content directly below. */
  .tool-ribbon { display: grid; gap: var(--gutter); }
  .tool-tabs { padding-top: 0.25rem; }
  .tool-tabs button { display: inline-flex; align-items: baseline; gap: 0.4rem; }
  .pending-count { padding: 0 0.4rem; background: var(--tone); color: white; font: var(--type-caption); font-weight: 600; }
  .ribbon-panel { padding: var(--gutter) var(--margin); height: 12.5rem; overflow: auto; background: var(--surface); }
  .ribbon-panel:not([hidden]) { animation: enter 260ms cubic-bezier(0.1, 0.9, 0.2, 1); }
  .ribbon-panel[hidden] { display: none; }
  .tool-heading { font: var(--type-caption); font-weight: 600; color: var(--graphite); margin: 0 0 0.65rem; }
  .tool-hint { margin: 0; font: var(--type-body); color: var(--graphite); }
  .slide-navigation { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.75rem; font-size: 0.85rem; color: var(--graphite); padding: 0.5rem 0; }
  .canvas-stage { min-height: 22rem; height: max(22rem, calc(100dvh - 26rem)); padding: var(--margin); background: #1515150f; display: grid; place-items: center; overflow: auto; }
  .canvas-stage :global(svg.canvas) { width: 100%; height: 100%; max-height: 100%; border-radius: 0; box-shadow: none; }
  @container (max-width: 620px) {
    .ribbon-panel { height: 16rem; }
    .canvas-stage { padding: 0.5rem; height: 50dvh; min-height: 16rem; }
    .ribbon-panel { padding: var(--gutter); }
  }

  .deck-title { margin: 0.1rem 0 0.35rem; font: var(--type-pivot); letter-spacing: var(--tight); overflow-wrap: anywhere; }
  .meta { display: flex; flex-wrap: wrap; gap: 0.6rem; align-items: center; margin: 0; font-size: 0.85rem; color: var(--graphite); }
  .versions { font-size: 0.75rem; }
  .notice {
    margin: 0;
    padding: 0.45rem 0.7rem;
    border-left: 4px solid var(--tone);
    background: #ffffff9c;
    font-size: 0.9rem;
  }
  .notice.quiet { border-left-color: var(--graphite); color: var(--graphite); }
  .caption { margin: 0; font-size: 0.75rem; color: var(--graphite); }
  .draft-chip {
    font-family: var(--display); font-size: 0.7rem; font-weight: 600; letter-spacing: 0.06em;
    text-transform: uppercase; padding: 0.12rem 0.45rem; border: 1px solid var(--ink); color: var(--ink);
  }
  .publish {
    display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem 0.8rem; padding: 0.6rem 0.8rem;
    border: 1px solid var(--tone); background: var(--surface); font-size: 0.88rem;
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
    border: 1px solid var(--danger);
    padding: 0.9rem 1rem;
    background: var(--surface);
  }
  .removed .eyebrow { color: var(--danger-ink); }
  .removed p { margin: 0; font-size: 0.9rem; color: var(--graphite); }
  .removed .kept { margin-top: 0.5rem; color: var(--ink); }
</style>
