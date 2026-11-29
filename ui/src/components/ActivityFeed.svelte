<script lang="ts">
  import type { SeatSession } from "../lib/session.svelte";

  let { session }: { session: SeatSession } = $props();

  const PROBLEM = /CONFLICT|DENIED|LOCKED|STALE|REJECTED|UNREACHABLE|NO_LEADER|timeout|NOT_OWNER/;
  const time = (at: number) => new Date(at * 1000).toLocaleTimeString([], { hour12: false });
</script>

<section class="feed" aria-label="client activity">
  <p class="count" role="status">{session.activity.length} recent calls</p>
  {#if session.activity.length === 0}
    <p>calls this client makes to the cluster will appear here</p>
  {:else}
    <div class="table-scroll" role="region" aria-label="recent client calls">
      <table>
        <thead><tr><th scope="col">time</th><th scope="col">operation</th><th scope="col">result</th><th scope="col">replica</th><th scope="col">latency</th><th scope="col">request</th></tr></thead>
        <tbody>
          {#each session.activity as entry (entry.id)}
            <tr class:problem={PROBLEM.test(entry.status)}>
              <td class="mono">{time(entry.at)}</td>
              <td>{entry.kind === "sync" ? "sync · " + entry.reads + " reads" : entry.operation.replaceAll("_", " ")}</td>
              <td>{entry.status.toLowerCase().replaceAll("_", " ")}</td>
              <td>{entry.replica ?? "—"}</td>
              <td class="mono">{entry.latency_ms} ms</td>
              <td class="mono request">{entry.request_id ?? "—"}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {/if}
</section>

<style>
  .feed { min-width: 0; }
  .count { color: var(--graphite); font-size: 1.25rem; margin: 0 0 1.5rem; }
  .table-scroll { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; text-align: left; background: #ffffff50; }
  th { font-size: 1.25rem; font-weight: 300; padding: 1rem; border-bottom: 2px solid var(--ink); white-space: nowrap; }
  td { padding: 1rem; border-bottom: 1px solid var(--rule); vertical-align: top; }
  tbody tr:hover { background: #ffffff70; }
  .mono { font-size: 0.8rem; white-space: nowrap; }
  .request { max-width: 15rem; overflow-wrap: anywhere; white-space: normal; }
  .problem td:nth-child(3) { color: var(--danger-ink); font-weight: 600; }
</style>
