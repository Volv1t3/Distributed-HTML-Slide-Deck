import { describe, expect, it } from "vitest";
import { hubTiles } from "./hub";
import type { DeckList, DeckSummary } from "./types";

const summary = (deck_id: string, name: string, effective_access: DeckSummary["effective_access"], owner = "Sofia"): DeckSummary => ({
  deck_id, name, effective_access, access_version: 0, deck_version: 1,
  owner: { user_id: "u", first_name: owner, last_name: "Vega" },
});
const list = (owned: DeckSummary[], shared: DeckSummary[]): DeckList =>
  ({ status: "OK", applied_index: 1, truncated: false, owned, shared });

describe("hubTiles", () => {
  it("makes exactly one tile per deck, drafts first, and only the first is wide", () => {
    const tiles = hubTiles(
      [{ deck_id: "d", name: "Idea", slide_count: 1 }],
      list([summary("o", "Mine", "OWNER")], [summary("s", "Theirs", "EDIT"), summary("v", "Read", "VIEW", "Santiago")]),
    );
    expect(tiles.map((t) => t.deck_id)).toEqual(["d", "o", "s", "v"]);
    expect(tiles.map((t) => t.wide)).toEqual([true, false, false, false]);
    expect(new Set(tiles.map((t) => t.deck_id)).size).toBe(tiles.length);
  });

  it("captions say whose deck it is and what this seat may do", () => {
    const tiles = hubTiles(
      [{ deck_id: "d", name: "Idea", slide_count: 2 }],
      list([summary("o", "Mine", "OWNER")], [summary("s", "Theirs", "EDIT"), summary("v", "Read", "VIEW", "Santiago")]),
    );
    expect(tiles.map((t) => t.caption)).toEqual(["draft · 2 slides", "yours", "from Sofia · can edit", "from Santiago · can view"]);
    expect(hubTiles([{ deck_id: "d", name: "One", slide_count: 1 }], null)[0].caption).toBe("draft · 1 slide");
  });

  it("is empty before anything loads", () => {
    expect(hubTiles(null, null)).toEqual([]);
  });
});
