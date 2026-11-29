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
  /** False while the seat is offline: edits journal locally and nothing is sent. */
  online?: boolean;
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

// ---- Deck content (all lengths in centipixels; ADR-005, Stage B spec) ----

export type TextKind = "heading" | "subtitle" | "text_box";
export type ShapeKind =
  | "rectangle" | "square" | "circle" | "triangle" | "regular_polygon" | "irregular_polygon";
export type ElementKind = TextKind | ShapeKind;

export interface TextConfig {
  content: string;
  font_families: string[];
  generic_fallback: "sans-serif" | "serif" | "monospace";
  font_size: number;
  color: string;
  x: number;
  y: number;
  z_index?: number;
  bold?: boolean;
  italic?: boolean;
  underline?: boolean;
  strikethrough?: boolean;
  align?: "left" | "center" | "right" | "justify";
  line_spacing?: number;
  indentation?: number;
}

export interface ShapeConfig {
  x: number;
  y: number;
  width: number;
  height: number;
  scale_basis_points: number;
  rotation_centidegrees: number;
  fill: string;
  border_color: string;
  border_style: "solid" | "dashed" | "dotted";
  border_thickness: number;
  z_index?: number;
  sides?: number | null;
  vertices?: [number, number][] | null;
}

export type SlideElement =
  | { element_id: string; kind: TextKind; version: number; creation_sequence?: number; configuration: TextConfig }
  | { element_id: string; kind: ShapeKind; version: number; creation_sequence?: number; configuration: ShapeConfig };

export interface Slide {
  metadata: { slide_id: string; background: string; ordinal?: number };
  elements: SlideElement[];
}

/** A private local draft (ADR-012): only on this seat, until published. */
export interface DraftSummary {
  deck_id: string;
  name: string;
  slide_count: number;
}

export interface DeckView {
  deck_id: string;
  name: string;
  width_px: number;
  height_px: number;
  owner: DeckOwner;
  slide_ids: string[];
  deck_version: number;
  deck_settings_version: number;
  effective_access: Role;
  access_version: number;
  applied_index: number;
  /** True while this is a local draft that has not been published. */
  draft?: boolean;
}

export interface SlideEvent {
  deck_id: string;
  slide_id: string | null;
  slide: Slide | null;
  deck_version: number;
  applied_index: number;
}

export interface LockHolder {
  seat_id: SeatId;
  user_id: string;
  first_name: string;
  last_name: string;
  email: string;
}

export interface LockView {
  /** Null when the lock belongs to a session outside this gateway. */
  holder: LockHolder | null;
  mine: boolean;
  fencing_token: number;
  lease_epoch: number;
}

export interface LocksEvent {
  deck_id: string;
  slide_id: string | null;
  locks: Record<string, LockView>;
  applied_index: number;
}

export interface AccessEvent {
  deck_id: string;
  effective_access: Role;
  previous_access: Role;
  access_version: number;
}

export interface DeniedEvent {
  deck_id: string;
  status: string;
  /** This seat's journal for the deck at the moment access was lost: what was kept. */
  journal?: JournalView | null;
}

export type Lifecycle =
  | "PENDING_SYNC" | "IN_FLIGHT" | "COMMITTED" | "REJECTED_FINAL" | "SUPERSEDED" | "NEEDS_MANUAL_RECONCILIATION";

export interface IntentionSummary {
  request_id: string;
  operation: string;
  lifecycle: Lifecycle;
  status: string | null;
  reason: string | null;
  element_id: string | null;
  slide_id: string | null;
  /** The element version this intention's committed result produced, if any. */
  element_version?: number | null;
  /** For an unsent create_element: the element it would add. */
  element?: SlideElement;
  /** For an unsent update_element: the fields it would change. */
  patch?: Record<string, unknown>;
  expected_version?: number;
  slide?: Slide;
  insert_after_slide_id?: string | null;
  slide_ids?: string[];
  expected_deck_version?: number;
  deck_version?: number | null;
}

export interface JournalView {
  deck_id: string;
  gate: { suspended: boolean; requires_explicit_reconciliation: boolean; last_observed_access: string };
  intentions: IntentionSummary[];
  /** The outbox's local-only view of what is not yet committed. */
  speculative?: { pending_element_creations: { element_id: string; slide_id: string }[]; pending_slide_deletions: string[] };
  /** Intentions whose masked denial needs a receipt to classify. */
  receipt_required?: string[];
  /** Edits the cluster denied after access was lost, not yet reviewed. */
  denied?: string[];
}

/** One gateway call made for a seat (activity feed). */
export interface ActivityEntry {
  id: number;
  at: number;
  kind: "edit" | "read" | "sync" | "auth";
  operation: string;
  request_id: string | null;
  status: string;
  replica: string | null;
  latency_ms: number;
  reads?: number;
}

export interface Grant {
  user_id: string;
  first_name: string | null;
  last_name: string | null;
  email: string | null;
  access_level: "VIEW" | "EDIT";
}

/** The gateway's answer to an edit: the journaled intention and, once sent, the cluster's result. */
export interface EditResult extends GatewayResult {
  intention?: IntentionSummary;
  result?: { status: string; value?: Record<string, unknown> & { holder?: { first_name: string } | null } };
  detail?: string;
}

export type GatewayEvent =
  | { type: "seat"; data: SeatView }
  | { type: "cluster"; data: ClusterView }
  | { type: "decks"; data: DeckList }
  | { type: "drafts"; data: { drafts: DraftSummary[] } }
  | { type: "deck"; data: DeckView }
  | { type: "slide"; data: SlideEvent }
  | { type: "locks"; data: LocksEvent }
  | { type: "access"; data: AccessEvent }
  | { type: "denied"; data: DeniedEvent }
  | { type: "journal"; data: JournalView }
  | { type: "activity"; data: { entries: ActivityEntry[] } }
  | { type: "chaos"; data: { action: string; ok: boolean } }
  /** Offline, and this deck has no local copy to show. */
  | { type: "unavailable"; data: { deck_id: string } };

/** Any gateway JSON response: a status plus operation-specific fields. */
export interface GatewayResult {
  status: string;
  [key: string]: unknown;
}
