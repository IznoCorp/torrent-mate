// The words the interface stopped using (rehearsal of a month of use, 2026-12-30), which no string takes back:
// « re-scraper » is the engine's word for an act a person calls refreshing or identifying again; « superviseur » is
// named « Moteur » by Système; « n'insiste plus » and « l'arrêt des recherches » described a request dropped for its
// age, which never happens: the setting says when a season is searched episode by episode.
import { describe, expect, it } from "vitest";
import FR from "./fr.json";

/** Every string of a catalogue, with its path. */
function leaves(node: unknown, path = ""): [string, string][] {
  if (typeof node === "string") return [[path, node]];
  return Object.entries(node as Record<string, unknown>).flatMap(([key, one]) => leaves(one, path === "" ? key : `${path}.${key}`));
}

describe("the French catalogue", () => {
  it.each([
    [/re-?scrap/i], // french-ok: a word looked for
    [/superviseur/i], // french-ok: a word looked for
    [/aucun suivi créé|→ Acquisitions/], // french-ok: words looked for
    [/n'insiste plus|l'arrêt des recherches/], // french-ok: words looked for
  ])("says %s nowhere", (words) => {
    expect(leaves(FR).filter(([, said]) => words.test(said))).toEqual([]);
  });
});
