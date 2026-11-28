import { api, editApi, eventsUrl } from "./api";
import { describeEdit, describeStatus } from "./messages";
import { expectedVersion } from "./pending";
import {
  applySeatEvent, currentSlideId, initialSeatState, isOpenDraft, openDeckState, selectedElement,
  selectElementState, selectSlideState, type SeatState,
} from "./seatState";
import type { ActivityEntry, ClusterView, EditResult, GatewayEvent, SeatId, SeatView } from "./types";

const SUCCESS = new Set([
  "CREATED_AND_LOCKED", "LOCK_ACQUIRED", "ALREADY_HELD", "RELEASED", "SAVED", "DELETED", "CREATED",
  "REORDERED", "DECK_SETTINGS_UPDATED", "SLIDE_SETTINGS_UPDATED", "DRAFT_SAVED",
]);

/** Latest cluster snapshot from whichever seat stream delivered it last. */
export const clusterStore = $state<{ view: ClusterView | null }>({ view: null });

const EVENT_TYPES = [
  "seat", "cluster", "decks", "drafts", "deck", "slide", "locks", "access", "denied", "journal", "unavailable",
  "activity",
] as const;

/** One browser seat: its SSE stream and the state rendered from it. */
export class SeatSession {
  readonly id: SeatId;
  state = $state<SeatState>(initialSeatState("a"));
  connected = $state(false);
  /** Outcome of this seat's last edit, in plain words. */
  editMessage = $state<{ text: string; ok: boolean } | null>(null);
  busy = $state(false);
  /** Gateway calls for this seat, newest first (at most 50). */
  activity = $state<ActivityEntry[]>([]);
  #source: EventSource | null = null;

  constructor(id: SeatId) {
    this.id = id;
    this.state = initialSeatState(id);
  }

  connect(): void {
    if (this.#source) return;
    const source = new EventSource(eventsUrl(this.id));
    source.onopen = () => (this.connected = true);
    // EventSource reconnects on its own; the gateway resends snapshots on reconnect.
    source.onerror = () => (this.connected = false);
    for (const type of EVENT_TYPES) {
      source.addEventListener(type, (message) => {
        const data = JSON.parse((message as MessageEvent<string>).data);
        this.handle({ type, data } as GatewayEvent);
      });
    }
    this.#source = source;
  }

  disconnect(): void {
    this.#source?.close();
    this.#source = null;
    this.connected = false;
  }

  handle(event: GatewayEvent): void {
    if (event.type === "cluster") {
      clusterStore.view = event.data;
      return;
    }
    if (event.type === "activity") {
      const seen = new Set(this.activity.map((entry) => entry.id));
      const fresh = event.data.entries.filter((entry) => !seen.has(entry.id)).reverse();
      this.activity = [...fresh, ...this.activity].slice(0, 50);
      return;
    }
    this.state = applySeatEvent(this.state, event);
  }

  /** Apply the seat view returned by a login/logout response without waiting for SSE. */
  applySeat(seat: SeatView): void {
    this.handle({ type: "seat", data: seat });
  }

  /** Open a deck: the gateway starts polling it and streams deck, slide and lock events. */
  open(deckId: string | null): void {
    if (deckId !== null && deckId === this.state.openDeckId && this.state.deck) return; // already showing it
    this.state = openDeckState(this.state, deckId);
    void api.watch(this.id, deckId);
  }

  selectSlide(slideId: string): void {
    if (!this.state.openDeckId) return;
    void this.deselect();
    this.state = selectSlideState(this.state, slideId);
    void api.watch(this.id, this.state.openDeckId, slideId);
  }

  // ---- editing: every call journals one intention in the gateway -------------

  #edits() {
    return this.state.openDeckId ? editApi(this.id, this.state.openDeckId) : null;
  }

  async #run(action: Promise<EditResult>, quietSuccess = false): Promise<EditResult> {
    this.busy = true;
    const result = await action;
    this.busy = false;
    const queued = result.status === "PENDING_SYNC" && !this.online;
    const ok = SUCCESS.has(result.status) || queued;
    const text = queued ? "Saved in this seat's journal. It will be sent when you go online." : ok ? "Saved." : describeEdit(result);
    this.editMessage = ok && quietSuccess && !queued ? null : { text, ok };
    return result;
  }

  #myToken(elementId: string): number | null {
    if (isOpenDraft(this.state)) return 1; // a private draft has a single writer and no locks
    const lock = this.state.locks?.locks[elementId];
    return lock?.mine ? lock.fencing_token : null;
  }

  /** Offline: edits journal in the gateway and nothing reaches the cluster until online. */
  async setOnline(online: boolean): Promise<void> {
    const result = await api.online(this.id, online);
    if (result.status === "ONLINE" || result.status === "OFFLINE") {
      this.applySeat(result.seat as SeatView);
      this.editMessage = online ? { text: "Back online. Queued edits are being sent in order.", ok: true } : null;
    }
    else this.editMessage = { text: describeStatus(result.status), ok: false };
  }

  get online(): boolean {
    return this.state.seat.online !== false;
  }

  /** Take the element's lock; editing starts only once the cluster grants it. */
  async select(elementId: string): Promise<void> {
    const edits = this.#edits();
    if (!edits || this.state.selectedElementId === elementId) return;
    await this.deselect();
    if (isOpenDraft(this.state)) {
      this.state = selectElementState(this.state, elementId); // no lock to take in a draft
      return;
    }
    const result = await this.#run(edits.acquire(elementId), true);
    if (result.status === "LOCK_ACQUIRED" || result.status === "ALREADY_HELD") {
      this.state = selectElementState(this.state, elementId);
    }
  }

  async deselect(): Promise<void> {
    const edits = this.#edits();
    const id = this.state.selectedElementId;
    if (!edits || id === null) return;
    this.state = selectElementState(this.state, null);
    if (isOpenDraft(this.state)) return;
    const token = this.#myToken(id);
    if (token !== null) await this.#run(edits.release(id, token), true);
  }

  async createElement(element: object): Promise<void> {
    const edits = this.#edits();
    const slideId = currentSlideId(this.state);
    if (!edits || !slideId) return;
    await this.deselect();
    const result = await this.#run(edits.createElement(slideId, element), true);
    const elementId = result.intention?.element_id ?? (result.element_id as string | undefined);
    // The creator already holds the new element's lock (or, in a draft, needs none).
    if ((result.status === "CREATED_AND_LOCKED" || result.status === "DRAFT_SAVED") && elementId) {
      this.state = selectElementState(this.state, elementId);
    }
  }

  async updateSelected(patch: object): Promise<void> {
    const edits = this.#edits();
    const element = selectedElement(this.state);
    if (!edits || !element || Object.keys(patch).length === 0) return;
    const token = this.#myToken(element.element_id);
    if (token === null) {
      this.editMessage = { text: describeEdit({ status: "STALE_TOKEN" }), ok: false };
      return;
    }
    const expected = expectedVersion(element.element_id, element.version, this.state.journal);
    await this.#run(edits.update(element.element_id, patch, token, expected));
  }

  async deleteSelected(): Promise<void> {
    const edits = this.#edits();
    const element = selectedElement(this.state);
    const token = element ? this.#myToken(element.element_id) : null;
    if (!edits || !element || token === null) return;
    const expected = expectedVersion(element.element_id, element.version, this.state.journal);
    const result = await this.#run(edits.remove(element.element_id, token, expected));
    if (result.status === "DELETED") this.state = selectElementState(this.state, null);
  }

  async addSlide(): Promise<void> {
    const edits = this.#edits();
    const deck = this.state.deck;
    if (!edits || !deck) return;
    await this.#run(edits.addSlide(deck.deck_version, currentSlideId(this.state)));
  }

  async deleteSlide(slideId: string): Promise<void> {
    const edits = this.#edits();
    const deck = this.state.deck;
    if (!edits || !deck) return;
    await this.deselect();
    await this.#run(edits.deleteSlide(slideId, deck.deck_version));
  }

  async reorderSlides(slideIds: string[]): Promise<void> {
    const edits = this.#edits();
    const deck = this.state.deck;
    if (!edits || !deck) return;
    await this.#run(edits.reorder(slideIds, deck.deck_version));
  }

  async saveSlideBackground(background: string): Promise<void> {
    const edits = this.#edits();
    const slide = this.state.slide?.slide;
    if (!edits || !slide) return;
    const version = (slide.metadata as { slide_settings_version?: number }).slide_settings_version ?? 0;
    await this.#run(edits.slideSettings(slide.metadata.slide_id, { background }, version));
  }

  /** Publish the open draft through Raft (ADR-012). Needs the seat online. */
  async publishDraft(): Promise<void> {
    const deckId = this.state.openDeckId;
    if (!deckId || !isOpenDraft(this.state)) return;
    await this.deselect();
    this.busy = true;
    const result = await api.publishDraft(this.id, deckId);
    this.busy = false;
    const ok = result.status === "PUBLISHED";
    this.editMessage = { text: ok ? "Published. The deck is now in the cluster and private to you until you share it." : describeStatus(result.status), ok };
  }

  async saveDeckSettings(patch: object): Promise<void> {
    const edits = this.#edits();
    const deck = this.state.deck;
    if (!edits || !deck || Object.keys(patch).length === 0) return;
    await this.#run(edits.deckSettings(patch, deck.deck_settings_version));
  }
}
