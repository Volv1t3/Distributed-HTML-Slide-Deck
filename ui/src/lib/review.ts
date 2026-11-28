// Which journal intentions need the user's decision (ADR-016, spec decisions 19-20).

import type { IntentionSummary, JournalView } from "./types";

export type ReviewReason = "held" | "denied" | "conflict";

export interface ReviewItem {
  intention: IntentionSummary;
  reason: ReviewReason;
  /** A masked denial whose outcome only a receipt can tell. */
  needsReceipt: boolean;
}

const LOCK_ONLY = new Set(["acquire_lock", "release_lock", "renew_lock"]);

export function reviewItems(journal: JournalView | null): ReviewItem[] {
  if (!journal) return [];
  const denied = new Set(journal.denied ?? []);
  const receipts = new Set(journal.receipt_required ?? []);
  const held = journal.gate.requires_explicit_reconciliation;
  const items: ReviewItem[] = [];
  for (const intention of journal.intentions) {
    if (LOCK_ONLY.has(intention.operation)) continue; // lock bookkeeping is redone, not reviewed
    let reason: ReviewReason | null = null;
    if (intention.lifecycle === "NEEDS_MANUAL_RECONCILIATION") reason = "conflict";
    else if (denied.has(intention.request_id)) reason = "denied";
    else if (held && intention.lifecycle === "PENDING_SYNC") reason = "held";
    if (reason) items.push({ intention, reason, needsReceipt: receipts.has(intention.request_id) });
  }
  return items;
}

/** Held lock-only intentions block resuming but are not worth a decision: discard them. */
export function heldLockIntentions(journal: JournalView | null): IntentionSummary[] {
  if (!journal?.gate.requires_explicit_reconciliation) return [];
  return journal.intentions.filter((i) => i.lifecycle === "PENDING_SYNC" && LOCK_ONLY.has(i.operation));
}

export function needsReview(journal: JournalView | null): boolean {
  return reviewItems(journal).length > 0 || !!journal?.gate.requires_explicit_reconciliation;
}

export const RECEIPT_LABEL: Record<string, string> = {
  COMMITTED: "Committed before access was removed",
  NOT_COMMITTED: "Did not commit",
  UNKNOWN: "Outcome unknown",
};
