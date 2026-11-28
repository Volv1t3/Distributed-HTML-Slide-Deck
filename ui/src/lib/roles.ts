import type { Role } from "./types";

/** What the UI offers for a role (ADR-014). The cluster still decides; this only hides dead ends. */
export interface Controls {
  canEdit: boolean;
  canManageSharing: boolean;
}

export function controlsFor(role: Role | null | undefined): Controls {
  return {
    canEdit: role === "OWNER" || role === "EDIT",
    canManageSharing: role === "OWNER",
  };
}

export const ROLE_LABEL: Record<Role, string> = { OWNER: "Owner", EDIT: "Can edit", VIEW: "Can view" };
