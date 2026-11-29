import { projectedSlideIds } from "./pending";
import type {
  AccessEvent, DeckList, DeckSummary, DeckView, DraftSummary, GatewayEvent, JournalView, LocksEvent, SeatId, SeatView,
  SlideElement, SlideEvent,
} from "./types";

/** A deck this seat could see a moment ago and no longer can. */
export interface RemovedDeck {
  deck_id: string;
  name: string;
  /** Unsent or denied edits this seat kept when access was lost. */
  preserved?: number;
}

/** Everything one seat pane renders, built only from gateway events and responses. */
export interface SeatState {
  seat: SeatView;
  decks: DeckList | null;
  /** This account's unpublished local drafts on this seat. */
  drafts: DraftSummary[] | null;
  openDeckId: string | null;
  /** The slide the user chose; null means the gateway's default (first slide). */
  viewSlideId: string | null;
  deck: DeckView | null;
  slide: SlideEvent | null;
  locks: LocksEvent | null;
  /** The last role change on the open deck, shown until another deck opens. */
  accessChange: AccessEvent | null;
  removed: RemovedDeck | null;
  /** The open deck's journal: this seat's intentions and its permission gate. */
  journal: JournalView | null;
  /** Set when this seat is offline and the open deck has no local copy. */
  unavailable: boolean;
  /** The element this seat is editing; only set while this seat holds its lock. */
  selectedElementId: string | null;
  /** Set when the gateway signed the seat out because the cluster rejected its session. */
  notice: string | null;
}

const EMPTY_DECK = {
  deck: null, slide: null, locks: null, accessChange: null, journal: null, selectedElementId: null,
  unavailable: false,
} as const;

export function initialSeatState(seatId: SeatId): SeatState {
  return {
    seat: { seat_id: seatId, signed_in: false, user: null },
    decks: null, drafts: null, openDeckId: null, viewSlideId: null, ...EMPTY_DECK, removed: null, notice: null,
  };
}

/** Open a deck (or close with null): forget the previous deck's content. */
export function openDeckState(state: SeatState, deckId: string | null): SeatState {
  return { ...state, openDeckId: deckId, viewSlideId: null, ...EMPTY_DECK, removed: null };
}

export function selectSlideState(state: SeatState, slideId: string): SeatState {
  return { ...state, viewSlideId: slideId, selectedElementId: null };
}

export function selectElementState(state: SeatState, elementId: string | null): SeatState {
  return { ...state, selectedElementId: elementId };
}

/** Keep a selection only while the element still exists on the shown slide. */
function keepSelection(state: SeatState): SeatState {
  const id = state.selectedElementId;
  if (id === null) return state;
  const exists = state.slide?.slide?.elements.some((element) => element.element_id === id) ?? false;
  return exists ? state : { ...state, selectedElementId: null };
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
      // A draft is not in the cluster's list; it stays open until published or deleted.
      const stillVisible = allDecks(event.data).some((deck) => deck.deck_id === state.openDeckId)
        || isOpenDraft(state);
      return state.openDeckId && !stillVisible ? removeOpenDeck(next, state) : next;
    }
    case "deck": {
      if (!state.seat.signed_in) return state;
      // After a page reload the gateway still watches the last deck: adopt it.
      const adopted = state.openDeckId === null && state.removed === null
        ? { ...state, openDeckId: event.data.deck_id }
        : state;
      if (event.data.deck_id !== adopted.openDeckId) return state;
      // A draft's local revisions and the cluster's commit indexes are separate sequences:
      // when a deck changes between draft and published, accept it and reset its views.
      const crossed = adopted.deck !== null && !!adopted.deck.draft !== !!event.data.draft;
      if (crossed) return { ...adopted, deck: event.data, slide: null, locks: null, unavailable: false };
      if (stale(adopted.deck, event.data)) return state;
      return { ...adopted, deck: event.data, unavailable: false };
    }
    case "slide": {
      if (event.data.deck_id !== state.openDeckId || stale(state.slide, event.data)) return state;
      return keepSelection({ ...state, slide: event.data });
    }
    case "locks": {
      if (event.data.deck_id !== state.openDeckId || stale(state.locks, event.data)) return state;
      const next = { ...state, locks: event.data };
      const id = state.selectedElementId;
      // Editing ends when another session holds the lock. A read with no lock may predate
      // this seat's own acquire, so it does not end editing; a later save reports expiry.
      const lock = id === null ? undefined : event.data.locks[id];
      return lock && !lock.mine ? { ...next, selectedElementId: null } : next;
    }
    case "drafts": {
      if (!state.seat.signed_in) return state;
      return { ...state, drafts: event.data.drafts };
    }
    case "unavailable": {
      return event.data.deck_id === state.openDeckId ? { ...state, unavailable: true } : state;
    }
    case "journal": {
      if (event.data.deck_id !== state.openDeckId) return state;
      return { ...state, journal: event.data };
    }
    case "access": {
      if (event.data.deck_id !== state.openDeckId) return state;
      return { ...state, accessChange: event.data };
    }
    case "denied": {
      if (event.data.deck_id !== state.openDeckId) return state;
      const removed = removeOpenDeck(state);
      const kept = event.data.journal;
      const preserved = kept
        ? kept.intentions.filter((i) => i.lifecycle === "PENDING_SYNC").length + (kept.denied?.length ?? 0)
        : 0;
      return removed.removed ? { ...removed, removed: { ...removed.removed, preserved } } : removed;
    }
    default:
      return state;
  }
}

/** True while the open deck is an unpublished local draft. */
export function isOpenDraft(state: SeatState): boolean {
  if (state.openDeckId === null) return false;
  return state.deck?.draft === true || (state.drafts ?? []).some((draft) => draft.deck_id === state.openDeckId);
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

export function selectedElement(state: SeatState): SlideElement | null {
  return state.slide?.slide?.elements.find((element) => element.element_id === state.selectedElementId) ?? null;
}

/** Intentions not yet settled by the cluster. */
export function pendingCount(state: SeatState): number {
  return state.journal?.intentions.filter((i) => i.lifecycle === "PENDING_SYNC" || i.lifecycle === "IN_FLIGHT").length ?? 0;
}

/** The slide the pane is showing: the slide event's, which follows the gateway's fallback. */
export function currentSlideId(state: SeatState): string | null {
  if (state.deck) {
    const ids = projectedSlideIds(state.deck, state.journal);
    const local = state.viewSlideId;
    if (local && ids.includes(local) && (state.journal?.intentions ?? [])
        .some(i => i.operation === "create_slide" && i.slide_id === local &&
          ["PENDING_SYNC", "IN_FLIGHT", "COMMITTED"].includes(i.lifecycle))) return local;
    const current = state.slide?.slide_id ?? local;
    return current && ids.includes(current) ? current : ids[0] ?? null;
  }
  return state.slide?.slide_id ?? state.viewSlideId;
}


/** Render a queued slide locally; cached gateway fallback must not replace it. */
export function visibleSlide(state: SeatState): SlideEvent | null {
  const id = currentSlideId(state);
  if (state.slide?.slide_id === id) return state.slide;
  if (!state.deck || !id) return null;
  const created = (state.journal?.intentions ?? [])
    .find(i => i.operation === "create_slide" && i.slide_id === id && i.slide &&
      ["PENDING_SYNC", "IN_FLIGHT", "COMMITTED"].includes(i.lifecycle));
  return created?.slide ? {deck_id: state.deck.deck_id, slide_id: id, slide: created.slide,
    deck_version: state.deck.deck_version, applied_index: state.deck.applied_index} : null;
}
