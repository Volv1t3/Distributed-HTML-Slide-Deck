import { describe, expect, it } from "vitest";
import { diffPatch, parseFontFamilies, textFromForm, textToForm } from "./editing";
import { applySeatEvent, initialSeatState, openDeckState } from "./seatState";
import type { DeckView, TextConfig } from "./types";

describe("font families", () => {
  it("parses a comma list, stripping quotes and blanks, within model bounds", () => {
    expect(parseFontFamilies(` Inter, "Helvetica Neue" ,, 'Fira Code'`)).toEqual(["Inter", "Helvetica Neue", "Fira Code"]);
    expect(parseFontFamilies("")).toEqual([]);
    expect(parseFontFamilies(Array.from({ length: 20 }, (_, i) => `F${i}`).join(","))).toHaveLength(16);
    expect(parseFontFamilies("x".repeat(200))[0]).toHaveLength(120);
  });

  it("patches font families and fallback only when they change", () => {
    const text: TextConfig = {
      content: "Hi", font_families: ["Archivo", "Helvetica Neue"], generic_fallback: "sans-serif",
      font_size: 2400, color: "#14202BFF", x: 0, y: 0,
    };
    expect(diffPatch(text, textFromForm(textToForm(text), text))).toEqual({});
    const form = { ...textToForm(text), fontFamilies: "Georgia", genericFallback: "serif" as const };
    expect(diffPatch(text, textFromForm(form, text))).toEqual({ font_families: ["Georgia"], generic_fallback: "serif" });
  });
});

describe("offline deck without a local copy", () => {
  const sofia = { seat_id: "a" as const, signed_in: true, online: false,
    user: { user_id: "u", first_name: "Sofia", last_name: "Vega", email: "sofia@example.test" } };
  const deck: DeckView = {
    deck_id: "d1", name: "D", width_px: 1280, height_px: 720,
    owner: { user_id: "u", first_name: "Sofia", last_name: "Vega" }, slide_ids: [], deck_version: 1,
    deck_settings_version: 0, effective_access: "OWNER", access_version: 0, applied_index: 3,
  };

  it("marks only the open deck unavailable and clears once it loads", () => {
    const opened = openDeckState(applySeatEvent(initialSeatState("a"), { type: "seat", data: sofia }), "d1");
    expect(applySeatEvent(opened, { type: "unavailable", data: { deck_id: "other" } }).unavailable).toBe(false);
    const missing = applySeatEvent(opened, { type: "unavailable", data: { deck_id: "d1" } });
    expect(missing.unavailable).toBe(true);
    expect(applySeatEvent(missing, { type: "deck", data: deck }).unavailable).toBe(false);
    expect(openDeckState(missing, "d2").unavailable).toBe(false);
  });
});
