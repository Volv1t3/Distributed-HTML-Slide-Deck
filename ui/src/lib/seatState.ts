import type { DeckList, DeckSummary, GatewayEvent, SeatId, SeatView } from "./types";

/** Everything one seat pane renders, built only from gateway events and responses. */
export interface SeatState {
  seat: SeatView;
  decks: DeckList | null;
  openDeckId: string | null;
  /** Set when the gateway signed the seat out because the cluster rejected its session. */
  notice: string | null;
}

export function initialSeatState(seatId: SeatId): SeatState {
  return { seat: { seat_id: seatId, signed_in: false, user: null }, decks: null, openDeckId: null, notice: null };
}

/** Apply one SSE event. Pure, so it can be unit tested without a browser. */
export function applySeatEvent(state: SeatState, event: GatewayEvent): SeatState {
  switch (event.type) {
    case "seat": {
      const seat = event.data;
      if (!seat.signed_in) {
        return { seat, decks: null, openDeckId: null, notice: seat.reason ?? null };
      }
      const sameUser = state.seat.user?.user_id === seat.user?.user_id;
      return {
        seat,
        decks: sameUser ? state.decks : null,
        openDeckId: sameUser ? state.openDeckId : null,
        notice: null,
      };
    }
    case "decks": {
      if (!state.seat.signed_in) return state; // a late list for a seat that already signed out
      if (state.decks && event.data.applied_index < state.decks.applied_index) return state; // stale read
      const stillVisible = allDecks(event.data).some((deck) => deck.deck_id === state.openDeckId);
      return { ...state, decks: event.data, openDeckId: stillVisible ? state.openDeckId : null };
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

export function ownerName(deck: DeckSummary): string {
  const { first_name, last_name } = deck.owner;
  return [first_name, last_name].filter(Boolean).join(" ") || "Another account";
}
