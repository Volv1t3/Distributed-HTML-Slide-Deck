// The hub's live tiles: exactly one per deck this seat can open, plus "new deck".
// Pure, so the tile set and its captions are unit tested.

import type { DeckList, DraftSummary, Role } from "./types";

export interface HubTile {
  deck_id: string;
  name: string;
  /** Who it belongs to and what this seat may do, in the tile's own words. */
  caption: string;
  kind: "draft" | "owned" | "shared";
  /** The first tile is wide, as on a Metro start screen. */
  wide: boolean;
}

const ACCESS: Record<Role, string> = { OWNER: "yours", EDIT: "can edit", VIEW: "can view" };

export function hubTiles(drafts: DraftSummary[] | null, decks: DeckList | null): HubTile[] {
  const tiles: Omit<HubTile, "wide">[] = [
    ...(drafts ?? []).map((draft) => ({
      deck_id: draft.deck_id, name: draft.name, kind: "draft" as const,
      caption: `draft · ${draft.slide_count} slide${draft.slide_count === 1 ? "" : "s"}`,
    })),
    ...(decks?.owned ?? []).map((deck) => ({
      deck_id: deck.deck_id, name: deck.name, kind: "owned" as const, caption: ACCESS.OWNER,
    })),
    ...(decks?.shared ?? []).map((deck) => ({
      deck_id: deck.deck_id, name: deck.name, kind: "shared" as const,
      caption: `from ${deck.owner.first_name ?? "another account"} · ${ACCESS[deck.effective_access]}`,
    })),
  ];
  return tiles.map((tile, index) => ({ ...tile, wide: index === 0 }));
}
