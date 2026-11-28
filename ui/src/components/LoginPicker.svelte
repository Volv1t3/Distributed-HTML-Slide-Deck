<script lang="ts">
  import { api } from "../lib/api";
  import { DEMO_ACCOUNTS, type DemoAccount } from "../lib/accounts";
  import { describeStatus } from "../lib/messages";
  import type { SeatSession } from "../lib/session.svelte";
  import type { SeatView } from "../lib/types";

  let { session, notice }: { session: SeatSession; notice: string | null } = $props();

  let email = $state("");
  let password = $state("");
  let busy = $state(false);
  let error = $state<string | null>(null);

  function choose(account: DemoAccount): void {
    email = account.email;
    password = account.password;
    error = null;
  }

  async function signIn(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    busy = true;
    error = null;
    const result = await api.login(session.id, email, password);
    busy = false;
    if (result.status === "AUTHENTICATED") {
      session.applySeat(result.seat as SeatView);
    } else {
      error = describeStatus(result.status);
    }
  }
</script>

<form class="login" onsubmit={signIn}>
  {#if notice}<p class="error">{describeStatus(notice)}</p>{/if}
  <fieldset class="accounts">
    <legend class="eyebrow">Sign in as</legend>
    {#each DEMO_ACCOUNTS as account (account.key)}
      <button
        type="button"
        class={`account tone-${account.key}`}
        aria-pressed={email === account.email}
        onclick={() => choose(account)}
      >
        <span class="display name">{account.firstName}</span>
        <span class="mono address">{account.email}</span>
      </button>
    {/each}
  </fieldset>

  <div class="fields">
    <label class="field">Email<input type="email" autocomplete="username" bind:value={email} required /></label>
    <label class="field">
      Password<input type="password" autocomplete="current-password" bind:value={password} required />
    </label>
  </div>
  {#if error}<p class="error" role="alert">{error}</p>{/if}
  <button class="button" type="submit" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
</form>

<style>
  .login { display: grid; gap: 1rem; max-width: 30rem; }
  .accounts { border: 0; padding: 0; margin: 0; display: grid; grid-template-columns: 1fr 1fr; gap: 0.6rem; }
  .accounts legend { margin-bottom: 0.5rem; }
  .account {
    display: grid;
    gap: 0.15rem;
    text-align: left;
    padding: 0.8rem 0.9rem;
    background: var(--surface);
    border: 1.5px solid var(--rule);
    border-top: 5px solid var(--tone);
    border-radius: var(--radius);
    cursor: pointer;
  }
  .account[aria-pressed="true"] { border-color: var(--tone); box-shadow: inset 0 0 0 1px var(--tone); }
  .name { font-size: 1.35rem; color: var(--tone); }
  .address { font-size: 0.75rem; color: var(--graphite); overflow-wrap: anywhere; }
  .fields { display: grid; grid-template-columns: 1fr 1fr; gap: 0.6rem; }
  .login > .button { justify-self: start; }
  @media (max-width: 34rem) {
    .accounts, .fields { grid-template-columns: 1fr; }
  }
</style>
