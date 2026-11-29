<script lang="ts">
  import { onMount, tick } from "svelte";
  import SlideCanvas from "./SlideCanvas.svelte";
  import type { HubTile } from "../lib/hub";
  import type { Slide } from "../lib/types";
  export interface Preview { deck_id: string; name: string; width_px: number; height_px: number; slide: Slide | null }

  let { tile, preview, href, onOpen, paused, index }: {
    tile: HubTile; preview: Preview | null; href: string; onOpen: (id: string) => void; paused: boolean; index: number;
  } = $props();

  // A live tile alternates its two faces: the first slide, then who it belongs to.
  let showInfo = $state(false);
  let face: HTMLDivElement;

  onMount(() => {
    const motion = matchMedia("(prefers-reduced-motion: reduce)");
    let animation: Animation | undefined;
    let running = false;
    let disposed = false;
    // Staggered so tiles never flip in unison.
    const timer = setInterval(async () => {
      if (running || paused || motion.matches || document.hidden || !preview?.slide) return;
      running = true;
      try {
        animation = face.animate([{ transform: "rotateX(0deg)" }, { transform: "rotateX(90deg)" }],
          { duration: 300, easing: "cubic-bezier(0.6, 0, 1, 1)", fill: "forwards" });
        await animation.finished;
        if (disposed) return;
        showInfo = !showInfo;
        await tick();
        animation.cancel();
        animation = face.animate([{ transform: "rotateX(-90deg)" }, { transform: "rotateX(0deg)" }],
          { duration: 300, easing: "cubic-bezier(0, 0, 0.4, 1)", fill: "forwards" });
        await animation.finished;
        animation.cancel();
      } catch {
        // Cancellation is expected when this tile leaves the page.
      } finally {
        running = false;
      }
    }, 5200 + index * 1300);
    return () => { disposed = true; clearInterval(timer); animation?.cancel(); };
  });

  const art = $derived(preview?.slide && !showInfo ? preview : null);
</script>

<a class={`tile ${tile.kind}`} class:wide={tile.wide} {href} onclick={() => onOpen(tile.deck_id)}
   aria-label={`open ${tile.name}, ${tile.caption}`}>
  <div class="face" class:info={!art} bind:this={face}>
    {#if art?.slide}
      <div class="art" aria-hidden="true">
        <SlideCanvas widthPx={art.width_px} heightPx={art.height_px} slide={art.slide} locks={{}} />
      </div>
      <span class="label">{tile.name}</span>
    {:else}
      <span class="name">{tile.name}</span>
      <span class="caption">{tile.caption}</span>
    {/if}
  </div>
</a>

<style>
  .tile { position: relative; display: block; min-width: 0; aspect-ratio: 1; color: white; text-decoration: none; perspective: 1000px; }
  .tile.wide { grid-column: span 2; aspect-ratio: 2; }
  .face {
    position: absolute; inset: 0; overflow: hidden; display: flex; flex-direction: column; justify-content: end;
    background: var(--surface-quiet); backface-visibility: hidden; transform-origin: center;
  }
  /* Info face: solid accent, white type, bottom-left, as on a Metro tile. */
  .face.info { background: var(--tone); padding: var(--gutter); }
  .draft .face.info { background: var(--ink); }
  .art { position: absolute; inset: 0; display: grid; place-items: center; background: white; pointer-events: none; }
  .art :global(svg.canvas) { width: 100%; height: 100%; border: 0; border-radius: 0; box-shadow: none; }
  .label {
    position: relative; margin: var(--gutter); align-self: start; max-width: calc(100% - 2 * var(--gutter));
    padding: 0.1rem 0.4rem; background: var(--tone); font: var(--type-caption); font-weight: 600;
    overflow: hidden; white-space: nowrap; text-overflow: ellipsis;
  }
  .draft .label { background: var(--ink); }
  /* Metro tile text is small: the tile is the shape, the type only labels it. */
  .name {
    font: var(--type-body); font-weight: 600; overflow-wrap: anywhere;
    display: -webkit-box; -webkit-line-clamp: 3; line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden;
  }
  .wide .name { font: var(--type-item); letter-spacing: var(--tight); }
  .caption { font: var(--type-caption); }
  /* Metro press feedback: the tile shrinks slightly while pressed. */
  .tile:active .face { transform: scale(0.97); }
  .tile:focus-visible { outline: 3px solid var(--tone-ink); outline-offset: 3px; }
</style>
