// A kind and a tone `actionButton` holds no colours for compile, and the button
// falls back to the browser's grey under the page's own text: near-white on
// near-white in the dark theme. Every pair the sources ask for is read here.
import { describe, expect, it } from "vitest";
import { actionButton } from "./controls";

const SOURCES = import.meta.glob<string>(
  ["../../**/*.ts", "../../**/*.tsx", "!../../**/*.test.ts", "!../../**/*.test.tsx"],
  { query: "?raw", import: "default", eager: true },
);

type Asked = NonNullable<Parameters<typeof actionButton>[0]>;

/** Every `kind` and `tone` a source writes as literals, a condition's two sides included. */
const PAIRS = [
  ...new Set(
    Object.values(SOURCES).flatMap((source) =>
      [...source.matchAll(/actionButton\(\{ kind: "(\w+)"(?:, tone: ([^,}]*))?(?:, size: "\w+")? \}\)/g)].flatMap(([, kind, tone]) =>
        [...(tone ?? '"plain"').matchAll(/"(\w+)"/g)].map(([, one]) => `${kind} ${one}`),
      ),
    ),
  ),
].sort();

describe("the colours of a button", () => {
  it("finds the buttons it reads", () => {
    expect(PAIRS.length).toBeGreaterThan(7);
  });

  it.each(PAIRS)("%s names its background and its text", (pair) => {
    const [kind, tone] = pair.split(" ");
    const classes = actionButton({ kind, tone } as Asked).split(" ");
    expect(classes.some((one) => /^(bg-|\[background:)/.test(one))).toBe(true);
    expect(classes.some((one) => /^text-(?!center$|\d)/.test(one))).toBe(true);
  });
});
