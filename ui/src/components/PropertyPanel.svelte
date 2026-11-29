<script lang="ts">
  import {
    diffPatch, isShapeKind, keepsAspect, shapeFromForm, shapeToForm, textFromForm, textToForm,
    type ShapeForm, type TextForm,
  } from "../lib/editing";
  import { parseFontFamilies } from "../lib/editing";
  import { resolvedFamily } from "../lib/fonts";
  import type { SeatSession } from "../lib/session.svelte";
  import type { ShapeConfig, SlideElement, TextConfig } from "../lib/types";

  let { session, element, compact = false }: { session: SeatSession; element: SlideElement; compact?: boolean } = $props();

  const shape = $derived(isShapeKind(element.kind));
  let textForm = $state<TextForm | null>(null);
  let shapeForm = $state<ShapeForm | null>(null);
  let confirmDelete = $state(false);

  // Reload the form whenever a different element or a newer committed version arrives.
  $effect(() => {
    const key = `${element.element_id}:${element.version}`;
    void key;
    if (isShapeKind(element.kind)) {
      shapeForm = shapeToForm(element.configuration as ShapeConfig);
      textForm = null;
    } else {
      textForm = textToForm(element.configuration as TextConfig);
      shapeForm = null;
    }
    confirmDelete = false;
  });

  // ADR-005: say when none of the preferred fonts is installed here.
  const fontNote = $derived.by(() => {
    if (!textForm) return null;
    const families = parseFontFamilies(textForm.fontFamilies);
    if (families.length === 0) return `Uses the ${textForm.genericFallback} fallback.`;
    const found = resolvedFamily(families);
    return found
      ? `Showing ${found}.`
      : `None of these fonts is installed in this browser, so it shows the ${textForm.genericFallback} fallback.`;
  });

  const label: Record<string, string> = {
    heading: "Heading", subtitle: "Subtitle", text_box: "Text box", rectangle: "Rectangle", square: "Square",
    circle: "Circle", triangle: "Triangle", regular_polygon: "Polygon", irregular_polygon: "Freeform shape",
  };

  async function save(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    const original = element.configuration;
    const edited = shapeForm
      ? shapeFromForm(element.kind, shapeForm, original as ShapeConfig)
      : textFromForm(textForm!, original as TextConfig);
    const patch = diffPatch(original as object, edited as object);
    if (Object.keys(patch).length === 0) {
      session.editMessage = { text: "Nothing changed.", ok: true };
      return;
    }
    await session.updateSelected(patch);
  }

  function syncSquare(): void {
    if (shapeForm && keepsAspect(element.kind)) shapeForm.heightPx = shapeForm.widthPx;
  }
</script>

<form class="panel" class:compact class:shape onsubmit={save} aria-label="Element properties">
  <header>
    <span class="eyebrow">Editing</span>
    <strong>{label[element.kind] ?? element.kind}</strong>
    <span class="mono version">v{element.version}</span>
  </header>

  {#if textForm}
    <label class="field wide">Text<textarea bind:value={textForm.content} rows={compact ? 2 : 3}></textarea></label>
    <div class="fonts">
      <label class="field family">Fonts, in order of preference
        <input bind:value={textForm.fontFamilies} placeholder="Archivo, Helvetica Neue" />
      </label>
      <label class="field">Fallback
        <select bind:value={textForm.genericFallback}>
          <option value="sans-serif">Sans-serif</option><option value="serif">Serif</option>
          <option value="monospace">Monospace</option>
        </select>
      </label>
    </div>
    {#if fontNote}<p class="hint" role="status">{fontNote}</p>{/if}
    <div class="grid">
      <label class="field">Size (px)<input type="number" min="1" step="1" bind:value={textForm.fontSizePx} /></label>
      <label class="field">Colour<input type="color" bind:value={textForm.color} /></label>
      <label class="field">X (px)<input type="number" step="1" bind:value={textForm.xPx} /></label>
      <label class="field">Y (px)<input type="number" step="1" bind:value={textForm.yPx} /></label>
      <label class="field">Align
        <select bind:value={textForm.align}>
          <option value="left">Left</option><option value="center">Centre</option>
          <option value="right">Right</option><option value="justify">Justify</option>
        </select>
      </label>
    </div>
    <fieldset class="styles">
      <legend class="eyebrow">Style</legend>
      <label><input type="checkbox" bind:checked={textForm.bold} /> Bold</label>
      <label><input type="checkbox" bind:checked={textForm.italic} /> Italic</label>
      <label><input type="checkbox" bind:checked={textForm.underline} /> Underline</label>
      <label><input type="checkbox" bind:checked={textForm.strikethrough} /> Strikethrough</label>
    </fieldset>
  {:else if shapeForm}
    <div class="grid">
      <label class="field">X (px)<input type="number" step="1" bind:value={shapeForm.xPx} /></label>
      <label class="field">Y (px)<input type="number" step="1" bind:value={shapeForm.yPx} /></label>
      <label class="field">{keepsAspect(element.kind) ? "Size (px)" : "Width (px)"}
        <input type="number" min="1" step="1" bind:value={shapeForm.widthPx} oninput={syncSquare} />
      </label>
      {#if !keepsAspect(element.kind)}
        <label class="field">Height (px)<input type="number" min="1" step="1" bind:value={shapeForm.heightPx} /></label>
      {/if}
      <label class="field">Rotation (°)<input type="number" step="1" bind:value={shapeForm.rotationDeg} /></label>
      <label class="field">Scale (%)<input type="number" min="0" step="5" bind:value={shapeForm.scalePercent} /></label>
      <label class="field">Fill<input type="color" bind:value={shapeForm.fill} /></label>
      <label class="field">Border<input type="color" bind:value={shapeForm.borderColor} /></label>
      <label class="field">Border style
        <select bind:value={shapeForm.borderStyle}>
          <option value="solid">Solid</option><option value="dashed">Dashed</option><option value="dotted">Dotted</option>
        </select>
      </label>
      <label class="field">Border (px)<input type="number" min="0" step="1" bind:value={shapeForm.borderPx} /></label>
    </div>
  {/if}

  <div class="actions">
    <button class="button" type="submit" disabled={session.busy}>Save changes</button>
    <button class="button quiet" type="button" onclick={() => session.deselect()}>Done</button>
    {#if confirmDelete}
      <button class="button danger" type="button" onclick={() => session.deleteSelected()}>Confirm delete</button>
    {:else}
      <button class="button quiet danger-text" type="button" onclick={() => (confirmDelete = true)}>Delete</button>
    {/if}
  </div>
  {#if shape}<p class="hint">Drag the shape on the slide to move it.</p>{:else}<p class="hint">Drag the text on the slide to move it.</p>{/if}
</form>

<style>
  .panel {
    display: grid;
    gap: 0.6rem;
    padding: 0.8rem 0.9rem;
    background: var(--surface);
    border: 1.5px solid var(--tone);
    border-radius: var(--radius);
  }
  header { display: flex; gap: 0.5rem; align-items: baseline; }
  .version { font-size: 0.75rem; color: var(--graphite); margin-left: auto; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(7.5rem, 1fr)); gap: 0.5rem; }
  .fonts { display: grid; grid-template-columns: minmax(0, 1fr) 9rem; gap: 0.5rem; }
  .fonts input, .fonts select { width: 100%; min-width: 0; }
  .grid .field { min-width: 0; }
  .grid input, .grid select { width: 100%; min-width: 0; }
  .wide textarea, .field select {
    border: 1.5px solid var(--rule);
    border-radius: var(--radius);
    padding: 0.45rem 0.55rem;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
  }
  .field input[type="color"] { padding: 0.15rem; height: 2.3rem; }
  .styles { border: 0; padding: 0; margin: 0; display: flex; flex-wrap: wrap; gap: 0.4rem 1rem; font-size: 0.9rem; }
  .styles legend { margin-bottom: 0.3rem; }
  .actions { display: flex; flex-wrap: wrap; gap: 0.5rem; }
  .danger { background: var(--danger); border-color: var(--danger); }
  .danger-text { color: var(--danger-ink); border-color: var(--danger); }
  .hint { margin: 0; font-size: 0.8rem; color: var(--graphite); }

  .compact { border: 0; padding: 0; background: none; grid-template-columns: minmax(14rem,1fr) minmax(14rem,1fr) minmax(22rem,2fr); gap: 0.5rem 1rem; align-items: end; }
  .compact header { grid-column: 1 / -1; }
  .compact .wide { grid-column: 1; grid-row: 2 / 4; }
  .compact .fonts { grid-column: 2; grid-row: 2; grid-template-columns: minmax(0,1fr) 7rem; }
  .compact > .hint { display: none; }
  .compact .grid { grid-column: 3; grid-row: 2; grid-template-columns: repeat(auto-fit,minmax(5rem,1fr)); }
  .compact .styles { grid-column: 2 / 4; grid-row: 3; }
  .compact.shape .grid { grid-column: 1 / -1; }
  .compact .actions { grid-column: 1 / -1; }
  .compact .field { font-size: 0.8rem; }
  .compact .field input, .compact .field select, .compact textarea { padding: 0.3rem 0.45rem; }
  .compact .button { padding: 0.3rem 0.75rem; font-size: 0.85rem; }
  @container (max-width: 850px) {
    .compact { grid-template-columns: repeat(2,minmax(0,1fr)); align-items: start; }
    .compact .wide, .compact .fonts, .compact .grid, .compact .styles, .compact .actions { grid-column: 1 / -1; grid-row: auto; }
  }
</style>
