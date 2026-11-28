// The two demo accounts the UI offers (docs/ui-demo.md). These are test-only
// classroom credentials already published in the repository's scenarios.

export interface DemoAccount {
  key: "santiago" | "sofia";
  firstName: string;
  email: string;
  password: string;
}

export const DEMO_ACCOUNTS: readonly DemoAccount[] = [
  { key: "santiago", firstName: "Santiago", email: "santiago@example.test", password: "Santiago-Classroom-4" },
  { key: "sofia", firstName: "Sofia", email: "sofia@example.test", password: "Sofia-Classroom-1" },
];

/** Identity colour follows the account, not the seat, so a lock outline means the same person everywhere. */
export function accountTone(email: string | null | undefined): "santiago" | "sofia" | "neutral" {
  const account = DEMO_ACCOUNTS.find((candidate) => candidate.email === email?.trim().toLowerCase());
  return account?.key ?? "neutral";
}
