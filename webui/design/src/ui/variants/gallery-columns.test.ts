// The columns of the gallery, read off its classes at a width of the port: a phone's stay as they were, and past
// eight a wider screen draws more posters instead of larger ones (16 at 1920 as at 2560 before).
import { describe, expect, it } from "vitest";
import { posterGrid } from "./tile";

// `gap-5`, in pixels (`styles/theme.css`, `--spacing-5`).
const GAP = 10;

/** The columns drawn in a gallery that wide: the last rule whose container width it reaches. */
function columns(width: number): number {
  const rules = [...posterGrid().matchAll(/(?:@min-\[(\d+)px\]\/port:)?grid-cols-\[repeat\(([\w-]+),minmax\((\w+),1fr\)\)\]/g)];
  const [, , count, min] = rules.filter(([, from]) => width >= Number(from ?? 0)).at(-1) as RegExpMatchArray;
  return count === "auto-fill" ? Math.floor((width + GAP) / (parseInt(min as string, 10) + GAP)) : Number(count);
}

describe("the columns of the gallery", () => {
  it.each([[362, 3], [500, 4], [700, 5], [900, 6], [1200, 7], [1300, 8]])("are, %i px wide, %i", (width, count) => {
    expect(columns(width)).toBe(count);
  });

  it.each([[1660, 10], [2300, 14]])("go on past eight at %i px: %i", (width, count) => {
    expect(columns(width)).toBe(count);
  });
});
