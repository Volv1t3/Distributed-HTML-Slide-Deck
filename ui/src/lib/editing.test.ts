import { describe, expect, it } from "vitest";
import {
  diffPatch, fromCenti, fromColorInput, moveSlide, newElement, shapeFromForm, shapeToForm, textFromForm, textToForm,
  toCenti, toColorInput,
} from "./editing";
import { describeEdit } from "./messages";
import { applySeatEvent, initialSeatState, openDeckState, pendingCount, selectedElement, selectElementState } from "./seatState";
import type { GatewayEvent, LocksEvent, ShapeConfig, TextConfig } from "./types";

describe("units", () => {
  it("converts pixels and centipixels", () => {
    expect(toCenti(12.345)).toBe(1235);
    expect(fromCenti(1235)).toBe(12.35);
  });

  it("round-trips colour inputs and keeps alpha", () => {
    expect(toColorInput("#1F5BD6FF")).toBe("#1f5bd6");
    expect(fromColorInput("#ff0000", "#00000080")).toBe("#FF000080");
    expect(fromColorInput("#ff0000")).toBe("#FF0000FF");
  });
});

describe("newElement", () => {
  it("centres elements and satisfies the model's shape rules", () => {
    const triangle = newElement("triangle", 1280, 720).configuration as ShapeConfig;
    expect(triangle.sides).toBe(3);
    const circle = newElement("circle", 1280, 720).configuration as ShapeConfig;
    expect(circle.width).toBe(circle.height);
    expect(circle.sides).toBeUndefined();
    const rect = newElement("rectangle", 1280, 720).configuration as ShapeConfig;
    expect(rect.x + rect.width / 2).toBeCloseTo(64000, -2);
    expect(rect.fill).toMatch(/^#[0-9A-F]{8}$/);
    const text = newElement("text_box", 1280, 720).configuration as TextConfig;
    expect(text.generic_fallback).toBe("sans-serif");
    expect(text.color).toMatch(/^#[0-9A-F]{8}$/);
  });
});

describe("forms", () => {
  const shape: ShapeConfig = {
    x: 1000, y: 2000, width: 4000, height: 4000, scale_basis_points: 10000, rotation_centidegrees: 4500,
    fill: "#1F5BD680", border_color: "#000000FF", border_style: "solid", border_thickness: 200,
  };

  it("round-trips a shape through the form without changes", () => {
    expect(diffPatch(shape, shapeFromForm("rectangle", shapeToForm(shape), shape))).toEqual({});
  });

  it("produces a minimal patch and keeps circles round", () => {
    const form = { ...shapeToForm(shape), widthPx: 60, heightPx: 10, rotationDeg: -90, fill: "#ff0000" };
    const edited = shapeFromForm("circle", form, shape);
    expect(diffPatch(shape, edited)).toEqual({
      width: 6000, height: 6000, rotation_centidegrees: 27000, fill: "#FF000080",
    });
  });

  it("round-trips text and patches only edited fields", () => {
    const text: TextConfig = {
      content: "Hi", font_families: ["Archivo"], generic_fallback: "sans-serif", font_size: 2400,
      color: "#14202BFF", x: 0, y: 0, bold: false,
    };
    const form = { ...textToForm(text), content: "Hello", bold: true, fontSizePx: 30 };
    expect(diffPatch(text, textFromForm(form, text))).toEqual({ content: "Hello", bold: true, font_size: 3000 });
    expect(diffPatch(text, textFromForm(textToForm(text), text))).toEqual({});
    expect(diffPatch(text, textFromForm({ ...textToForm(text), align: "center" }, text))).toEqual({ align: "center" });
  });
});

describe("moveSlide", () => {
  it("swaps neighbours and refuses moves off either end", () => {
    expect(moveSlide(["a", "b", "c"], "b", -1)).toEqual(["b", "a", "c"]);
    expect(moveSlide(["a", "b", "c"], "b", 1)).toEqual(["a", "c", "b"]);
    expect(moveSlide(["a", "b"], "a", -1)).toBeNull();
    expect(moveSlide(["a", "b"], "b", 1)).toBeNull();
    expect(moveSlide(["a"], "x", 1)).toBeNull();
  });
});

describe("selection and journal state", () => {
  const sofia = {
    seat_id: "a" as const, signed_in: true,
    user: { user_id: "u1", first_name: "Sofia", last_name: "Vega", email: "sofia@example.test" },
  };
  const element = {
    element_id: "e1", kind: "rectangle" as const, version: 2,
    configuration: { x: 0, y: 0, width: 10, height: 10, scale_basis_points: 10000, rotation_centidegrees: 0,
      fill: "#000000FF", border_color: "#000000FF", border_style: "solid" as const, border_thickness: 0 },
  };
  const slide = (elements = [element], applied = 5): GatewayEvent => ({
    type: "slide",
    data: { deck_id: "d1", slide_id: "s1", deck_version: 1, applied_index: applied,
      slide: { metadata: { slide_id: "s1", background: "#FFFFFFFF" }, elements } },
  });
  const locks = (lock: LocksEvent["locks"], applied = 6): GatewayEvent => ({
    type: "locks", data: { deck_id: "d1", slide_id: "s1", locks: lock, applied_index: applied },
  });
  const base = () => {
    const signedIn = applySeatEvent(initialSeatState("a"), { type: "seat", data: sofia });
    return selectElementState(applySeatEvent(openDeckState(signedIn, "d1"), slide()), "e1");
  };

  it("keeps the selection while this seat holds the lock or no lock is visible yet", () => {
    expect(selectedElement(base())?.version).toBe(2);
    expect(applySeatEvent(base(), locks({})).selectedElementId).toBe("e1");
    const mine = { holder: null, mine: true, fencing_token: 1, lease_epoch: 0 };
    expect(applySeatEvent(base(), locks({ e1: mine })).selectedElementId).toBe("e1");
  });

  it("drops the selection when another session holds the lock or the element is gone", () => {
    const theirs = { holder: null, mine: false, fencing_token: 2, lease_epoch: 0 };
    expect(applySeatEvent(base(), locks({ e1: theirs })).selectedElementId).toBeNull();
    expect(applySeatEvent(base(), slide([], 7)).selectedElementId).toBeNull();
  });

  it("counts unsettled journal intentions for the open deck only", () => {
    const summary = (lifecycle: string) => ({
      request_id: lifecycle, operation: "update_element", lifecycle, status: null, reason: null,
      element_id: "e1", slide_id: null,
    });
    const journal = (deckId: string): GatewayEvent => ({
      type: "journal",
      data: { deck_id: deckId, gate: { suspended: false, requires_explicit_reconciliation: false, last_observed_access: "OWNER" },
        intentions: ["PENDING_SYNC", "IN_FLIGHT", "COMMITTED"].map(summary) as never },
    });
    expect(pendingCount(applySeatEvent(base(), journal("d1")))).toBe(2);
    expect(applySeatEvent(base(), journal("other")).journal).toBeNull();
  });
});

describe("describeEdit", () => {
  it("names the lock holder and explains invalid values", () => {
    expect(describeEdit({ status: "LOCKED", result: { value: { holder: { first_name: "Sofia" } } } }))
      .toBe("Sofia is editing this element.");
    expect(describeEdit({ status: "LOCKED", result: { value: { holder: null } } })).toBe("Another client is editing this element.");
    expect(describeEdit({ status: "INVALID_ELEMENT", detail: "squares require equal width" }))
      .toBe("That value isn't allowed: squares require equal width");
    expect(describeEdit({ status: "VERSION_CONFLICT" })).toMatch(/saved this element first/);
  });
});
