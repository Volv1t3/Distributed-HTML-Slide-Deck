// Pure rendering geometry for slide elements. Every length is in centipixels
// (100 per pixel), rotation in centidegrees and scale in basis points
// (10000 = 100%), per ADR-005 and the Stage B spec. The canvas uses a
// centipixel viewBox, so values are drawn without conversion.

import type { ShapeConfig, SlideElement, TextConfig, TextKind } from "./types";

export const CENTI = 100;
const TEXT_KINDS: ReadonlySet<string> = new Set<TextKind>(["heading", "subtitle", "text_box"]);

export interface Box { x: number; y: number; width: number; height: number }

export function isText(element: SlideElement): element is Extract<SlideElement, { kind: TextKind }> {
  return TEXT_KINDS.has(element.kind);
}

export function viewBox(widthPx: number, heightPx: number): string {
  return `0 0 ${widthPx * CENTI} ${heightPx * CENTI}`;
}

/** Scale and rotate about the shape's centre, as one SVG transform. */
export function shapeTransform(config: ShapeConfig): string {
  const cx = config.x + config.width / 2;
  const cy = config.y + config.height / 2;
  const scale = config.scale_basis_points / 10000;
  const degrees = config.rotation_centidegrees / 100;
  return `translate(${cx} ${cy}) rotate(${degrees}) scale(${scale}) translate(${-cx} ${-cy})`;
}

/** Vertices of a regular n-gon (first vertex at the top), stretched to fill the box. */
export function regularPolygon(sides: number, box: Box): [number, number][] {
  const unit = Array.from({ length: sides }, (_, i): [number, number] => {
    const angle = -Math.PI / 2 + (2 * Math.PI * i) / sides;
    return [Math.cos(angle), Math.sin(angle)];
  });
  const xs = unit.map(([x]) => x);
  const ys = unit.map(([, y]) => y);
  const [minX, maxX, minY, maxY] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  return unit.map(([ux, uy]) => [
    round(box.x + ((ux - minX) / (maxX - minX)) * box.width),
    round(box.y + ((uy - minY) / (maxY - minY)) * box.height),
  ]);
}

/** SVG `points` for polygon kinds, or null for kinds drawn as rect/ellipse. */
export function polygonPoints(kind: string, config: ShapeConfig): string | null {
  const box = { x: config.x, y: config.y, width: config.width, height: config.height };
  let points: [number, number][];
  if (kind === "triangle") points = regularPolygon(3, box);
  else if (kind === "regular_polygon") points = regularPolygon(config.sides ?? 3, box);
  else if (kind === "irregular_polygon") {
    // Irregular vertices are local to the element origin.
    points = (config.vertices ?? []).map(([vx, vy]) => [config.x + vx, config.y + vy]);
  } else return null;
  return points.map(([x, y]) => `${x},${y}`).join(" ");
}

export function dashArray(style: ShapeConfig["border_style"], thickness: number): string | undefined {
  if (thickness <= 0 || style === "solid") return undefined;
  return style === "dashed" ? `${thickness * 3} ${thickness * 2}` : `${thickness} ${thickness * 1.5}`;
}

export function fontFamily(config: TextConfig): string {
  const quoted = config.font_families.map((family) => `"${family.replace(/"/g, "")}"`);
  return [...quoted, config.generic_fallback].join(", ");
}

export function textDecoration(config: TextConfig): string | undefined {
  const parts = [config.underline && "underline", config.strikethrough && "line-through"].filter(Boolean);
  return parts.length ? parts.join(" ") : undefined;
}

export interface TextLine { text: string; x: number; dy: number }

/**
 * Text has an anchor point but no width, so alignment is relative to `x`.
 * The first line's baseline sits one font size below `y`; indentation
 * applies to the first line, like a paragraph indent.
 */
export function textLayout(config: TextConfig): { anchor: "start" | "middle" | "end"; lines: TextLine[]; lineHeight: number } {
  const anchor = config.align === "center" ? "middle" : config.align === "right" ? "end" : "start";
  const lineHeight = Math.round(config.font_size * 1.2) + (config.line_spacing ?? 0);
  const lines = config.content.split("\n").map((text, index) => ({
    text,
    x: config.x + (index === 0 ? config.indentation ?? 0 : 0),
    dy: index === 0 ? config.font_size : lineHeight,
  }));
  return { anchor, lines, lineHeight };
}

/** Approximate box around text, used for the lock outline. */
export function textBounds(config: TextConfig): Box {
  const { anchor, lines, lineHeight } = textLayout(config);
  const longest = Math.max(1, ...lines.map((line) => line.text.length));
  const width = Math.round(longest * config.font_size * 0.56) + (config.indentation ?? 0);
  const height = config.font_size + lineHeight * (lines.length - 1) + Math.round(config.font_size * 0.25);
  const left = anchor === "middle" ? config.x - width / 2 : anchor === "end" ? config.x - width : config.x;
  return { x: left, y: config.y, width, height };
}

/** Box an outline should trace, before the shape's own transform. */
export function elementBox(element: SlideElement): Box {
  if (isText(element)) return textBounds(element.configuration);
  const { x, y, width, height } = element.configuration as ShapeConfig;
  return { x, y, width, height };
}

function round(value: number): number {
  return Math.round(value * 100) / 100;
}
