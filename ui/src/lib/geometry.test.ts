import { describe, expect, it } from "vitest";
import {
  dashArray, elementBox, fontFamily, polygonPoints, regularPolygon, shapeTransform, textBounds, textDecoration,
  textLayout, viewBox,
} from "./geometry";
import type { ShapeConfig, TextConfig } from "./types";

const shape = (overrides: Partial<ShapeConfig> = {}): ShapeConfig => ({
  x: 1000, y: 2000, width: 4000, height: 2000, scale_basis_points: 10000, rotation_centidegrees: 0,
  fill: "#FF0000FF", border_color: "#000000FF", border_style: "solid", border_thickness: 100, ...overrides,
});
const text = (overrides: Partial<TextConfig> = {}): TextConfig => ({
  content: "Hello", font_families: ["Arial"], generic_fallback: "sans-serif", font_size: 2400,
  color: "#000000FF", x: 500, y: 300, ...overrides,
});

describe("geometry (centipixels)", () => {
  it("uses a centipixel viewBox", () => {
    expect(viewBox(1280, 720)).toBe("0 0 128000 72000");
  });

  it("scales and rotates shapes about their centre", () => {
    expect(shapeTransform(shape())).toBe("translate(3000 3000) rotate(0) scale(1) translate(-3000 -3000)");
    expect(shapeTransform(shape({ rotation_centidegrees: 4500, scale_basis_points: 15000 })))
      .toBe("translate(3000 3000) rotate(45) scale(1.5) translate(-3000 -3000)");
  });

  it("stretches regular polygons to fill their box", () => {
    const box = { x: 0, y: 0, width: 100, height: 100 };
    const triangle = regularPolygon(3, box);
    expect(triangle[0]).toEqual([50, 0]);
    expect(Math.max(...triangle.map(([, y]) => y))).toBe(100);
    expect(Math.min(...triangle.map(([x]) => x))).toBe(0);
    const hexagon = regularPolygon(6, box);
    expect(hexagon).toHaveLength(6);
    for (const [x, y] of hexagon) {
      expect(x).toBeGreaterThanOrEqual(0);
      expect(x).toBeLessThanOrEqual(100);
      expect(y).toBeGreaterThanOrEqual(0);
      expect(y).toBeLessThanOrEqual(100);
    }
  });

  it("builds polygon points per kind, with irregular vertices local to the origin", () => {
    expect(polygonPoints("rectangle", shape())).toBeNull();
    expect(polygonPoints("circle", shape({ width: 2000 }))).toBeNull();
    expect(polygonPoints("triangle", shape())?.split(" ")).toHaveLength(3);
    expect(polygonPoints("regular_polygon", shape({ sides: 5 }))?.split(" ")).toHaveLength(5);
    expect(polygonPoints("irregular_polygon", shape({ vertices: [[0, 0], [100, 0], [20, 50]] })))
      .toBe("1000,2000 1100,2000 1020,2050");
  });

  it("dashes borders by style and thickness", () => {
    expect(dashArray("solid", 100)).toBeUndefined();
    expect(dashArray("dashed", 0)).toBeUndefined();
    expect(dashArray("dashed", 100)).toBe("300 200");
    expect(dashArray("dotted", 100)).toBe("100 150");
  });

  it("lays out text lines from the top-left anchor", () => {
    const layout = textLayout(text({ content: "One\nTwo", line_spacing: 200, indentation: 300 }));
    expect(layout.anchor).toBe("start");
    expect(layout.lineHeight).toBe(2880 + 200);
    expect(layout.lines).toEqual([
      { text: "One", x: 800, dy: 2400 },
      { text: "Two", x: 500, dy: 3080 },
    ]);
    expect(textLayout(text({ align: "center" })).anchor).toBe("middle");
    expect(textLayout(text({ align: "right" })).anchor).toBe("end");
    expect(textLayout(text({ align: "justify" })).anchor).toBe("start");
  });

  it("approximates text bounds for the lock outline, respecting alignment", () => {
    const left = textBounds(text());
    expect(left.x).toBe(500);
    expect(left.width).toBeGreaterThan(0);
    expect(textBounds(text({ align: "center" })).x).toBe(500 - left.width / 2);
    expect(textBounds(text({ align: "right" })).x).toBe(500 - left.width);
    expect(elementBox({ element_id: "e", kind: "rectangle", version: 1, configuration: shape() }))
      .toEqual({ x: 1000, y: 2000, width: 4000, height: 2000 });
  });

  it("builds font stacks and decorations", () => {
    expect(fontFamily(text({ font_families: ["Inter", 'Bad"Name'], generic_fallback: "serif" })))
      .toBe('"Inter", "BadName", serif');
    expect(textDecoration(text())).toBeUndefined();
    expect(textDecoration(text({ underline: true, strikethrough: true }))).toBe("underline line-through");
  });
});
