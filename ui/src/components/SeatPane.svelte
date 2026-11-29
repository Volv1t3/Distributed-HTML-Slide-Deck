<script lang="ts">
  import { onMount } from "svelte";
  import PreviewMosaic from "./PreviewMosaic.svelte";
  import ClusterRibbon from "./ClusterRibbon.svelte";
  import { clusterStore } from "../lib/session.svelte";
  import { api } from "../lib/api";
  import { accountTone } from "../lib/accounts";
  import { describeStatus } from "../lib/messages";
  import type { SeatSession } from "../lib/session.svelte";
  import type { SeatView } from "../lib/types";
  import DeckList from "./DeckList.svelte";
  import ActivityFeed from "./ActivityFeed.svelte";
  import DeckView from "./DeckView.svelte";
  import LoginPicker from "./LoginPicker.svelte";

  let { session, standalone = false }: { session: SeatSession; standalone?: boolean } = $props();

  const seat = $derived(session.state.seat);
  const tone = $derived(accountTone(seat.user?.email));
  type Page = "home" | "presentations" | "cluster" | "activity" | "editor";
  function readPage(): Page {
    const parts = location.hash.split("/");
    return parts[2] === session.id && ["home", "presentations", "cluster", "activity", "editor"].includes(parts[3]) ? parts[3] as Page : "home";
  }
  let page = $state<Page>(readPage());
  const route = (target: Page) => "#/seat/" + session.id + "/" + target;
  onMount(() => {
    const change = () => { page = readPage(); };
    addEventListener("hashchange", change);
    return () => removeEventListener("hashchange", change);
  });
  let wasSignedIn = false;
  $effect(() => {
    if (!seat.signed_in && wasSignedIn) page = "home";
    wasSignedIn = seat.signed_in;
  });
  let signingOut = $state(false);
  let error = $state<string | null>(null);

  async function signOut(): Promise<void> {
    signingOut = true;
    error = null;
    const result = await api.logout(session.id);
    signingOut = false;
    if (result.status === "SIGNED_OUT" || result.status === "NOT_SIGNED_IN") {
      session.applySeat(result.seat as SeatView);
    } else {
      error = describeStatus(result.status);
    }
  }
</script>

<article class={`pane tone-${tone}`} class:auth-pane={!seat.signed_in} aria-label={`Seat ${session.id.toUpperCase()}`}>
  {#if !seat.signed_in}
    <LoginPicker {session} notice={session.state.notice} />
  {:else}
  {#if page === "home"}
    <div class="landing">
      <section class="identity enter">
        <p class="seat-label">seat {session.id}</p>
        <h1>{seat.user?.first_name} {seat.user?.last_name}</h1>
        <p>{seat.user?.email}</p>
        <nav aria-label="studio menu">
          <button onclick={signOut} disabled={signingOut}>{signingOut ? "signing out…" : "sign out of the application"}</button>
          <a href={route("cluster")}>view cluster status</a>
          <a href={route("activity")}>view your client's activity</a>
          <button aria-pressed={!session.online} onclick={() => session.setOnline(!session.online)}>{session.online ? "go offline" : "go online"}</button>
        </nav>
        {#if error}<p class="error" role="alert">{error}</p>{/if}
        {#if !session.online}<p role="status">offline · your edits are kept on this seat</p>{/if}
      </section>
      <PreviewMosaic {session} href={route("presentations")} />
      <p class="welcome">welcome to your design studio</p>
    </div>
  {:else}
    <div class="secondary" class:editor-page={page === "editor"}>
      <header class="page-head">
        <a class="back-link" href={route(page === "editor" ? "presentations" : "home")}>{page === "editor" ? "← presentations" : "← studio"}</a>
        {#if page !== "presentations" && page !== "editor"}<p class="account-line">{seat.user?.first_name} · {seat.user?.email}</p>
        <h1>{page === "cluster" ? "cluster status" : page === "activity" ? "client activity" : "presentations"}</h1>
        <nav aria-label="studio pages">
          <a href={route("presentations")}>presentations</a>
          <a href={route("cluster")} aria-current={page === "cluster" ? "page" : undefined}>cluster</a>
          <a href={route("activity")} aria-current={page === "activity" ? "page" : undefined}>activity</a>
        </nav>{/if}
        {#if page === "editor"}<button class="connection-toggle" onclick={() => session.setOnline(!session.online)}>{session.online ? "go offline" : "go online"}</button>{/if}
      </header>
      {#if page === "cluster"}
        <ClusterRibbon view={clusterStore.view} connected={session.connected} />
      {:else if page === "activity"}
        <ActivityFeed {session} />
      {:else}
        {#if !session.online}<p role="status">offline · edits will sync when you go online</p>{/if}
        {#if page === "editor"}<DeckView {session} />{:else}<DeckList {session} />{/if}
      {/if}
    </div>
  {/if}
  {/if}
</article>

<style>
  .pane { min-width: 0; width: 100%; container-type: inline-size; }
  .landing { min-height: 100dvh; display: grid; grid-template-columns: 1fr 1fr; grid-template-rows: 1fr auto; gap: 2rem 4%; padding: 3.5% 0 3.5% 3.5%; overflow: hidden; }
  .landing > :global(.hub) { grid-column: 2; grid-row: 1 / 3; height: calc(100dvh - 3.5cqw); min-height: 34rem; margin-bottom: -3.5cqw; }
  .identity { padding-top: 3rem; min-width: 0; }
  /* Metro hub: the person is the panorama title; the menu is plain lowercase text. */
  h1 { margin: 0; font: var(--type-hub); font-size: clamp(2.625rem, 6cqw, 4.5rem); letter-spacing: var(--tight); }
  .identity p { margin: 0.45rem 0; font: var(--type-item); overflow-wrap: anywhere; }
  .identity .seat-label { margin: 0 0 0.5rem; font: var(--type-caption); font-weight: 600; color: var(--graphite); }
  nav { display: flex; flex-direction: column; align-items: start; gap: 1rem; margin-top: 2.5rem; }
  nav a, nav button { font: var(--type-title); letter-spacing: var(--tight); color: var(--ink); text-decoration: none; text-align: left; background: none; border: 0; padding: 0; }
  nav a:hover, nav button:hover:not(:disabled) { color: var(--tone-ink); }
  .welcome { grid-column: 1; align-self: end; margin: 0; font: var(--type-pivot); font-weight: 600; letter-spacing: var(--tight); }
  .secondary { padding: clamp(1.25rem, 4cqw, 4rem) 0 clamp(1.25rem, 4cqw, 4rem) clamp(1.25rem, 4cqw, 4rem); overflow: clip; min-height: 100dvh; display: grid; align-content: start; gap: 2rem; }
  .connection-toggle { float: right; border: 0; background: none; font-size: 1.5rem; padding-right: 2rem; }
  .secondary.editor-page { padding: 0.75rem 1.25rem 1rem; gap: 0.4rem; }
  .editor-page .page-head { min-height: 2rem; }
  .editor-page > p { margin: 0; font-size: 0.85rem; }
  .editor-page :global(.deck-view) { padding: 0; }
  .back-link { font: var(--type-item); text-decoration: none; }
  .back-link:hover { color: var(--tone-ink); }
  .account-line { color: var(--graphite); overflow-wrap: anywhere; }
  .page-head h1 { font: var(--type-hub); font-size: clamp(2.625rem, 7cqw, 4.5rem); letter-spacing: var(--tight); }
  .page-head nav { flex-direction: row; flex-wrap: wrap; gap: 0.5rem 1.5rem; margin-top: 1rem; }
  .page-head nav a { font: var(--type-title); color: var(--graphite); }
  .page-head nav a[aria-current] { color: var(--ink); }
  @container (max-width: 620px) {
    .landing { grid-template-columns: 1fr; padding: 1.5rem; gap: 3rem; }
    .identity { padding-top: 1rem; }
    .welcome { grid-column: 1; }
    .landing > :global(.hub) { grid-column: 1; grid-row: auto; height: auto; min-height: 0; margin: 0 -1.5rem 0 0; }
  }
</style>
