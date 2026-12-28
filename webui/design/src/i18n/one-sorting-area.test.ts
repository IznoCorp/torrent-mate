// The folder the downloads pass through has ONE name in the interface: Réglages called it by three (preprod, 2026-12-28).
import { describe, expect, it } from "vitest";
import en from "./en.json";
import fr from "./fr.json";

/** Every sentence of a catalogue, by its key. */
function sentences(node: unknown, key = ""): [string, string][] {
  return typeof node === "string" ? [[key, node]]
    : Object.entries(node as Record<string, unknown>).flatMap(([name, held]) => sentences(held, key === "" ? name : `${key}.${name}`));
}

/** The sentences that name the environment called staging, never the folder. */
const ENVIRONMENT = /\bbuild\b|instance/i;

describe("the name of the sorting area", () => {
  it("is never « transit » nor « staging » in French", () => {
    const other = sentences(fr).filter(([, words]) => /\b(transit|staging)\b/i.test(words) && !ENVIRONMENT.test(words));
    expect(other).toEqual([]);
  });

  it("is the one name in the three rows of Réglages", () => {
    const rows = sentences(fr).filter(([key]) => /(^|\.)(staging_dir|staging_dirs|paths\.staging_dir)$/.test(key)).map(([, words]) => words);
    expect(rows.length).toBeGreaterThanOrEqual(3);
    for (const words of rows) expect(words.toLowerCase()).toContain("zone de tri");
  });

  it("is one name in English too", () => {
    const other = sentences(en).filter(([, words]) => /\b(transit|staging)\b/i.test(words) && !ENVIRONMENT.test(words));
    expect(other).toEqual([]);
  });
});
