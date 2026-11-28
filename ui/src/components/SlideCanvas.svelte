<script lang="ts">
  import { accountTone } from "../lib/accounts";
  import {
    dashArray, elementBox, fontFamily, isText, polygonPoints, shapeTransform, textDecoration, textLayout, viewBox,
  } from "../lib/geometry";
  import type { LockView, ShapeConfig, Slide } from "../lib/types";

  let {
    widthPx, heightPx, slide, locks,
  }: { widthPx: number; heightPx: number; slide: Slide; locks: Record<string, LockView> } = $props();

  // Lock labels and outlines are sized to the slide so they stay legible when it is scaled down.
  const unit = $derived(heightPx * 100 * 0.01);

  function lockLabel(lock: LockView): string {
    if (lock.mine) return "You";
    return lock.holder ? lock.holder.first_name : "Another client";
  }
</script>

<svg
  class="canvas"
  viewBox={viewBox(widthPx, heightPx)}
  role="img"
  aria-label={`Slide with ${slide.elements.length} element${slide.elements.length === 1 ? "" : "s"}`}
>
  <rect x="0" y="0" width={widthPx * 100} height={heightPx * 100} fill={slide.metadata.background} />

  {#each slide.elements as element (element.element_id)}
    {@const lock = locks[element.element_id]}
    {@const box = elementBox(element)}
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
  }
  .lock rect { stroke: var(--tone); }
  .lock text {
    fill: var(--tone);
    font-family: var(--display);
    font-stretch: 118%;
    font-weight: 700;
  }
</style>
