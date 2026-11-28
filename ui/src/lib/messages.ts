// Plain-language text for gateway and cluster statuses. Each message says what
// happened and what to do next.

const MESSAGES: Record<string, string> = {
  INVALID_CREDENTIALS: "That email and password don't match an account.",
  SEAT_ACCOUNT_IN_USE: "That account is already signed in on the other seat. Sign it out there first.",
  SEAT_ALREADY_SIGNED_IN: "This seat is already signed in. Sign out before switching accounts.",
  CLUSTER_NOT_RUNNING: "The cluster isn't running. Start it with python3 cluster.py up --local.",
  CLUSTER_UNREACHABLE: "No replica answered. Check that the cluster is running.",
  NO_LEADER: "The replicas are electing a leader. Try again in a moment.",
  QUORUM_UNAVAILABLE: "Fewer than two replicas are reachable, so the cluster can't confirm anything yet.",
  READ_INDEX_UNAVAILABLE: "The leader couldn't confirm it's still leader. Try again in a moment.",
  AUTH_UNAVAILABLE: "The cluster hasn't finished loading accounts. Try again in a moment.",
  AUTH_BUSY: "That request is still being processed. Try again in a moment.",
  LOGIN_SECRET_UNAVAILABLE: "The sign-in reply was lost. Sign in again.",
  REAUTH_REQUIRED: "The cluster no longer accepts this sign-in. Sign in again.",
  NOT_SIGNED_IN: "Sign in to see decks.",
  INVALID_REQUEST: "Check the details and try again.",
  timeout: "The cluster took too long to answer. Try again.",
  GATEWAY_ERROR: "The UI gateway hit an unexpected error. Check its terminal output.",
  GATEWAY_UNREACHABLE: "The UI gateway isn't reachable. Start it with python3 ui_gateway.py.",
  ACCESS_DENIED: "You can't edit this deck.",
  LOCKED: "Someone else is editing this element.",
  STALE_TOKEN: "Your lock on this element expired. Select it again to keep editing.",
  NOT_OWNER: "Your lock on this element expired. Select it again to keep editing.",
  VERSION_CONFLICT: "Someone saved this element first. Your change is kept in the journal for review.",
  STRUCTURE_VERSION_CONFLICT: "The slides changed while you were working. Try again.",
  DECK_SETTINGS_VERSION_CONFLICT: "Someone changed the deck settings first. Your change is kept for review.",
  SLIDE_SETTINGS_VERSION_CONFLICT: "Someone changed this slide's background first. Your change is kept for review.",
  PENDING_SYNC: "Saved in the journal. It will be sent when the cluster can take it.",
  DECK_NOT_OPEN: "Open the deck again before editing.",
  LOCAL_REJECTED: "That edit no longer fits the deck as this seat last saw it.",
  INVALID_ELEMENT: "That value isn't allowed for this element.",
  NOT_FOUND: "That item no longer exists.",
  SLIDE_DELETED: "That slide was deleted.",
  ACCESS_VERSION_CONFLICT: "Someone changed this deck's sharing first. The list was refreshed; try again.",
  ACCESS_NOT_FOUND: "That person no longer has access.",
  USER_NOT_FOUND: "No registered account has that email.",
  INVALID_TARGET_USER: "That account can't be added.",
  INVALID_ACCESS_TARGET: "The owner always has full access.",
  REVIEW_NEEDS_ONLINE: "Reviewing held edits needs the cluster. Go online first.",
  REVIEW_INCOMPLETE: "Resubmit or discard every held edit before resuming.",
  NOT_REVIEWABLE: "That edit is already settled.",
  CHAOS_DISABLED: "Fault controls are off. Start the gateway with --chaos to use them.",
  CHAOS_FAILED: "That fault command failed. Check the gateway's terminal output.",
  PUBLISH_NEEDS_ONLINE: "Publishing needs the cluster. Your draft stays saved here; go online to publish it.",
  DECK_ALREADY_PUBLISHED: "This deck was already published.",
};

export function describeStatus(status: string): string {
  return MESSAGES[status] ?? `The cluster answered ${status}.`;
}

/** Plain-language line for an edit result; names the lock holder when the cluster says LOCKED. */
export function describeEdit(result: { status: string; detail?: string; result?: { value?: { holder?: { first_name: string } | null } } }): string {
  if (result.status === "LOCKED") {
    const holder = result.result?.value?.holder;
    return holder ? `${holder.first_name} is editing this element.` : "Another client is editing this element.";
  }
  if (result.status === "INVALID_ELEMENT" && result.detail) return `That value isn't allowed: ${result.detail}`;
  return describeStatus(result.status);
}
