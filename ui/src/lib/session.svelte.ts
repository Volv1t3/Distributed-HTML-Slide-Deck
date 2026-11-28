import { api, eventsUrl } from "./api";
import {
  applySeatEvent, initialSeatState, openDeckState, selectSlideState, type SeatState,
} from "./seatState";
import type { ClusterView, GatewayEvent, SeatId, SeatView } from "./types";

/** Latest cluster snapshot from whichever seat stream delivered it last. */
export const clusterStore = $state<{ view: ClusterView | null }>({ view: null });

const EVENT_TYPES = ["seat", "cluster", "decks", "deck", "slide", "locks", "access", "denied"] as const;

/** One browser seat: its SSE stream and the state rendered from it. */
export class SeatSession {
  readonly id: SeatId;
  state = $state<SeatState>(initialSeatState("a"));
  connected = $state(false);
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
    this.state = applySeatEvent(this.state, event);
  }

  /** Apply the seat view returned by a login/logout response without waiting for SSE. */
  applySeat(seat: SeatView): void {
    this.handle({ type: "seat", data: seat });
  }

  /** Open a deck: the gateway starts polling it and streams deck, slide and lock events. */
  open(deckId: string | null): void {
    this.state = openDeckState(this.state, deckId);
    void api.watch(this.id, deckId);
  }

  selectSlide(slideId: string): void {
    if (!this.state.openDeckId) return;
    this.state = selectSlideState(this.state, slideId);
    void api.watch(this.id, this.state.openDeckId, slideId);
  }
}
