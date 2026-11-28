// ADR-005: renderers try each preferred family before the generic fallback and
// tell the user when fallback happens. Browsers do not list installed fonts, so
// availability is detected by comparing text widths against generic families.

const SAMPLE = "mmmmmmmmmmlli1WQ@";
const BASES = ["monospace", "serif", "sans-serif"] as const;
const cache = new Map<string, boolean>();

export function fontAvailable(family: string): boolean {
  const known = cache.get(family);
  if (known !== undefined) return known;
  if (typeof document === "undefined") return true;
  const context = document.createElement("canvas").getContext("2d");
  if (!context) return true;
  const width = (font: string) => {
    context.font = `72px ${font}`;
    return context.measureText(SAMPLE).width;
  };
  const quoted = `"${family.replace(/"/g, "")}"`;
  const available = BASES.some((base) => width(`${quoted}, ${base}`) !== width(base));
  cache.set(family, available);
  return available;
}

/** The first preferred family this browser has, or null when it falls back to the generic family. */
export function resolvedFamily(families: string[]): string | null {
  return families.find((family) => fontAvailable(family)) ?? null;
}
