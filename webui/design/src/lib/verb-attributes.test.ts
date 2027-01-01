// No element carries a verb's attribute unless a tap on it is that verb.
//
// WHAT MAKES THIS NON-VACUOUS. The tap registry walks up from the point tapped and runs the first registered verb it
// finds among the `data-*` attributes. The provisional password's form carried `data-account`, the avatar's verb: a tap
// in its field or on its button opened the reader's own panel over it, and no password could be set (dev, 2026-12-26).
// Every verb registered in the sources is read, and every container that carries one is named.
import { describe, expect, it } from "vitest";

const SOURCES = import.meta.glob<string>(["../**/*.ts", "../**/*.tsx", "!../**/*.test.ts", "!../**/*.test.tsx", "!../**/*.d.ts"], {
  query: "?raw", import: "default", eager: true,
});
/** What a tap lands on: a control. Any other element holds controls, and answers for them. */
const CONTAINERS = /<\s*(form|li|ul|ol|div|section|article|fieldset|label|p|h[1-6]|table|tr|td)\b/;
/** The containers whose whole surface is the control: a tap anywhere in them is the verb. */
const WHOLE: ReadonlySet<string> = new Set([
  // A CARD OF DÉCOUVRIR opens its medium wherever it is tapped; its own buttons carry their verbs below it.
  "../features/acquisition/discover-cards.ts <article> data-panel",
  // A POSTER OF A LIST holds its link alone, which a fence keeps to itself: the panel is the long press's.
  "../ui/marked-poster.tsx <div> data-panel",
  // A ROW OF « À VENIR » is a card: its poster opens the sheet, all the rest its panel.
  "../features/explore/title-list.tsx <div> data-panel",
]);

const files = Object.entries(SOURCES).map(([name, text]) => ({ name, text }));
const verbs = new Set(files.flatMap(({ text }) => [...text.matchAll(/registerVerb\(\s*"([^"]+)"/g)].map((found) => found[1])));

/** The containers that carry a registered verb's attribute, as `file <tag> data-verb`. */
const carriers = files.flatMap(({ name, text }) =>
  [...text.matchAll(/<([a-z][a-z0-9]*)\b((?:[^<>]|=>|<[^>]*>)*?)>/g)]
    .filter((element) => CONTAINERS.test(`<${element[1]} `))
    .flatMap((element) => [...element[2].matchAll(/\bdata-([a-z][a-z-]*)(?==)/g)]
      .filter((attribute) => verbs.has(attribute[1]))
      .map((attribute) => `${name} <${element[1]}> data-${attribute[1]}`)));

describe("the attributes of forms, rows and panels", () => {
  it("are read against the verbs really registered", () => {
    expect(verbs.has("account")).toBe(true);
    expect(verbs.size).toBeGreaterThan(100);
  });

  it("name no registered verb", () => {
    expect(carriers.filter((one) => !WHOLE.has(one))).toEqual([]);
  });
});
