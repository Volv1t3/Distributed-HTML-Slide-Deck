<script lang="ts">
  import { api } from "../lib/api";
  import { describeStatus } from "../lib/messages";
  import type { ClusterView, Replica } from "../lib/types";

  let { view, connected }: { view: ClusterView | null; connected: boolean } = $props();

  let chaosMessage = $state<string | null>(null);
  let minority = $state("n1");

  async function chaos(body: { action: string; target?: string; minority?: string }): Promise<void> {
    const result = await api.chaos(body);
    chaosMessage = result.status === "OK" ? `Ran: chaos.py ${result.command}` : describeStatus(result.status);
  }

  function roleLabel(replica: Replica): string {
    if (!replica.reachable) return "No answer";
    if (replica.role === "leader") return "Leader";
    if (replica.role === "candidate") return "Candidate";
    return "Follower";
  }
</script>

<section class="ribbon" aria-label="Replica status">
  <header class="ribbon-head">
    <span class="eyebrow">Raft cluster</span>
    {#if !connected}
      <span class="hint">Connecting to the UI gateway…</span>
    {:else if view?.status === "CLUSTER_NOT_RUNNING"}
      <span class="hint">Not running. Start it with <code class="mono">python3 cluster.py up --local</code></span>
    {:else if view && !view.leader}
      <span class="hint">No leader: an election is in progress or a majority is unreachable.</span>
    {/if}
  </header>

  {#if view && view.replicas.length}
    <ol class="lanes">
      {#each view.replicas as replica (replica.slot)}
        <li
          class="lane"
          class:leader={replica.slot === view.leader}
          class:down={!replica.reachable}
          aria-label={`${replica.slot}: ${roleLabel(replica)}`}
        >
          <span class="slot mono">{replica.slot}</span>
          <span class="role">
            {#if replica.slot === view.leader}<span class="mark" aria-hidden="true">◆</span>{/if}
            {roleLabel(replica)}
          </span>
          {#if replica.reachable}
            <dl class="numbers mono">
              <div><dt>term</dt><dd>{replica.term}</dd></div>
              <div>
                <dt>commit</dt>
                {#key replica.commit_index}<dd class="tick">{replica.commit_index}</dd>{/key}
              </div>
              <div><dt>applied</dt><dd>{replica.last_applied}</dd></div>
            </dl>
            {#if replica.auth_ready === false}<span class="note">accounts loading</span>{/if}
          {/if}
          {#if view.chaos_enabled}
            <span class="faults">
              {#if replica.reachable}
                <button type="button" onclick={() => chaos({ action: "kill", target: replica.slot })}>Kill</button>
                <button type="button" onclick={() => chaos({ action: "pause", target: replica.slot })}>Pause</button>
              {:else}
                <button type="button" onclick={() => chaos({ action: "start", target: replica.slot })}>Restart</button>
              {/if}
            </span>
          {/if}
        </li>
      {/each}
    </ol>
    {#if view.chaos_enabled}
      <div class="chaos" aria-label="Fault controls">
        <span class="eyebrow">Faults</span>
        <button type="button" onclick={() => chaos({ action: "kill", target: "leader" })}>Kill the leader</button>
        <label>Partition <select bind:value={minority}>
          {#each view.replicas as replica (replica.slot)}<option value={replica.slot}>{replica.slot} alone</option>{/each}
        </select></label>
        <button type="button" onclick={() => chaos({ action: "partition", minority })}>Apply partition</button>
        <button type="button" onclick={() => chaos({ action: "heal" })}>Heal everything</button>
        {#if chaosMessage}<span class="mono done">{chaosMessage}</span>{/if}
      </div>
    {/if}
  {/if}
</section>

<style>
  .ribbon {
    background: var(--surface);
    border-bottom: 1.5px solid var(--rule);
    padding: 0.75rem clamp(1rem, 3vw, 2rem) 0.9rem;
  }
  .ribbon-head {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 0.4rem 1rem;
    margin-bottom: 0.55rem;
  }
  .hint { font-size: 0.9rem; color: var(--graphite); }
  .hint code { color: var(--ink); }

  .lanes {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr));
    gap: 0.6rem;
  }
  .lane {
    display: grid;
    grid-template-columns: auto 1fr;
    grid-template-areas: "slot role" "slot numbers" "slot note";
    column-gap: 0.9rem;
    align-items: center;
    padding: 0.55rem 0.8rem 0.55rem 0.9rem;
    border: 1.5px solid var(--rule);
    border-left-width: 6px;
    border-radius: var(--radius);
  }
  .lane.leader { border-left-color: var(--signal); }
  .lane.down {
    color: var(--graphite);
    background: repeating-linear-gradient(-45deg, transparent 0 6px, #e3e8ed 6px 7px);
  }
  .slot { grid-area: slot; font-size: 1.9rem; font-weight: 500; line-height: 1; }
  .role {
    grid-area: role;
    font-family: var(--display);
    font-stretch: 118%;
    font-weight: 700;
    font-size: 0.95rem;
    letter-spacing: 0.02em;
  }
  .mark { color: var(--signal); margin-right: 0.2rem; }
  .numbers { grid-area: numbers; display: flex; gap: 1rem; margin: 0.1rem 0 0; font-size: 0.85rem; }
  .numbers div { display: flex; gap: 0.35rem; }
  .numbers dt { color: var(--graphite); }
  .numbers dd { margin: 0; font-weight: 500; }
  .note { grid-area: note; font-size: 0.78rem; color: var(--graphite); }
  .lane { grid-template-areas: "slot role" "slot numbers" "slot note" "slot faults"; }
  .faults { grid-area: faults; display: flex; gap: 0.3rem; margin-top: 0.2rem; }
  .faults button, .chaos button {
    font-size: 0.75rem; padding: 0.15rem 0.5rem; border: 1.5px solid var(--danger); color: var(--danger);
    background: var(--surface); border-radius: 4px; cursor: pointer;
  }
  .chaos { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; margin-top: 0.6rem; font-size: 0.85rem; }
  .chaos select { border: 1.5px solid var(--rule); border-radius: 4px; padding: 0.1rem 0.3rem; }
  .done { font-size: 0.75rem; color: var(--graphite); }

  /* The one animation: a committed entry briefly lights the commit index. */
  .tick { animation: tick 900ms ease-out; border-radius: 3px; }
  @keyframes tick {
    from { background: color-mix(in srgb, var(--signal) 45%, transparent); }
    to { background: transparent; }
  }
</style>
