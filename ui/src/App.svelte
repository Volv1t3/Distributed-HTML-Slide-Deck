<script lang="ts">
  import { onMount } from "svelte";
  import SeatPane from "./components/SeatPane.svelte";
  import { SeatSession } from "./lib/session.svelte";
  import { SEAT_IDS, type SeatId } from "./lib/types";

  const sessions = Object.fromEntries(SEAT_IDS.map((id) => [id, new SeatSession(id)])) as Record<
    SeatId,
    SeatSession
  >;

  function routeSeat(): SeatId | null {
    const parts = location.hash.split("/");
    return parts[1] === "seat" && (parts[2] === "a" || parts[2] === "b") ? parts[2] : null;
  }

  let single = $state<SeatId | null>(routeSeat());
  const visible = $derived(single ? [single] : [...SEAT_IDS]);
  const signedIn = $derived(visible.every((id) => sessions[id].state.seat.signed_in));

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


<main class:single class:auth={!signedIn}>
  {#each visible as id (id)}
    <SeatPane session={sessions[id]} standalone={single !== null} />
  {/each}
</main>
{#if single && signedIn}
  <p class="back"><a href="#/">show both seats</a></p>
{/if}

<style>
  main {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: clamp(1rem, 3vw, 3rem);
    padding: 0;
    max-width: 160rem;
    margin: 0 auto;
  }
  main.single { grid-template-columns: minmax(0, 1fr); max-width: none; }
  main.auth {
    align-items: stretch;
    justify-items: stretch;
    gap: 0;
    padding: 0;
    max-width: none;
  }
  main.single.auth { max-width: none; }
  .back { margin: 0 3vw 2rem; font-size: 1rem; }
  @media (max-width: 72rem) {
    main { grid-template-columns: minmax(0, 1fr); }
  }
</style>
