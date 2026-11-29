<script lang="ts">
  import { accessApi } from "../lib/api";
  import { describeStatus } from "../lib/messages";
  import type { SeatSession } from "../lib/session.svelte";
  import type { Grant } from "../lib/types";

  let { session, deckId, embedded = false }: { session: SeatSession; deckId: string; embedded?: boolean } = $props();

  let grants = $state<Grant[]>([]);
  let version = $state(0);
  let email = $state("");
  let found = $state<{ user_id: string; first_name: string; last_name: string; email: string } | null>(null);
  let message = $state<{ text: string; ok: boolean } | null>(null);
  let busy = $state(false);
  let confirmRevoke = $state<string | null>(null);

  const access = $derived(accessApi(session.id, deckId));

  async function load(): Promise<void> {
    const result = await access.roster();
    if (result.status === "OK") {
      grants = result.grants as Grant[];
      version = result.access_version as number;
    } else {
      message = { text: describeStatus(result.status), ok: false };
    }
  }

  // Reload whenever another deck opens or the deck's access revision moves.
  $effect(() => {
    void deckId;
    void session.state.deck?.access_version;
    void load();
  });

  async function run(action: Promise<{ status: string }>, success: string): Promise<void> {
    busy = true;
    const result = await action;
    busy = false;
    const ok = ["ACCESS_GRANTED", "ACCESS_UPDATED", "ACCESS_REVOKED", "ACCESS_UNCHANGED"].includes(result.status);
    message = { text: ok ? success : describeStatus(result.status), ok };
    confirmRevoke = null;
    await load();
  }

  async function find(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    found = null;
    const result = await access.resolve(email);
    if (result.status === "OK") found = result.user as typeof found;
    else message = { text: describeStatus(result.status), ok: false };
  }

  const name = (grant: { first_name: string | null; last_name: string | null; email: string | null }) =>
    [grant.first_name, grant.last_name].filter(Boolean).join(" ") || grant.email || "Registered account";
</script>

<details class="sharing" class:embedded open={embedded}>
  <summary class="eyebrow">Sharing <span class="mono count">access v{version}</span></summary>
  <form class="find" onsubmit={find}>
    <label class="field">Share with (exact email)<input type="email" bind:value={email} placeholder="santiago@example.test" required /></label>
    <button class="button quiet" type="submit" disabled={busy}>Find</button>
  </form>
  {#if found}
    <div class="found">
      <span><strong>{name(found)}</strong> <span class="mono">{found.email}</span></span>
      <button class="button" type="button" disabled={busy}
        onclick={() => run(access.grant(found!.user_id, "VIEW", version), `${found!.first_name} can now view this deck.`)}>Give view access</button>
      <button class="button" type="button" disabled={busy}
        onclick={() => run(access.grant(found!.user_id, "EDIT", version), `${found!.first_name} can now edit this deck.`)}>Give edit access</button>
    </div>
  {/if}
  {#if message}<p class="message" class:failed={!message.ok} role="status">{message.text}</p>{/if}
  {#if grants.length === 0}
    <p class="empty">Only you can see this deck.</p>
  {:else}
    <ul>
      {#each grants as grant (grant.user_id)}
        <li>
          <span class="who">{name(grant)}</span>
          <select value={grant.access_level} disabled={busy}
            onchange={(event) => run(access.grant(grant.user_id, (event.currentTarget as HTMLSelectElement).value as "VIEW" | "EDIT", version), `${grant.first_name}'s access changed.`)}>
            <option value="VIEW">Can view</option><option value="EDIT">Can edit</option>
          </select>
          {#if confirmRevoke === grant.user_id}
            <button class="button danger" type="button" disabled={busy}
              onclick={() => run(access.revoke(grant.user_id, version), `${grant.first_name} no longer has access.`)}>Confirm remove</button>
          {:else}
            <button class="button quiet danger-text" type="button" onclick={() => (confirmRevoke = grant.user_id)}>Remove</button>
          {/if}
        </li>
      {/each}
    </ul>
  {/if}
</details>

<style>
  .sharing { border: 1.5px solid var(--rule); border-radius: var(--radius); background: var(--surface); padding: 0.5rem 0.8rem; }
  summary { cursor: pointer; }
  .count { color: var(--graphite); font-size: 0.72rem; margin-left: 0.4rem; }
  .find { display: flex; flex-wrap: wrap; gap: 0.5rem; align-items: end; margin-top: 0.6rem; }
  .find .field { flex: 1 1 14rem; }
  .found { display: flex; flex-wrap: wrap; gap: 0.5rem; align-items: center; margin-top: 0.5rem; font-size: 0.9rem; }
  ul { list-style: none; margin: 0.6rem 0 0; padding: 0; display: grid; gap: 0.35rem; }
  li { display: flex; flex-wrap: wrap; gap: 0.5rem; align-items: center; }
  .who { flex: 1 1 8rem; font-weight: 600; }
  select { border: 1.5px solid var(--rule); border-radius: var(--radius); padding: 0.35rem; background: var(--surface); }
  .message { margin: 0.5rem 0 0; font-size: 0.88rem; }
  .message.failed { color: var(--danger-ink); }
  .empty { margin: 0.5rem 0 0; color: var(--graphite); font-size: 0.88rem; }
  .danger { background: var(--danger); border-color: var(--danger); }
  .danger-text { color: var(--danger-ink); border-color: var(--danger); }
  .embedded { border: 0; padding: 0; background: none; }
  .embedded > summary { display: none; }
</style>
