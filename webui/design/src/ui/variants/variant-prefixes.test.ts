// A class under a variant nobody declares is never generated, and says nothing: `desktop:` stood on the follows' rows
// for `desk:`, and their desktop height was the phone's. Every prefixed class the sources write is read here by
// Tailwind itself, over the application's own theme.
import { __unstable__loadDesignSystem as loadDesignSystem } from "tailwindcss";
import { describe, expect, it } from "vitest";
// @ts-expect-error -- this project types no Node module; vitest runs in Node, and a CSS import reads empty here.
import { readFileSync } from "node:fs";
// @ts-expect-error -- the same.
import { createRequire } from "node:module";
// @ts-expect-error -- the same.
import { dirname } from "node:path";
// @ts-expect-error -- the same.
import { fileURLToPath } from "node:url";

const SOURCES = import.meta.glob<string>(
  ["../../**/*.ts", "../../**/*.tsx", "!../../**/*.test.ts", "!../../**/*.test.tsx"],
  { query: "?raw", import: "default", eager: true },
);

const THEME: string = fileURLToPath(new URL("../../styles/theme.css", import.meta.url));

// A comment writes CSS declarations (« position:relative »), which read as a class under a variant.
const COMMENTS = /\/\*[\s\S]*?\*\/|^\s*\/\/.*$/gm;

/** The prefixed class names the sources write: split on what ends a class, never on the quotes inside brackets. */
const CLASSES = [
  ...new Set(
    Object.values(SOURCES).flatMap((source) =>
      source.replace(COMMENTS, " ").split(/[\s"`]+/).map((one) => one.replace(/^'+|'+[,;)]*$/g, "")).filter((one) => one.includes(":")),
    ),
  ),
];

/** A class without its variants: what follows the last « : » outside brackets. */
function utility(name: string): string {
  let depth = 0;
  for (let at = name.length - 1; at >= 0; at -= 1) {
    if (name[at] === "]" || name[at] === ")") depth += 1;
    else if (name[at] === "[" || name[at] === "(") depth -= 1;
    else if (name[at] === ":" && depth === 0) return name.slice(at + 1);
  }
  return name;
}

/** Tailwind over the application's theme, its own stylesheets read from the package. */
async function design() {
  const require = createRequire(THEME);
  return loadDesignSystem(readFileSync(THEME, "utf8"), {
    base: dirname(THEME),
    loadStylesheet: async (id: string, base: string) => {
      const path: string = require.resolve(id === "tailwindcss" ? "tailwindcss/index.css" : id, { paths: [base] });
      return { path, base: dirname(path), content: readFileSync(path, "utf8") };
    },
  });
}

describe("the variants the classes are written under", () => {
  it("are all declared", async () => {
    const system = await design();
    const generated = (name: string) => system.candidatesToCss([name])[0] !== null;
    const prefixed = CLASSES.filter((name) => utility(name) !== name && generated(utility(name)));

    expect(prefixed.length).toBeGreaterThan(100);
    expect(prefixed.filter((name) => !generated(name))).toEqual([]);
  });
});
