import { describe, expect, it } from "vitest";
import { controlsFor } from "./roles";
import { applySeatEvent, currentSlideId, initialSeatState, openDeckState, selectSlideState, type SeatState } from "./seatState";
import type { DeckView, GatewayEvent, LocksEvent, SlideEvent } from "./types";

const sofia = {
  seat_id: "a" as const, signed_in: true,
  user: { user_id: "11111111-1111-4111-8111-111111111111", first_name: "Sofia", last_name: "Vega", email: "sofia@example.test" },
};

function deckView(applied: number, overrides: Partial<DeckView> = {}): DeckView {
  return {
    deck_id: "d1", name: "Deck", width_px: 1280, height_px: 720,
    owner: { user_id: sofia.user.user_id, first_name: "Sofia", last_name: "Vega" },
    slide_ids: ["s1", "s2"], deck_version: 1, deck_settings_version: 0,
    effective_access: "EDIT", access_version: 1, applied_index: applied, ...overrides,
  };
}
const slideEvent = (applied: number, slideId = "s1", deckId = "d1"): SlideEvent => ({
  deck_id: deckId, slide_id: slideId, deck_version: 1, applied_index: applied,
  slide: { metadata: { slide_id: slideId, background: "#FFFFFFFF" }, elements: [] },
});
const locksEvent = (applied: number): LocksEvent => ({ deck_id: "d1", slide_id: "s1", locks: {}, applied_index: applied });

function opened(): SeatState {
  const signedIn = applySeatEvent(initialSeatState("a"), { type: "seat", data: sofia });
  return openDeckState(signedIn, "d1");
}

function apply(state: SeatState, ...events: GatewayEvent[]): SeatState {
  return events.reduce(applySeatEvent, state);
}

describe("deck content events", () => {
  it("applies deck, slide and lock events for the open deck", () => {
    const state = apply(opened(),
      { type: "deck", data: deckView(10) },
      { type: "slide", data: slideEvent(11) },
      { type: "locks", data: locksEvent(12) });
    expect(state.deck?.applied_index).toBe(10);
    expect(state.slide?.slide_id).toBe("s1");
    expect(state.locks?.applied_index).toBe(12);
  });

  it("drops reads older than what is shown", () => {
    const state = apply(opened(), { type: "deck", data: deckView(10) }, { type: "slide", data: slideEvent(11) });
    expect(apply(state, { type: "deck", data: deckView(9, { name: "Old" }) })).toBe(state);
    expect(apply(state, { type: "slide", data: slideEvent(5, "s2") })).toBe(state);
    expect(apply(state, { type: "deck", data: deckView(13, { name: "New" }) }).deck?.name).toBe("New");
  });

  it("ignores events for a deck that is no longer open", () => {
    const state = opened();
    expect(apply(state, { type: "slide", data: slideEvent(3, "s1", "other") })).toBe(state);
    expect(apply(state, { type: "deck", data: deckView(3, { deck_id: "other" }) })).toBe(state);
  });

  it("adopts the gateway's watched deck after a page reload", () => {
    const signedIn = applySeatEvent(initialSeatState("a"), { type: "seat", data: sofia });
    const adopted = apply(signedIn, { type: "deck", data: deckView(4) });
    expect(adopted.openDeckId).toBe("d1");
    expect(adopted.deck?.name).toBe("Deck");
  });

  it("records a role change and keeps rendering", () => {
    const state = apply(opened(), { type: "deck", data: deckView(10) }, {
      type: "access", data: { deck_id: "d1", effective_access: "VIEW", previous_access: "EDIT", access_version: 2 },
    }, { type: "deck", data: deckView(11, { effective_access: "VIEW", access_version: 2 }) });
    expect(state.accessChange?.previous_access).toBe("EDIT");
    expect(state.deck?.effective_access).toBe("VIEW");
    expect(controlsFor(state.deck?.effective_access).canEdit).toBe(false);
  });

  it("hides content when access is denied and remembers which deck was removed", () => {
    const state = apply(opened(), { type: "deck", data: deckView(10, { name: "Shared plan" }) },
      { type: "slide", data: slideEvent(11) }, { type: "denied", data: { deck_id: "d1", status: "ACCESS_DENIED" } });
    expect(state.openDeckId).toBeNull();
    expect(state.deck).toBeNull();
    expect(state.slide).toBeNull();
    expect(state.removed).toMatchObject({ deck_id: "d1", name: "Shared plan" });
    // A late deck event must not resurrect it.
    expect(apply(state, { type: "deck", data: deckView(12) }).openDeckId).toBeNull();
  });

  it("follows the gateway's slide choice and the user's selection", () => {
    let state = selectSlideState(opened(), "s2");
    expect(currentSlideId(state)).toBe("s2");
    state = apply(state, { type: "slide", data: slideEvent(4, "s1") }); // s2 was deleted; gateway fell back
    expect(currentSlideId(state)).toBe("s1");
  });

  it("opening another deck forgets the previous deck's content", () => {
    const state = openDeckState(apply(opened(), { type: "deck", data: deckView(10) }), "d2");
    expect(state).toMatchObject({ openDeckId: "d2", deck: null, slide: null, locks: null, removed: null });
  });
});

describe("controlsFor", () => {
  it("maps roles to the controls the UI offers", () => {
    expect(controlsFor("OWNER")).toEqual({ canEdit: true, canManageSharing: true });
    expect(controlsFor("EDIT")).toEqual({ canEdit: true, canManageSharing: false });
    expect(controlsFor("VIEW")).toEqual({ canEdit: false, canManageSharing: false });
    expect(controlsFor(null)).toEqual({ canEdit: false, canManageSharing: false });
  });
});
