// Shapes of the gateway API (ui_gateway.py). Bearer material never appears here.

export type SeatId = "a" | "b";
export const SEAT_IDS: readonly SeatId[] = ["a", "b"];

export type Role = "OWNER" | "EDIT" | "VIEW";

export interface UserProfile {
  user_id: string;
  first_name: string;
  last_name: string;
  email: string;
}

export interface SeatView {
  seat_id: SeatId;
  signed_in: boolean;
  user: UserProfile | null;
  /** Present on a `seat` event when the cluster stopped accepting the session. */
  reason?: string;
}

export interface Replica {
  slot: string;
  reachable: boolean;
  role?: string;
  term?: number;
  leader_id?: string | null;
  commit_index?: number;
  last_applied?: number;
  auth_ready?: boolean;
}

export interface ClusterView {
  status: "OK" | "CLUSTER_NOT_RUNNING" | string;
  replicas: Replica[];
  leader: string | null;
  chaos_enabled: boolean;
}

export interface DeckOwner {
  user_id: string;
  first_name: string | null;
  last_name: string | null;
}

export interface DeckSummary {
  deck_id: string;
  name: string;
  effective_access: Role;
  access_version: number;
  deck_version: number;
  owner: DeckOwner;
}

export interface DeckList {
  status: "OK";
  applied_index: number;
  truncated: boolean;
  owned: DeckSummary[];
  shared: DeckSummary[];
}

export type GatewayEvent =
  | { type: "seat"; data: SeatView }
  | { type: "cluster"; data: ClusterView }
  | { type: "decks"; data: DeckList };

/** Any gateway JSON response: a status plus operation-specific fields. */
export interface GatewayResult {
  status: string;
  [key: string]: unknown;
}
