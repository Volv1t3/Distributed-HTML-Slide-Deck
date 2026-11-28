import { describe, expect, it } from "vitest";
import { heldLockIntentions, needsReview, reviewItems } from "./review";
import { applySeatEvent, initialSeatState, openDeckState } from "./seatState";
import type { IntentionSummary, JournalView, Lifecycle } from "./types";

const i = (request_id: string, operation: string, lifecycle: Lifecycle, status: string | null = null): IntentionSummary =>
  ({ request_id, operation, lifecycle, status, reason: null, element_id: "e", slide_id: null });

function journal(held: boolean, intentions: IntentionSummary[], denied: string[] = [], receipts: string[] = []): JournalView {
  return { deck_id: "d", intentions, denied, receipt_required: receipts,
    gate: { suspended: held, requires_explicit_reconciliation: held, last_observed_access: "EDIT" } };
}

describe("reviewItems", () => {
  it("lists held, denied and conflicted edits but not lock bookkeeping or settled work", () => {
    const view = journal(true, [
      i("held", "update_element", "PENDING_SYNC"),
      i("lock", "acquire_lock", "PENDING_SYNC"),
      i("denied", "update_element", "REJECTED_FINAL", "ACCESS_DENIED"),
      i("conflict", "update_element", "NEEDS_MANUAL_RECONCILIATION", "VERSION_CONFLICT"),
      i("done", "create_element", "COMMITTED"),
      i("receipt", "create_slide", "PENDING_SYNC"),
    ], ["denied"], ["receipt"]);
    const items = reviewItems(view);
    expect(items.map((item) => [item.intention.request_id, item.reason])).toEqual([
      ["held", "held"], ["denied", "denied"], ["conflict", "conflict"], ["receipt", "held"],
    ]);
    expect(items.find((item) => item.intention.request_id === "receipt")?.needsReceipt).toBe(true);
    expect(heldLockIntentions(view).map((x) => x.request_id)).toEqual(["lock"]);
  });

  it("an open gate only reviews conflicts; nothing needs review when all is settled", () => {
    const open = journal(false, [i("pending", "update_element", "PENDING_SYNC"), i("ok", "update_element", "COMMITTED")]);
    expect(reviewItems(open)).toEqual([]);
    expect(needsReview(open)).toBe(false);
    expect(needsReview(null)).toBe(false);
    expect(needsReview(journal(true, []))).toBe(true);
    expect(heldLockIntentions(open)).toEqual([]);
  });
});

describe("access removed", () => {
  it("counts the edits kept when the deck was denied", () => {
    const sofia = { seat_id: "b" as const, signed_in: true,
      user: { user_id: "u", first_name: "Santiago", last_name: "O", email: "santiago@example.test" } };
    let state = openDeckState(applySeatEvent(initialSeatState("b"), { type: "seat", data: sofia }), "d");
    state = applySeatEvent(state, { type: "denied", data: { deck_id: "d", status: "ACCESS_DENIED",
      journal: journal(true, [i("a", "update_element", "PENDING_SYNC"), i("b", "update_element", "REJECTED_FINAL")], ["b"]) } });
    expect(state.removed).toMatchObject({ deck_id: "d", preserved: 2 });
  });
});
