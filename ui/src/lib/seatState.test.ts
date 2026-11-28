import { describe, expect, it } from "vitest";
import { accountTone, DEMO_ACCOUNTS } from "./accounts";
import { describeStatus } from "./messages";
import { allDecks, applySeatEvent, initialSeatState, openDeck, ownerName } from "./seatState";
import type { DeckList, DeckSummary, SeatView } from "./types";

const sofia: SeatView = {
  seat_id: "a",
  signed_in: true,
  user: { user_id: "11111111-1111-4111-8111-111111111111", first_name: "Sofia", last_name: "Vega", email: "sofia@example.test" },
};
const santiago: SeatView = {
  seat_id: "a",
  signed_in: true,
  user: { user_id: "44444444-4444-4444-8444-444444444444", first_name: "Santiago", last_name: "Ortega", email: "santiago@example.test" },
};
const signedOut: SeatView = { seat_id: "a", signed_in: false, user: null };

function deck(id: string, role: DeckSummary["effective_access"], name = id): DeckSummary {
  return {
    deck_id: id, name, effective_access: role, access_version: 0, deck_version: 1,
    owner: { user_id: sofia.user!.user_id, first_name: "Sofia", last_name: "Vega" },
  };
}

function list(applied: number, owned: DeckSummary[], shared: DeckSummary[] = []): DeckList {
  return { status: "OK", applied_index: applied, truncated: false, owned, shared };
}

describe("applySeatEvent", () => {
  it("signs in and keeps decks only for the same account", () => {
    let state = applySeatEvent(initialSeatState("a"), { type: "seat", data: sofia });
    state = applySeatEvent(state, { type: "decks", data: list(5, [deck("d1", "OWNER")]) });
    state = { ...state, openDeckId: "d1" };

    const again = applySeatEvent(state, { type: "seat", data: sofia });
    expect(again.decks?.owned).toHaveLength(1);
    expect(again.openDeckId).toBe("d1");

    const switched = applySeatEvent(state, { type: "seat", data: santiago });
    expect(switched.decks).toBeNull();
    expect(switched.openDeckId).toBeNull();
  });

  it("clears everything on sign-out and carries the reason as a notice", () => {
    let state = applySeatEvent(initialSeatState("a"), { type: "seat", data: sofia });
    state = applySeatEvent(state, { type: "decks", data: list(5, [deck("d1", "OWNER")]) });
    const expired = applySeatEvent(state, { type: "seat", data: { ...signedOut, reason: "REAUTH_REQUIRED" } });
    expect(expired).toEqual({
      ...initialSeatState("a"), seat: { ...signedOut, reason: "REAUTH_REQUIRED" }, notice: "REAUTH_REQUIRED",
    });
  });

  it("ignores a deck list for a signed-out seat and stale reads", () => {
    const out = initialSeatState("a");
    expect(applySeatEvent(out, { type: "decks", data: list(5, [deck("d1", "OWNER")]) })).toBe(out);

    let state = applySeatEvent(out, { type: "seat", data: sofia });
    state = applySeatEvent(state, { type: "decks", data: list(9, [deck("new", "OWNER")]) });
    const stale = applySeatEvent(state, { type: "decks", data: list(4, []) });
    expect(stale).toBe(state);
  });

  it("closes the open deck when it disappears from the list (revocation)", () => {
    let state = applySeatEvent(initialSeatState("b"), { type: "seat", data: { ...santiago, seat_id: "b" } });
    state = applySeatEvent(state, { type: "decks", data: list(5, [], [deck("shared", "EDIT")]) });
    state = { ...state, openDeckId: "shared" };
    expect(openDeck(state)?.effective_access).toBe("EDIT");

    const downgraded = applySeatEvent(state, { type: "decks", data: list(6, [], [deck("shared", "VIEW")]) });
    expect(openDeck(downgraded)?.effective_access).toBe("VIEW");

    const revoked = applySeatEvent(downgraded, { type: "decks", data: list(7, [], []) });
    expect(revoked.openDeckId).toBeNull();
    expect(openDeck(revoked)).toBeNull();
    expect(revoked.removed).toEqual({ deck_id: "shared", name: "shared" });
  });

  it("ignores event types it does not own", () => {
    const state = initialSeatState("a");
    expect(applySeatEvent(state, { type: "cluster", data: { status: "OK", replicas: [], leader: null, chaos_enabled: false } })).toBe(state);
  });
});

describe("helpers", () => {
  it("lists owned before shared and names owners", () => {
    const decks = list(1, [deck("o", "OWNER")], [deck("s", "VIEW")]);
    expect(allDecks(decks).map((d) => d.deck_id)).toEqual(["o", "s"]);
    expect(allDecks(null)).toEqual([]);
    expect(ownerName(deck("s", "VIEW"))).toBe("Sofia Vega");
    expect(ownerName({ ...deck("x", "VIEW"), owner: { user_id: "u", first_name: null, last_name: null } })).toBe("Another account");
  });

  it("maps account emails to their identity colour", () => {
    expect(DEMO_ACCOUNTS.map((account) => account.firstName)).toEqual(["Santiago", "Sofia"]);
    expect(accountTone(" Sofia@Example.test")).toBe("sofia");
    expect(accountTone("santiago@example.test")).toBe("santiago");
    expect(accountTone("mateo@example.test")).toBe("neutral");
    expect(accountTone(null)).toBe("neutral");
  });

  it("describes known statuses in plain words and names unknown ones", () => {
    expect(describeStatus("SEAT_ACCOUNT_IN_USE")).toMatch(/other seat/);
    expect(describeStatus("CLUSTER_NOT_RUNNING")).toMatch(/cluster.py up/);
    expect(describeStatus("SOMETHING_NEW")).toBe("The cluster answered SOMETHING_NEW.");
  });
});
