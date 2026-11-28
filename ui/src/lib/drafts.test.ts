import { describe, expect, it } from "vitest";
import { applySeatEvent, initialSeatState, isOpenDraft, openDeckState } from "./seatState";
import type { DeckList, DeckView } from "./types";

const sofia = { seat_id: "a" as const, signed_in: true, online: false,
  user: { user_id: "u", first_name: "Sofia", last_name: "Vega", email: "sofia@example.test" } };
const draftView: DeckView = {
  deck_id: "draft-1", name: "Idea", width_px: 1280, height_px: 720,
  owner: { user_id: "u", first_name: "Sofia", last_name: "Vega" }, slide_ids: ["s"], deck_version: 0,
  deck_settings_version: 0, effective_access: "OWNER", access_version: 0, applied_index: 1_000, draft: true,
};
const emptyList: DeckList = { status: "OK", applied_index: 50, truncated: false, owned: [], shared: [] };

describe("local drafts", () => {
  const signedIn = () => applySeatEvent(initialSeatState("a"), { type: "seat", data: sofia });

  it("lists drafts and recognises an open draft", () => {
    let state = applySeatEvent(signedIn(), { type: "drafts", data: { drafts: [{ deck_id: "draft-1", name: "Idea", slide_count: 1 }] } });
    expect(state.drafts).toHaveLength(1);
    state = openDeckState(state, "draft-1");
    expect(isOpenDraft(state)).toBe(true);
    expect(isOpenDraft(openDeckState(state, "other"))).toBe(false);
  });

  it("keeps an open draft open when the cluster's deck list does not contain it", () => {
    let state = openDeckState(signedIn(), "draft-1");
    state = applySeatEvent(state, { type: "deck", data: draftView });
    state = applySeatEvent(state, { type: "decks", data: emptyList });
    expect(state.openDeckId).toBe("draft-1");
    expect(state.removed).toBeNull();
  });

  it("after publishing, the same deck reads from the cluster and keeps the pane open", () => {
    let state = applySeatEvent(openDeckState(signedIn(), "draft-1"), { type: "deck", data: draftView });
    state = applySeatEvent(state, { type: "drafts", data: { drafts: [] } });
    const owned = { ...emptyList, applied_index: 60, owned: [{ deck_id: "draft-1", name: "Idea", effective_access: "OWNER" as const,
      access_version: 0, deck_version: 1, owner: draftView.owner }] };
    state = applySeatEvent(state, { type: "decks", data: owned });
    expect(state.openDeckId).toBe("draft-1");
    // The leader's view has a lower applied index than the draft's local revision; it must still win.
    state = applySeatEvent(state, { type: "deck", data: { ...draftView, draft: undefined, applied_index: 61, deck_version: 1 } });
    expect(state.deck?.draft).toBeUndefined();
    expect(state.slide).toBeNull();
    // The cluster's slide, at a lower index than the draft's last revision, is then accepted.
    state = applySeatEvent(state, { type: "slide", data: { deck_id: "draft-1", slide_id: "s", deck_version: 1,
      applied_index: 61, slide: { metadata: { slide_id: "s", background: "#FFFFFFFF" }, elements: [] } } });
    expect(state.slide?.applied_index).toBe(61);
  });

  it("ignores drafts for a signed-out seat", () => {
    const out = initialSeatState("a");
    expect(applySeatEvent(out, { type: "drafts", data: { drafts: [] } })).toBe(out);
  });
});
