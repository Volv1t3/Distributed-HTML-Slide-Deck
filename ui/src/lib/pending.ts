// Unsent journal intentions drawn over the last committed slide (spec decision 18).
// Nothing here is shared state: it is this seat's local, not-yet-sent work.

import type { IntentionSummary, JournalView, SlideElement, DeckView } from "./types";

export type PendingKind = "create" | "update" | "delete";

export interface OverlayElement {
  element: SlideElement;
  pending: PendingKind | null;
}

const UNSETTLED = new Set(["PENDING_SYNC", "IN_FLIGHT"]);

export function unsettled(journal: JournalView | null): IntentionSummary[] {
  return (journal?.intentions ?? []).filter((intention) => UNSETTLED.has(intention.lifecycle));
}

/** Committed elements with this seat's unsent creates, updates and deletes applied in journal order. */
export function overlayElements(
  elements: SlideElement[], slideId: string | null, journal: JournalView | null,
): OverlayElement[] {
  const overlay: OverlayElement[] = elements.map((element) => ({ element, pending: null }));
  for (const intention of unsettled(journal)) {
    if (intention.operation === "create_element" && intention.element && intention.slide_id === slideId) {
      if (!overlay.some((item) => item.element.element_id === intention.element!.element_id)) {
        overlay.push({ element: { ...intention.element, version: intention.element.version ?? 0 }, pending: "create" });
      }
      continue;
    }
    const item = overlay.find((candidate) => candidate.element.element_id === intention.element_id);
    if (!item) continue;
    if (intention.operation === "update_element" && intention.patch) {
      item.element = {
        ...item.element, configuration: { ...item.element.configuration, ...intention.patch },
      } as SlideElement;
      item.pending = item.pending === "create" ? "create" : "update";
    } else if (intention.operation === "delete_element") {
      item.pending = "delete";
    }
  }
  return overlay;
}

/**
 * The version the next update should expect. Each queued update will bump the
 * committed version by one when it saves, so consecutive offline edits chain
 * instead of conflicting with each other on reconnect.
 */
export function expectedVersion(elementId: string, committedVersion: number, journal: JournalView | null): number {
  const forElement = (journal?.intentions ?? []).filter((intention) => intention.element_id === elementId);
  // A save that committed moments ago may be newer than the last slide read.
  const confirmed = Math.max(committedVersion, ...forElement
    .filter((intention) => intention.lifecycle === "COMMITTED" && typeof intention.element_version === "number")
    .map((intention) => intention.element_version as number));
  const queued = forElement.filter(
    (intention) => intention.operation === "update_element" && UNSETTLED.has(intention.lifecycle),
  ).length;
  return confirmed + queued;
}


// Structural work remains local until the deck read includes its committed version.
export function structuralIntentions(deck: DeckView, journal: JournalView | null): IntentionSummary[] {
  return (journal?.intentions ?? []).filter(i =>
    ["create_slide", "delete_slide", "reorder_slides"].includes(i.operation) &&
    (UNSETTLED.has(i.lifecycle) || (i.lifecycle === "COMMITTED" &&
      (i.deck_version ?? ((i.expected_deck_version ?? -1) + 1)) > deck.deck_version)));
}

export function projectedSlideIds(deck: DeckView, journal: JournalView | null): string[] {
  let ids = [...deck.slide_ids];
  for (const i of structuralIntentions(deck, journal)) {
    if (i.operation === "create_slide" && i.slide_id && !ids.includes(i.slide_id)) {
      const after = i.insert_after_slide_id ? ids.indexOf(i.insert_after_slide_id) : -1;
      ids.splice(after >= 0 ? after + 1 : ids.length, 0, i.slide_id);
    } else if (i.operation === "delete_slide") ids = ids.filter(id => id !== i.slide_id);
    else if (i.operation === "reorder_slides" && i.slide_ids) {
      ids = [...i.slide_ids.filter(id => ids.includes(id)), ...ids.filter(id => !i.slide_ids!.includes(id))];
    }
  }
  return ids;
}

export function expectedDeckVersion(deck: DeckView, journal: JournalView | null): number {
  return structuralIntentions(deck, journal).reduce((version, i) =>
    Math.max(version, (i.expected_deck_version ?? version) + 1), deck.deck_version);
}
