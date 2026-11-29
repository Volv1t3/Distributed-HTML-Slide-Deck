<script lang="ts">
  import { api } from "../lib/api";
  import { describeStatus } from "../lib/messages";
  import type { ClusterView, Replica } from "../lib/types";

  let { view, connected }: { view: ClusterView | null; connected: boolean } = $props();

  let chaosMessage = $state<string | null>(null);
  let busy = $state(false);
  let minority = $state("n1");
  const enabled = $derived(!!view?.chaos_enabled);
  const replicas = $derived(view?.replicas ?? []);
  $effect(() => {
    if (replicas.length && !replicas.some(replica => replica.slot === minority)) minority = replicas[0].slot;
  });

  async function chaos(body: { action: string; target?: string; minority?: string }): Promise<void> {
    if (busy || !enabled) return;
    busy = true;
    chaosMessage = null;
    const labels: Record<string, string> = {kill:"kill", pause:"pause", start:"restart", partition:"partition", heal:"heal"};
    const target = body.target ?? body.minority ?? "cluster";
    try {
      const result = await api.chaos(body);
      chaosMessage = result.status === "OK"
        ? (body.action === "heal" ? "links healed and paused replicas resumed" : labels[body.action] + " completed · " + target)
        : describeStatus(result.status);
    } finally {
      busy = false;
    }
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
    <span class="cluster-label">raft cluster</span>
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
          <div class="faults" aria-label={replica.slot + " controls"}>
            <button type="button" disabled={busy || !enabled || !replica.reachable} onclick={() => chaos({ action: "kill", target: replica.slot })}>kill</button>
            <button type="button" disabled={busy || !enabled || !replica.reachable} onclick={() => chaos({ action: "pause", target: replica.slot })}>pause</button>
            <button type="button" disabled={busy || !enabled} onclick={() => chaos({ action: "start", target: replica.slot })}>restart</button>
          </div>
        </li>
      {/each}
    </ol>
  {/if}
  <section class="chaos-console" aria-label="cluster chaos controls">
    <header><h2>controlled testing</h2><span class="mode">{enabled ? "enabled" : "disabled"}</span></header>
    {#if view && !enabled}
      <p class="hint">start the gateway with <code>python3 ui_gateway.py --chaos</code> to enable these controls</p>
    {/if}
    <div class="chaos">
      <div class="control-group">
        <h3>leader</h3>
        <p>stop the current leader to test election and failover</p>
        <button type="button" disabled={busy || !enabled || !view?.leader} onclick={() => chaos({ action: "kill", target: "leader" })}>kill leader</button>
      </div>
      <div class="control-group">
        <h3>network partition</h3>
        <p>isolate one replica from the rest of the cluster</p>
        <label>isolated replica
          <select bind:value={minority} disabled={busy || !enabled || !replicas.length}>
            {#each replicas as replica (replica.slot)}<option value={replica.slot}>{replica.slot}</option>{/each}
          </select>
        </label>
        <button type="button" disabled={busy || !enabled || replicas.length < 2} onclick={() => chaos({ action: "partition", minority })}>apply partition</button>
      </div>
      <div class="control-group">
        <h3>recovery</h3>
        <p>restore links and resume paused replicas; restart stopped replicas using their controls above</p>
        <button class="heal" type="button" disabled={busy || !enabled} onclick={() => chaos({ action: "heal" })}>heal cluster</button>
      </div>
    </div>
    <p class="done" role="status" aria-live="polite">{busy ? "running cluster action…" : chaosMessage ?? "choose a scenario or use the controls for an individual replica"}</p>
  </section>
</section>

<style>
  .ribbon {
    background: transparent;
    border-bottom: 0;
    padding: 0;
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
    gap: 1rem;
  }
  .lane {
    display: grid;
    grid-template-columns: auto 1fr;
    grid-template-areas: "slot role" "slot numbers" "slot note";
    column-gap: 0.9rem;
    align-items: center;
    padding: 1.5rem;
    background: #ffffff80;
    min-height: 15rem;
    border-left: 3px solid var(--rule);
  }
  .lane.leader { border-left-color: var(--signal); }
  .lane.down {
    color: var(--graphite);
    background: #ffffff60;
  }
  .slot { grid-area: slot; font-size: 3.5rem; font-weight: 500; line-height: 1; }
  .role {
    grid-area: role;
    font-family: var(--display);
    font-weight: 600;
    font-size: 1.5rem;
    letter-spacing: 0.02em;
  }
  .mark { color: var(--signal-ink); margin-right: 0.2rem; }
  .numbers { grid-area: numbers; display: flex; gap: 1rem; margin: 0.1rem 0 0; font-size: 0.85rem; }
  .numbers div { display: flex; gap: 0.35rem; }
  .numbers dt { color: var(--graphite); }
  .numbers dd { margin: 0; font-weight: 500; }
  .note { grid-area: note; font-size: 0.78rem; color: var(--graphite); }
  .lane { grid-template-areas: "slot role" "slot numbers" "slot note" "slot faults"; }
  .faults { grid-area: faults; display: flex; flex-wrap: wrap; gap: 0.3rem; margin-top: 0.2rem; }
  .faults button, .chaos button {
    font-size: 1rem; padding: 0.5rem 0.9rem; border: 1.5px solid var(--danger); color: var(--danger-ink);
    background: var(--surface); border-radius: 0; cursor: pointer;
  }
  .chaos { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr)); margin-top: 1.5rem; font-size: 1rem; }



  .cluster-label { font-size: 2rem; font-weight: 300; }
  .ribbon-head { margin-bottom: 2rem; }
  .faults button:disabled, .chaos button:disabled { opacity: 0.45; }
  .chaos { gap: 1rem; }
  .chaos select { padding: 0.5rem; border-radius: 0; background: #ffffffb0; }
  .done { font-size: 1rem; padding-top: 1rem; border-top: 1px solid var(--rule); }
  .chaos-console { margin-top: 2.5rem; padding-bottom: 2rem; }
  .chaos-console > header { display: flex; align-items: baseline; gap: 1rem; }
  h2 { font-size: 2.25rem; font-weight: 300; margin: 0; }
  h3 { font-size: 1.5rem; font-weight: 300; margin: 0; }
  .mode { font-size: 0.8rem; color: var(--graphite); }
  .control-group { display: flex; flex-direction: column; align-items: start; gap: 0.75rem; padding: 1.25rem; background: #ffffff80; }
  .control-group p { margin: 0; color: var(--graphite); }
  .control-group label { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; }
  .control-group .heal { border-color: var(--ink); color: var(--ink); }
  .control-group button { margin-top: auto; }
  .faults button:hover:not(:disabled), .chaos button:hover:not(:disabled) { background: var(--ink); border-color: var(--ink); color: white; }

  /* The one animation: a committed entry briefly lights the commit index. */
  .tick { animation: tick 900ms ease-out; border-radius: 3px; }
  @keyframes tick {
    from { background: color-mix(in srgb, var(--signal) 45%, transparent); }
    to { background: transparent; }
  }
</style>
