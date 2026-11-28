<script lang="ts">
  let {
    slideIds, current, onSelect,
  }: { slideIds: string[]; current: string | null; onSelect: (slideId: string) => void } = $props();
</script>

<nav class="rail" aria-label="Slides">
  <span class="eyebrow">Slides</span>
  <ol>
    {#each slideIds as slideId, index (slideId)}
      <li>
        <button
          type="button"
          class="mono"
          aria-current={slideId === current ? "page" : undefined}
          aria-label={`Slide ${index + 1}`}
          onclick={() => onSelect(slideId)}>{index + 1}</button
        >
      </li>
    {/each}
  </ol>
</nav>

<style>
  .rail { display: flex; align-items: center; gap: 0.6rem; flex-wrap: wrap; }
  ol { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 0.3rem; }
  button {
    min-width: 2rem;
    padding: 0.2rem 0.5rem;
    border: 1.5px solid var(--rule);
    border-radius: 4px;
    background: var(--surface);
    cursor: pointer;
    font-size: 0.85rem;
  }
  button[aria-current="page"] { border-color: var(--tone); background: var(--tone); color: var(--surface); }
</style>
