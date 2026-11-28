<script lang="ts">
  import type { SeatSession } from "../lib/session.svelte";

  let { session }: { session: SeatSession } = $props();

  const PROBLEM = /CONFLICT|DENIED|LOCKED|STALE|REJECTED|UNREACHABLE|NO_LEADER|timeout|NOT_OWNER/;
  const time = (at: number) => new Date(at * 1000).toLocaleTimeString([], { hour12: false });
</script>

<details class="feed">
  <summary><span class="eyebrow">Activity</span> <span class="mono count">{session.activity.length} recent calls</span></summary>
  {#if session.activity.length === 0}
    <p class="empty">Calls this seat makes to the cluster appear here.</p>
  {:else}
    <ol>
      {#each session.activity as entry (entry.id)}
        <li class:problem={PROBLEM.test(entry.status)} class:sync={entry.kind === "sync"}>
          <span class="mono at">{time(entry.at)}</span>
          <span class="op">{entry.kind === "sync" ? `sync · ${entry.reads} reads` : entry.operation}</span>
          <span class="mono status">{entry.status}</span>
          <span class="mono meta">{entry.request_id ?? ""}{entry.replica ? ` · ${entry.replica}` : ""} · {entry.latency_ms} ms</span>
        </li>
      {/each}
    </ol>
  {/if}
</details>

<style>
  .feed { border: 1.5px solid var(--rule); border-radius: var(--radius); background: var(--surface); padding: 0.5rem 0.8rem; }
  summary { cursor: pointer; }
  .count { font-size: 0.72rem; color: var(--graphite); }
  .empty { margin: 0.5rem 0 0; font-size: 0.85rem; color: var(--graphite); }
  ol { list-style: none; margin: 0.5rem 0 0; padding: 0; max-height: 16rem; overflow: auto; display: grid; gap: 0.15rem; }
  li { display: grid; grid-template-columns: 4.6rem 1fr auto; gap: 0 0.5rem; font-size: 0.82rem; padding: 0.15rem 0; border-bottom: 1px solid var(--paper); }
  .meta { grid-column: 2 / -1; font-size: 0.7rem; color: var(--graphite); }
  .at, .status { font-size: 0.72rem; }
  .sync { color: var(--graphite); }
  .problem .status { color: var(--danger); font-weight: 600; }
</style>
