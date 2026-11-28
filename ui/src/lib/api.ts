import type { ClusterView, DeckList, GatewayResult, SeatId } from "./types";

async function send(method: "GET" | "POST", path: string, body?: object): Promise<GatewayResult> {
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
  watch: (seat: SeatId, deckId: string | null, slideId: string | null = null) =>
    send("POST", `/api/seats/${seat}/watch`, { deck_id: deckId, slide_id: slideId }),
  cluster: () => send("GET", "/api/cluster") as Promise<GatewayResult & Partial<ClusterView>>,
};

export function eventsUrl(seat: SeatId): string {
  return `/api/seats/${seat}/events`;
}
