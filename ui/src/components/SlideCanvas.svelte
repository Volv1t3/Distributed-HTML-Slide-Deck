<script lang="ts">
  import { accountTone } from "../lib/accounts";
  import {
    dashArray, elementBox, fontFamily, isText, polygonPoints, shapeTransform, textDecoration, textLayout, viewBox,
  } from "../lib/geometry";
  import type { PendingKind } from "../lib/pending";
  import type { LockView, ShapeConfig, Slide, SlideElement } from "../lib/types";

  let {
    widthPx, heightPx, slide, locks, editable = false, selectedId = null, pending = new Map(),
    onSelect = () => {}, onMove = () => {},
  }: {
    widthPx: number;
    heightPx: number;
    slide: Slide;
    locks: Record<string, LockView>;
    editable?: boolean;
    selectedId?: string | null;
    /** Elements with unsent journaled changes, drawn over committed state. */
    pending?: Map<string, PendingKind>;
    onSelect?: (elementId: string | null) => void;
    /** A finished drag, in centipixels. */
    onMove?: (elementId: string, dx: number, dy: number) => void;
  } = $props();

  // Lock labels and outlines are sized to the slide so they stay legible when it is scaled down.
  const unit = $derived(heightPx * 100 * 0.01);
  let svg: SVGSVGElement | undefined = $state();
  let drag = $state<{ id: string; startX: number; startY: number; dx: number; dy: number } | null>(null);

  function lockLabel(lock: LockView): string {
    if (lock.mine) return "You";
    return lock.holder ? lock.holder.first_name : "Another client";
  }

  function point(event: PointerEvent): { x: number; y: number } {
    const matrix = svg?.getScreenCTM()?.inverse();
    if (!svg || !matrix) return { x: 0, y: 0 };
    const p = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix);
    return { x: p.x, y: p.y };
  }

  function pointerDown(event: PointerEvent, element: SlideElement): void {
    if (!editable) return;
    event.stopPropagation();
    if (pending.get(element.element_id) === "create") return; // not in the cluster yet: nothing to lock
    if (element.element_id !== selectedId) {
      onSelect(element.element_id);
      return;
    }
    const start = point(event);
    drag = { id: element.element_id, startX: start.x, startY: start.y, dx: 0, dy: 0 };
    (event.currentTarget as Element).setPointerCapture(event.pointerId);
  }

  function pointerMove(event: PointerEvent): void {
    if (!drag) return;
    const now = point(event);
    // Snap to whole pixels (100 centipixels) so dragged positions stay readable.
    const snap = (value: number) => Math.round(value / 100) * 100;
    drag = { ...drag, dx: snap(now.x - drag.startX), dy: snap(now.y - drag.startY) };
  }

  function pointerUp(): void {
    if (!drag) return;
    const { id, dx, dy } = drag;
    drag = null;
    // Ignore clicks that barely moved (under ~3px at slide scale).
    if (Math.abs(dx) + Math.abs(dy) > 300) onMove(id, dx, dy);
  }

  function keyDown(event: KeyboardEvent, element: SlideElement): void {
    if (!editable) return;
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onSelect(element.element_id);
    } else if (event.key === "Escape") {
      onSelect(null);
    }
  }

  /** Button semantics only when the slide is editable; a read-only slide is one image. */
  function interactive(element: SlideElement, holder: string | null): Record<string, unknown> {
    if (!editable) return {};
    const name = element.kind.replace("_", " ");
    return {
      role: "button",
      tabindex: 0,
      "aria-label": holder ? `${name}, being edited by ${holder}` : name,
      "aria-pressed": element.element_id === selectedId,
    };
  }

  function offset(id: string): string | undefined {
    return drag && drag.id === id ? `translate(${drag.dx} ${drag.dy})` : undefined;
  }
</script>

<svg
  bind:this={svg}
  class="canvas"
  class:editable
  viewBox={viewBox(widthPx, heightPx)}
  role={editable ? "application" : "img"}
  aria-label={`Slide with ${slide.elements.length} element${slide.elements.length === 1 ? "" : "s"}`}
  onpointerdown={(event) => editable && (event.target as Element).hasAttribute("data-background") && onSelect(null)}
  onpointermove={pointerMove}
  onpointerup={pointerUp}
>
  <rect data-background x="0" y="0" width={widthPx * 100} height={heightPx * 100} fill={slide.metadata.background} />

  {#each slide.elements as element (element.element_id)}
    {@const lock = locks[element.element_id]}
    {@const box = elementBox(element)}
    {@const lockedByOther = !!lock && !lock.mine}
    <g
      class="element"
      class:grab={editable && element.element_id === selectedId}
      class:blocked={editable && lockedByOther}
      class:pending={pending.has(element.element_id)}
      class:pending-delete={pending.get(element.element_id) === "delete"}
      transform={offset(element.element_id)}
      {...interactive(element, lockedByOther ? lockLabel(lock) : null)}
      onpointerdown={(event) => pointerDown(event, element)}
      onkeydown={(event) => keyDown(event, element)}
    >
      {#if isText(element)}
        {@const config = element.configuration}
        {@const layout = textLayout(config)}
        <text
          x={config.x}
          y={config.y}
          fill={config.color}
          font-size={config.font_size}
          font-family={fontFamily(config)}
          font-weight={config.bold || element.kind === "heading" ? 700 : 400}
          font-style={config.italic ? "italic" : undefined}
          text-decoration={textDecoration(config)}
          text-anchor={layout.anchor}
        >
          {#each layout.lines as line, index (index)}<tspan x={line.x} dy={line.dy}>{line.text || " "}</tspan>{/each}
        </text>
        <!-- An invisible hit area so short text is easy to click. -->
        <rect x={box.x} y={box.y} width={box.width} height={box.height} fill="transparent" />
      {:else}
        {@const config = element.configuration as ShapeConfig}
        {@const points = polygonPoints(element.kind, config)}
        <g transform={shapeTransform(config)}>
          {#if points}
            <polygon
              {points}
              fill={config.fill}
              stroke={config.border_color}
              stroke-width={config.border_thickness}
              stroke-dasharray={dashArray(config.border_style, config.border_thickness)}
            />
          {:else if element.kind === "circle"}
            <ellipse
              cx={config.x + config.width / 2}
              cy={config.y + config.height / 2}
              rx={config.width / 2}
              ry={config.height / 2}
              fill={config.fill}
              stroke={config.border_color}
              stroke-width={config.border_thickness}
              stroke-dasharray={dashArray(config.border_style, config.border_thickness)}
            />
          {:else}
            <rect
              x={config.x}
              y={config.y}
              width={config.width}
              height={config.height}
              fill={config.fill}
              stroke={config.border_color}
              stroke-width={config.border_thickness}
              stroke-dasharray={dashArray(config.border_style, config.border_thickness)}
            />
          {/if}
        </g>
      {/if}

      {#if pending.has(element.element_id)}
        <g class="pending-mark" transform={isText(element) ? undefined : shapeTransform(element.configuration as ShapeConfig)}>
          <rect
            x={box.x - unit * 2}
            y={box.y - unit * 2}
            width={box.width + unit * 4}
            height={box.height + unit * 4}
            fill="none"
            stroke-width={unit * 0.5}
            stroke-dasharray={`${unit} ${unit}`}
          />
          <text x={box.x - unit * 2} y={box.y + box.height + unit * 5.5} font-size={unit * 3}>
            {pending.get(element.element_id) === "delete" ? "Delete not sent" : "Not sent"}
          </text>
        </g>
      {/if}

      {#if lock}
        {@const tone = lock.holder ? accountTone(lock.holder.email) : "neutral"}
        <g
          class={`lock tone-${tone}`}
          transform={isText(element) ? undefined : shapeTransform(element.configuration as ShapeConfig)}
        >
          <rect
            x={box.x - unit}
            y={box.y - unit}
            width={box.width + unit * 2}
            height={box.height + unit * 2}
            fill="none"
            stroke-width={unit * 0.6}
            stroke-dasharray={lock.mine ? undefined : `${unit * 2} ${unit}`}
          />
          <text x={box.x - unit} y={box.y - unit * 1.8} font-size={unit * 3.2}>{lockLabel(lock)}</text>
        </g>
      {/if}
    </g>
  {/each}
</svg>

<style>
  .canvas {
    display: block;
    width: 100%;
    height: auto;
    border-radius: 4px;
    box-shadow: 0 0 0 1.5px var(--rule), 0 6px 18px -10px rgb(20 32 43 / 0.45);
    background: var(--surface);
    touch-action: none;
  }
  .editable .element { cursor: pointer; }
  .editable .element.grab { cursor: grab; }
  .editable .element.blocked { cursor: not-allowed; }
  .element:focus-visible { outline: none; }
  .element:focus-visible > :first-child { filter: drop-shadow(0 0 60px var(--ink)); }
  .element.pending-delete > :first-child { opacity: 0.3; }
  .pending-mark { pointer-events: none; }
  .pending-mark rect { stroke: var(--graphite); }
  .pending-mark text { fill: var(--graphite); font-family: var(--mono); }
  .lock { pointer-events: none; }
  .lock rect { stroke: var(--tone); }
  .lock text {
    fill: var(--tone);
    font-family: var(--display);
    font-stretch: 118%;
    font-weight: 700;
  }
</style>
