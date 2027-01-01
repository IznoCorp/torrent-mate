// One word for one thing, and none that only its builder understands (campaign 2027-01-01, E.md F7).
import { describe, expect, it } from "vitest";
import FR from "./fr.json";

const at = (path: string): string =>
  path.split(".").reduce<unknown>((node, key) => (node as Record<string, unknown>)[key], FR) as string;

/** Every string of the catalogue. */
const all = (node: unknown): string[] =>
  typeof node === "string" ? [node] : Object.values(node as Record<string, unknown>).flatMap(all);

describe("one word for one thing", () => {
  it("never says « seeders », the interface says « sources »", () => {
    expect(all(FR).filter((text) => /(?<!\{\{)\bseeders?\b/i.test(text))).toEqual([]);
  });

  it("never says « de seed », the interface says « de partage »", () => {
    expect(all(FR).filter((text) => /\bde seed\b/i.test(text))).toEqual([]);
  });

  it("calls what another search would take a release, never « une autre version »", () => {
    for (const path of ["screens.acquisition.todoReplaceFoot", "panels.journey.audioReplace", "verbs.audio.replaceNext"])
      expect(at(path)).not.toMatch(/autre version/i); // french-ok: the words that must be gone
  });

  it("names nothing by the engine's own words", () => {
    expect(all(FR).filter((text) => /amorce|tunnel/i.test(text))).toEqual([]); // french-ok: the words that must be gone
  });

  it("says what RWK is where it first shows outside its tab", () => {
    expect(at("screens.torrents.ratioKept")).toContain("ratio");
  });
});
