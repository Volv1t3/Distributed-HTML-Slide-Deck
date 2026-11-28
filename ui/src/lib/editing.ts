// Pure helpers for editing. The UI edits in pixels and degrees; the wire uses
// centipixels, centidegrees and basis points (ADR-005), so every conversion
// lives here where it can be tested.

import type { ShapeConfig, ShapeKind, TextConfig } from "./types";

export type NewElementKind = "text_box" | "rectangle" | "circle" | "triangle";

export const toCenti = (px: number): number => Math.round(px * 100);
export const fromCenti = (centi: number): number => Math.round(centi) / 100;

/** A new element, centred on the slide, that passes the server's validators. */
export function newElement(kind: NewElementKind, widthPx: number, heightPx: number):
  { kind: NewElementKind; configuration: TextConfig | ShapeConfig } {
  const cx = toCenti(widthPx / 2);
  const cy = toCenti(heightPx / 2);
  if (kind === "text_box") {
    return {
      kind,
      configuration: {
        content: "New text", font_families: ["Archivo"], generic_fallback: "sans-serif",
        font_size: 3200, color: "#14202BFF", x: cx - toCenti(80), y: cy - toCenti(20), z_index: 0, align: "left",
      },
    };
  }
  const side = toCenti(Math.min(widthPx, heightPx) / 4);
  const width = kind === "rectangle" ? Math.round(side * 1.6) : side;
  const shape: ShapeConfig = {
    x: cx - Math.round(width / 2), y: cy - Math.round(side / 2), width, height: side,
    scale_basis_points: 10000, rotation_centidegrees: 0,
    fill: kind === "circle" ? "#C2368AFF" : kind === "triangle" ? "#E0A100FF" : "#1F5BD6FF",
    border_color: "#14202BFF", border_style: "solid", border_thickness: 200, z_index: 0,
  };
  // The model requires triangles to say they have three sides.
  if (kind === "triangle") shape.sides = 3;
  return { kind, configuration: shape };
}

/** Only the fields that changed, so a save never rewrites what another user just set. */
export function diffPatch<T extends object>(original: T, edited: T): Partial<T> {
  const patch: Partial<T> = {};
  for (const key of Object.keys(edited) as (keyof T)[]) {
    if (JSON.stringify(edited[key]) !== JSON.stringify(original[key])) patch[key] = edited[key];
  }
  return patch;
}

/** `#RRGGBBAA` (model) → `#rrggbb` for a colour input. */
export function toColorInput(hex: string): string {
  return `#${hex.slice(1, 7).toLowerCase()}`;
}

/** Colour input `#rrggbb` → `#RRGGBBAA`, keeping the original alpha. */
export function fromColorInput(value: string, original = "#000000FF"): string {
  const alpha = original.length === 9 ? original.slice(7, 9) : "FF";
  return `#${value.slice(1, 7)}${alpha}`.toUpperCase();
}

/** Move one slide left (-1) or right (+1); null when it cannot move. */
export function moveSlide(slideIds: string[], slideId: string, direction: -1 | 1): string[] | null {
  const index = slideIds.indexOf(slideId);
  const target = index + direction;
  if (index < 0 || target < 0 || target >= slideIds.length) return null;
  const next = [...slideIds];
  [next[index], next[target]] = [next[target], next[index]];
  return next;
}

export function isShapeKind(kind: string): kind is ShapeKind {
  return !["heading", "subtitle", "text_box"].includes(kind);
}

// ---- property panel forms (display units) ----------------------------------

export interface TextForm {
  content: string;
  /** Preferred families, comma-separated, tried in order before the fallback. */
  fontFamilies: string;
  genericFallback: TextConfig["generic_fallback"];
  fontSizePx: number;
  color: string;
  xPx: number;
  yPx: number;
  bold: boolean;
  italic: boolean;
  underline: boolean;
  strikethrough: boolean;
  align: NonNullable<TextConfig["align"]>;
}

export interface ShapeForm {
  xPx: number;
  yPx: number;
  widthPx: number;
  heightPx: number;
  rotationDeg: number;
  scalePercent: number;
  fill: string;
  borderColor: string;
  borderStyle: ShapeConfig["border_style"];
  borderPx: number;
}

export function textToForm(config: TextConfig): TextForm {
  return {
    content: config.content, fontFamilies: config.font_families.join(", "),
    genericFallback: config.generic_fallback,
    fontSizePx: fromCenti(config.font_size), color: toColorInput(config.color),
    xPx: fromCenti(config.x), yPx: fromCenti(config.y), bold: !!config.bold, italic: !!config.italic,
    underline: !!config.underline, strikethrough: !!config.strikethrough, align: config.align ?? "left",
  };
}

export function textFromForm(form: TextForm, original: TextConfig): TextConfig {
  const edited: TextConfig = {
    ...original, content: form.content, font_families: parseFontFamilies(form.fontFamilies),
    generic_fallback: form.genericFallback, font_size: toCenti(form.fontSizePx),
    color: fromColorInput(form.color, original.color), x: toCenti(form.xPx), y: toCenti(form.yPx),
  };
  // Optional style fields may be absent (meaning the default); set them only when the
  // effective value changes, so a save never rewrites a style the user did not touch.
  const optional = { bold: false, italic: false, underline: false, strikethrough: false, align: "left" } as const;
  for (const key of Object.keys(optional) as (keyof typeof optional)[]) {
    if (form[key] !== (original[key] ?? optional[key])) (edited as unknown as Record<string, unknown>)[key] = form[key];
  }
  return edited;
}

/** Squares and circles must keep equal width and height. */
export function keepsAspect(kind: string): boolean {
  return kind === "square" || kind === "circle";
}

export function shapeToForm(config: ShapeConfig): ShapeForm {
  return {
    xPx: fromCenti(config.x), yPx: fromCenti(config.y), widthPx: fromCenti(config.width),
    heightPx: fromCenti(config.height), rotationDeg: config.rotation_centidegrees / 100,
    scalePercent: config.scale_basis_points / 100, fill: toColorInput(config.fill),
    borderColor: toColorInput(config.border_color), borderStyle: config.border_style,
    borderPx: fromCenti(config.border_thickness),
  };
}

export function shapeFromForm(kind: string, form: ShapeForm, original: ShapeConfig): ShapeConfig {
  const width = Math.max(1, toCenti(form.widthPx));
  const rotation = ((Math.round(form.rotationDeg * 100) % 36000) + 36000) % 36000;
  return {
    ...original, x: toCenti(form.xPx), y: toCenti(form.yPx), width,
    height: keepsAspect(kind) ? width : Math.max(1, toCenti(form.heightPx)),
    rotation_centidegrees: rotation, scale_basis_points: Math.max(0, Math.round(form.scalePercent * 100)),
    fill: fromColorInput(form.fill, original.fill), border_color: fromColorInput(form.borderColor, original.border_color),
    border_style: form.borderStyle, border_thickness: Math.max(0, toCenti(form.borderPx)),
  };
}

/** "Inter, 'Helvetica Neue'" → ["Inter", "Helvetica Neue"]; the model allows 16 names of up to 120 characters. */
export function parseFontFamilies(text: string): string[] {
  return text.split(",")
    .map((name) => name.trim().replace(/^["']|["']$/g, "").trim())
    .filter((name) => name.length > 0)
    .map((name) => name.slice(0, 120))
    .slice(0, 16);
}
