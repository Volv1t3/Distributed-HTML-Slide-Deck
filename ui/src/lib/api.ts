import type { ClusterView, DeckList, EditResult, GatewayResult, SeatId } from "./types";

type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

async function send(method: Method, path: string, body?: object): Promise<GatewayResult> {
  try {
    const response = await fetch(path, {
      method,
      // State-changing requests must be JSON (ADR-020 §2.8).
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    const text = await response.text();
    try {
      return JSON.parse(text) as GatewayResult;
    } catch {
      return { status: "GATEWAY_ERROR" };
    }
  } catch {
    return { status: "GATEWAY_UNREACHABLE" };
  }
}

export const api = {
  login: (seat: SeatId, email: string, password: string) =>
    send("POST", `/api/seats/${seat}/login`, { email, password }),
  logout: (seat: SeatId) => send("POST", `/api/seats/${seat}/logout`, {}),
  decks: (seat: SeatId) => send("GET", `/api/seats/${seat}/decks`) as Promise<GatewayResult & Partial<DeckList>>,
  createDeck: (seat: SeatId, name: string) => send("POST", `/api/seats/${seat}/decks`, { name }),
  publishDraft: (seat: SeatId, deck: string) => send("POST", `/api/seats/${seat}/decks/${deck}/publish`, {}),
  online: (seat: SeatId, online: boolean) => send("POST", `/api/seats/${seat}/${online ? "online" : "offline"}`, {}),
  watch: (seat: SeatId, deckId: string | null, slideId: string | null = null) =>
    send("POST", `/api/seats/${seat}/watch`, { deck_id: deckId, slide_id: slideId }),
  journal: (seat: SeatId, deck: string) => send("GET", `/api/seats/${seat}/decks/${deck}/journal`),
  chaos: (body: { action: string; target?: string; minority?: string }) => send("POST", "/api/cluster/chaos", body),
  cluster: () => send("GET", "/api/cluster") as Promise<GatewayResult & Partial<ClusterView>>,
};

export function eventsUrl(seat: SeatId): string {
  return `/api/seats/${seat}/events`;
}

/** Editing endpoints. Each journals one intention in the gateway and tries to send it. */
export function editApi(seat: SeatId, deck: string) {
  const base = `/api/seats/${seat}/decks/${deck}`;
  const edit = (method: Method, path: string, body: object) => send(method, base + path, body) as Promise<EditResult>;
  return {
    createElement: (slide: string, element: object) => edit("POST", `/slides/${slide}/elements`, element),
    acquire: (element: string) => edit("POST", `/elements/${element}/lock`, {}),
    release: (element: string, fencingToken: number) =>
      edit("DELETE", `/elements/${element}/lock`, { fencing_token: fencingToken }),
    update: (element: string, patch: object, fencingToken: number | null, expectedVersion: number) =>
      edit("PATCH", `/elements/${element}`, { patch, fencing_token: fencingToken, expected_version: expectedVersion }),
    remove: (element: string, fencingToken: number | null, expectedVersion: number) =>
      edit("DELETE", `/elements/${element}`, { fencing_token: fencingToken, expected_version: expectedVersion }),
    addSlide: (expectedDeckVersion: number, afterSlide: string | null) =>
      edit("POST", "/slides", { expected_deck_version: expectedDeckVersion, insert_after_slide_id: afterSlide }),
    deleteSlide: (slide: string, expectedDeckVersion: number) =>
      edit("DELETE", `/slides/${slide}`, { expected_deck_version: expectedDeckVersion }),
    reorder: (slideIds: string[], expectedDeckVersion: number) =>
      edit("PUT", "/slide-order", { slide_ids: slideIds, expected_deck_version: expectedDeckVersion }),
    slideSettings: (slide: string, patch: object, expectedVersion: number) =>
      edit("PATCH", `/slides/${slide}/settings`, { patch, expected_slide_settings_version: expectedVersion }),
    deckSettings: (patch: object, expectedVersion: number) =>
      edit("PATCH", "/settings", { patch, expected_deck_settings_version: expectedVersion }),
  };
}

/** Owner sharing endpoints (ADR-013, ADR-018). */
export function accessApi(seat: SeatId, deck: string) {
  const base = `/api/seats/${seat}/decks/${deck}/access`;
  return {
    roster: () => send("GET", base),
    resolve: (email: string) => send("POST", `${base}/resolve`, { email }),
    grant: (userId: string, level: "VIEW" | "EDIT", expectedVersion: number) =>
      send("PUT", `${base}/${userId}`, { access_level: level, expected_access_version: expectedVersion }),
    revoke: (userId: string, expectedVersion: number) =>
      send("DELETE", `${base}/${userId}`, { expected_access_version: expectedVersion }),
  };
}

/** Review of intentions held after access loss or conflict (ADR-016). */
export function reviewApi(seat: SeatId, deck: string) {
  const base = `/api/seats/${seat}/decks/${deck}/journal`;
  return {
    receipt: (requestId: string) => send("POST", `${base}/${requestId}/receipt`, {}),
    review: (requestId: string) => send("POST", `${base}/${requestId}/review`, {}),
    resubmit: (requestId: string, patch?: object) => send("POST", `${base}/${requestId}/resubmit`, patch ? { patch } : {}),
    discard: (requestId: string) => send("POST", `${base}/${requestId}/discard`, {}),
    resume: () => send("POST", `${base}/resume`, {}),
  };
}
