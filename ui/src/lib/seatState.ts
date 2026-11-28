import type {
  AccessEvent, DeckList, DeckSummary, DeckView, GatewayEvent, LocksEvent, SeatId, SeatView, SlideEvent,
} from "./types";

/** A deck this seat could see a moment ago and no longer can. */
export interface RemovedDeck {
  deck_id: string;
  name: string;
}

/** Everything one seat pane renders, built only from gateway events and responses. */
export interface SeatState {
  seat: SeatView;
  decks: DeckList | null;
  openDeckId: string | null;
  /** The slide the user chose; null means the gateway's default (first slide). */
  viewSlideId: string | null;
  deck: DeckView | null;
  slide: SlideEvent | null;
  locks: LocksEvent | null;
  /** The last role change on the open deck, shown until another deck opens. */
  accessChange: AccessEvent | null;
  removed: RemovedDeck | null;
  /** Set when the gateway signed the seat out because the cluster rejected its session. */
  notice: string | null;
}

const EMPTY_DECK = { deck: null, slide: null, locks: null, accessChange: null } as const;

export function initialSeatState(seatId: SeatId): SeatState {
  return {
    seat: { seat_id: seatId, signed_in: false, user: null },
    decks: null, openDeckId: null, viewSlideId: null, ...EMPTY_DECK, removed: null, notice: null,
  };
}

/** Open a deck (or close with null): forget the previous deck's content. */
export function openDeckState(state: SeatState, deckId: string | null): SeatState {
  return { ...state, openDeckId: deckId, viewSlideId: null, ...EMPTY_DECK, removed: null };
}

export function selectSlideState(state: SeatState, slideId: string): SeatState {
  return { ...state, viewSlideId: slideId };
}

/** Close the open deck as removed. `known` is the state whose deck list still names it. */
function removeOpenDeck(state: SeatState, known: SeatState = state): SeatState {
  const name = known.deck?.name ?? allDecks(known.decks).find((d) => d.deck_id === known.openDeckId)?.name;
  const removed = state.openDeckId ? { deck_id: state.openDeckId, name: name ?? "This deck" } : state.removed;
  return { ...state, openDeckId: null, viewSlideId: null, ...EMPTY_DECK, removed };
}

/** Is `incoming` an older read than what is already shown? */
function stale(current: { applied_index: number } | null, incoming: { applied_index: number }): boolean {
  return current !== null && incoming.applied_index < current.applied_index;
}

/** Apply one SSE event. Pure, so it can be unit tested without a browser. */
export function applySeatEvent(state: SeatState, event: GatewayEvent): SeatState {
  switch (event.type) {
    case "seat": {
      const seat = event.data;
      if (!seat.signed_in) {
        return { ...initialSeatState(seat.seat_id), seat, notice: seat.reason ?? null };
      }
      if (state.seat.user?.user_id === seat.user?.user_id) return { ...state, seat, notice: null };
      return { ...initialSeatState(seat.seat_id), seat };
    }
    case "decks": {
      if (!state.seat.signed_in) return state; // a late list for a seat that already signed out
      if (stale(state.decks, event.data)) return state;
      const next = { ...state, decks: event.data };
      const stillVisible = allDecks(event.data).some((deck) => deck.deck_id === state.openDeckId);
      return state.openDeckId && !stillVisible ? removeOpenDeck(next, state) : next;
    }
    case "deck": {
      if (!state.seat.signed_in) return state;
      // After a page reload the gateway still watches the last deck: adopt it.
      const adopted = state.openDeckId === null && state.removed === null
        ? { ...state, openDeckId: event.data.deck_id }
        : state;
      if (event.data.deck_id !== adopted.openDeckId || stale(adopted.deck, event.data)) return state;
      return { ...adopted, deck: event.data };
    }
    case "slide": {
      if (event.data.deck_id !== state.openDeckId || stale(state.slide, event.data)) return state;
      return { ...state, slide: event.data };
    }
    case "locks": {
      if (event.data.deck_id !== state.openDeckId || stale(state.locks, event.data)) return state;
      return { ...state, locks: event.data };
    }
    case "access": {
      if (event.data.deck_id !== state.openDeckId) return state;
      return { ...state, accessChange: event.data };
    }
    case "denied": {
      if (event.data.deck_id !== state.openDeckId) return state;
      return removeOpenDeck(state);
    }
    default:
      return state;
  }
}

export function allDecks(list: DeckList | null): DeckSummary[] {
  return list ? [...list.owned, ...list.shared] : [];
}

export function openDeck(state: SeatState): DeckSummary | null {
  return allDecks(state.decks).find((deck) => deck.deck_id === state.openDeckId) ?? null;
}

export function ownerName(deck: { owner: DeckSummary["owner"] }): string {
  const { first_name, last_name } = deck.owner;
  return [first_name, last_name].filter(Boolean).join(" ") || "Another account";
}

/** The slide the pane is showing: the slide event's, which follows the gateway's fallback. */
export function currentSlideId(state: SeatState): string | null {
  return state.slide?.slide_id ?? state.viewSlideId;
}
