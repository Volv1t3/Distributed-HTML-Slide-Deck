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

<form class="login" onsubmit={signIn} aria-label={`sign in to seat ${session.id}`}>
  <p class="seat">seat {session.id}</p>
  {#if notice}<p class="notice error" role="alert">{describeStatus(notice)}</p>{/if}
  {#if error}<p class="form-error error" role="alert">{error}</p>{/if}

  <label class="email-label" for={"email-" + session.id}>email address</label>
  <input
    class="email-input"
    id={"email-" + session.id}
    type="email"
    autocomplete="username"
    bind:value={email}
    required
  />
  <label class="password-label" for={"password-" + session.id}>password</label>
  <input
    class="password-input"
    id={"password-" + session.id}
    type="password"
    autocomplete="current-password"
    bind:value={password}
    required
  />
  <button class="submit" type="submit" disabled={busy}>{busy ? "signing in…" : "sign in →"}</button>

  <fieldset class="accounts">
    <legend class="sr-only">choose a test account</legend>
    {#each DEMO_ACCOUNTS as account (account.key)}
      <button
        type="button"
        class="account"
        class:tone-santiago={account.key === "santiago"}
        class:tone-sofia={account.key === "sofia"}
        aria-pressed={email === account.email}
        onclick={() => choose(account)}
      >
        <span class="account-hint">{email === account.email ? "selected ✓" : "use this account"}</span>
        <span class="account-name">{account.firstName}</span>
        <span class="account-email">{account.email}</span>
      </button>
    {/each}
  </fieldset>

  <h1 class="welcome">welcome to your design studio</h1>
</form>

<style>
  .login {
    position: relative;
    width: 100%;
    min-height: 100dvh;
    container-type: inline-size;
    overflow: hidden;
    color: #000;
    background: transparent;
  }
  .login > * { position: absolute; z-index: 1; }
  label {
    left: 3.5%;
    font-family: var(--display);
    font-weight: 300;
    font-size: clamp(1.1rem, 3.25cqw, 3.25rem);
    line-height: 1;
    text-transform: lowercase;
  }
  .email-label { top: 42.8%; }
  .password-label { top: 62.5%; }
  input {
    left: 4%;
    width: 34.375%;
    height: 8.17%;
    min-height: 2.4rem;
    border: 0;
    border-radius: 0;
    padding: 0.3rem 0.55rem;
    background: #ffffffbf;
    font-size: clamp(0.9rem, 1.9cqw, 1.9rem);
    outline-offset: 2px;
  }
  .email-input { top: 51.2%; }
  .password-input { top: 70.2%; }
  .submit {
    left: 4%;
    top: 79.5%;
    border: 0;
    padding: 0;
    background: transparent;
    font-family: var(--display);
    font-size: clamp(1.1rem, 2.5cqw, 2.5rem);
    font-weight: 600;
    text-align: left;
    text-transform: lowercase;
  }
  .submit:hover:not(:disabled) { text-decoration: underline; text-underline-offset: 0.2em; }
  .submit:disabled { opacity: 0.5; }
  .accounts {
    inset: 0;
    margin: 0;
    padding: 0;
    border: 0;
    pointer-events: none;
  }
  .account {
    position: absolute;
    left: 53.75%;
    width: 43.25%;
    height: 41.67%;
    display: flex;
    flex-direction: column;
    align-items: start;
    justify-content: end;
    gap: 0.15rem;
    overflow: hidden;
    padding: clamp(0.75rem, 2.25cqw, 2.25rem);
    border: 0;
    border-radius: 0;
    background: var(--tone);   /* Metro tile: solid accent, white type */
    color: white;
    text-align: left;
    text-transform: lowercase;
    pointer-events: auto;
    transition: transform 120ms ease, box-shadow 120ms ease;
  }
  .account:first-of-type { top: 3%; }
  .account:last-of-type { top: 47.5%; }
  .account:active { transform: scale(0.98); }
  .account[aria-pressed="true"] { box-shadow: inset 0 0 0 4px white; }
  .account:focus-visible { outline: 3px solid var(--tone-ink); outline-offset: 3px; }
  .account-hint { font-size: clamp(0.75rem, 1.7cqw, 1.7rem); }
  .account-name {
    font-family: var(--display);
    font-weight: 300;
    font-size: clamp(2rem, 5cqw, 5rem);
    line-height: 0.95;
  }
  .account-email { font-size: clamp(0.72rem, 1.65cqw, 1.65rem); overflow-wrap: anywhere; }
  .welcome {
    left: 3.5%;
    bottom: 3%;
    margin: 0;
    font-family: var(--display);
    font-size: clamp(1.8rem, 5cqw, 5rem);
    font-weight: 600;
    line-height: 1;
    letter-spacing: -0.03em;
    text-transform: lowercase;
    white-space: nowrap;
  }
  .seat {
    left: 3.5%;
    top: 4%;
    margin: 0;
    font: var(--type-caption);
    font-weight: 600;
    color: var(--graphite);
  }
  .notice, .form-error {
    left: 3.5%;
    top: 9%;
    width: 45%;
    padding: 0.35rem;
    background: #ffffffcf;
    font-size: 0.85rem;
    text-transform: lowercase;
  }
  .form-error { top: 16%; }
  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
    border: 0;
  }
  @container (max-width: 520px) {
    .login { min-height: max(100dvh, 42rem); }
    .seat { left: 5%; top: 3%; }
    .email-label { top: 8%; }
    .email-input { top: 13%; }
    .password-label { top: 20%; }
    .password-input { top: 25%; }
    label, input { left: 5%; width: 90%; }
    /* A percentage height grows with the page and overlapped the next label on phones. */
    input { height: 3rem; min-height: 0; }
    .submit { left: 5%; top: 33%; }
    .account { left: 5%; width: 90%; height: 18%; padding: 1rem; }
    .account:first-of-type { top: 41%; }
    .account:last-of-type { top: 60%; }
    .welcome { left: 5%; bottom: 4%; font-size: clamp(1.5rem, 5cqw, 2rem); white-space: normal; width: 90%; }
  }
</style>
