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
};

export function describeStatus(status: string): string {
  return MESSAGES[status] ?? `The cluster answered ${status}.`;
}
