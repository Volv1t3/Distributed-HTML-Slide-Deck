<script lang="ts">
  import { onMount } from "svelte";
  import ClusterRibbon from "./components/ClusterRibbon.svelte";
  import SeatPane from "./components/SeatPane.svelte";
  import { SeatSession, clusterStore } from "./lib/session.svelte";
  import { SEAT_IDS, type SeatId } from "./lib/types";

  const sessions = Object.fromEntries(SEAT_IDS.map((id) => [id, new SeatSession(id)])) as Record<
    SeatId,
    SeatSession
  >;

  function routeSeat(): SeatId | null {
    const match = /^#\/seat\/([ab])$/.exec(location.hash);
    return match ? (match[1] as SeatId) : null;
  }

  let single = $state<SeatId | null>(routeSeat());
  const visible = $derived(single ? [single] : [...SEAT_IDS]);
  const connected = $derived(visible.some((id) => sessions[id].connected));

  // Each window streams only the seats it shows.
  $effect(() => {
    for (const id of SEAT_IDS) {
      if (visible.includes(id)) sessions[id].connect();
      else sessions[id].disconnect();
    }
  });

  onMount(() => {
    const onHash = () => (single = routeSeat());
    addEventListener("hashchange", onHash);
    return () => {
      removeEventListener("hashchange", onHash);
      for (const id of SEAT_IDS) sessions[id].disconnect();
    };
  });
</script>

<ClusterRibbon view={clusterStore.view} {connected} />

<main class:single>
  {#each visible as id (id)}
    <SeatPane session={sessions[id]} standalone={single !== null} />
  {/each}
</main>
{#if single}
  <p class="back"><a href="#/">Show both seats</a></p>
{/if}

<style>
  main {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: clamp(0.75rem, 2vw, 1.5rem);
    padding: clamp(0.75rem, 2vw, 1.5rem) clamp(1rem, 3vw, 2rem) 2rem;
  }
  main.single { grid-template-columns: minmax(0, 1fr); max-width: 80rem; margin: 0 auto; }
  .back { text-align: center; margin: 0 0 2rem; font-size: 0.9rem; }
  @media (max-width: 60rem) {
    main { grid-template-columns: minmax(0, 1fr); }
  }
</style>
