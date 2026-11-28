import { describe, expect, it } from "vitest";
import { expectedVersion, overlayElements, unsettled } from "./pending";
import type { IntentionSummary, JournalView, Lifecycle, SlideElement } from "./types";

const rect = (id: string, x = 0, version = 1): SlideElement => ({
  element_id: id, kind: "rectangle", version,
  configuration: { x, y: 0, width: 10, height: 10, scale_basis_points: 10000, rotation_centidegrees: 0,
    fill: "#000000FF", border_color: "#000000FF", border_style: "solid", border_thickness: 0 },
});

function intention(lifecycle: Lifecycle, operation: string, extra: Partial<IntentionSummary> = {}): IntentionSummary {
  return { request_id: `${operation}-${Math.random()}`, operation, lifecycle, status: null, reason: null,
    element_id: null, slide_id: null, ...extra };
}

const journal = (...intentions: IntentionSummary[]): JournalView => ({
  deck_id: "d", gate: { suspended: false, requires_explicit_reconciliation: false, last_observed_access: "OWNER" },
  intentions,
});

describe("overlayElements", () => {
  it("returns committed elements unchanged when nothing is queued", () => {
    const overlay = overlayElements([rect("a")], "s1", journal(intention("COMMITTED", "update_element", {
      element_id: "a", patch: { x: 99 } })));
    expect(overlay).toEqual([{ element: rect("a"), pending: null }]);
  });

  it("applies queued creates (on this slide only), updates in order, and deletes", () => {
    const overlay = overlayElements([rect("a"), rect("b")], "s1", journal(
      intention("PENDING_SYNC", "create_element", { element_id: "new", slide_id: "s1", element: rect("new", 50) }),
      intention("PENDING_SYNC", "create_element", { element_id: "elsewhere", slide_id: "s2", element: rect("elsewhere") }),
      intention("PENDING_SYNC", "update_element", { element_id: "a", patch: { x: 10 } }),
      intention("IN_FLIGHT", "update_element", { element_id: "a", patch: { x: 20, y: 5 } }),
      intention("PENDING_SYNC", "delete_element", { element_id: "b" }),
      intention("PENDING_SYNC", "update_element", { element_id: "new", patch: { x: 70 } }),
    ));
    const byId = Object.fromEntries(overlay.map((item) => [item.element.element_id, item]));
    expect(Object.keys(byId)).toEqual(["a", "b", "new"]);
    expect(byId.a.pending).toBe("update");
    expect(byId.a.element.configuration).toMatchObject({ x: 20, y: 5 });
    expect(byId.a.element.version).toBe(1);
    expect(byId.b.pending).toBe("delete");
    expect(byId.new).toMatchObject({ pending: "create" });
    expect(byId.new.element.configuration.x).toBe(70);
  });

  it("does not duplicate an element once its create is visible in committed state", () => {
    const overlay = overlayElements([rect("new")], "s1", journal(
      intention("IN_FLIGHT", "create_element", { element_id: "new", slide_id: "s1", element: rect("new") })));
    expect(overlay).toHaveLength(1);
  });
});

describe("expectedVersion", () => {
  it("chains consecutive queued updates for one element", () => {
    const queue = journal(
      intention("PENDING_SYNC", "update_element", { element_id: "a" }),
      intention("PENDING_SYNC", "update_element", { element_id: "a" }),
      intention("PENDING_SYNC", "update_element", { element_id: "other" }),
    );
    expect(expectedVersion("a", 3, queue)).toBe(5);
    expect(expectedVersion("other", 1, queue)).toBe(2);
    expect(expectedVersion("a", 3, null)).toBe(3);
  });

  it("uses a just-committed version that the slide read has not shown yet", () => {
    const done = journal(intention("COMMITTED", "update_element", { element_id: "a", element_version: 4 }));
    expect(expectedVersion("a", 3, done)).toBe(4);
    // A newer committed read wins.
    expect(expectedVersion("a", 6, done)).toBe(6);
  });

  it("ignores settled failures", () => {
    const failed = journal(intention("REJECTED_FINAL", "update_element", { element_id: "a" }),
      intention("NEEDS_MANUAL_RECONCILIATION", "update_element", { element_id: "a" }));
    expect(expectedVersion("a", 2, failed)).toBe(2);
    expect(unsettled(failed)).toEqual([]);
  });
});
