// The French catalogue is what the operator reads: no word of the code in it. A table or a key
// name (`repair_queue`, `release_id`), the English « provider » (the interface says
// « fournisseur ») or an internal reference (« (A7) ») on screen is a developer talking to a
// developer. This test reads every leaf of `fr.json` for them.
import { describe, expect, it } from "vitest";
import FR from "./fr.json";

/**
 * Every string leaf of a catalogue, keyed by its dotted path.
 *
 * @param node A subtree of the catalogue.
 * @param path The key path down to it.
 * @returns The `[path, text]` pairs under it, in file order.
 */
function texts(node: unknown, path: string): [string, string][] {
  if (typeof node === "string") return [[path, node]];
  if (node === null || typeof node !== "object") return [];
  return Object.entries(node).flatMap(([key, child]) => texts(child, path ? `${path}.${key}` : key));
}

// What the reader sees of a leaf: placeholders are filled by the code, and a route is not a sentence.
const prose = texts(FR, "")
  .filter(([, text]) => !text.startsWith("/"))
  .map(([path, text]): [string, string] => [path, text.replace(/\{\{\w+\}\}/g, "")]);

// The settings' own key names are shown as the key of a setting (« Chercher … par le nom de sa clé »).
const SETTINGS_KEYS = /^(settings\.|screens\.settings\.(keys|help|descriptions)\.)/;

describe("fr.json wording", () => {
  it("never says « provider », the interface says « fournisseur »", () => {
    const found = prose.filter(([path, text]) => !SETTINGS_KEYS.test(path) && /\bproviders?\b/i.test(text));
    expect(found).toEqual([]);
  });

  // ONE NAME PER THING (preprod reading, 2026-12-26): the removal dialog and the server's sentences said
  // « bibliothèque » where every screen says « médiathèque ».
  it("never says « bibliothèque », the interface says « médiathèque »", () => {
    const found = prose.filter(([, text]) => /biblioth[èe]que/i.test(text)); // french-ok: the word the catalogue must not hold
    expect(found).toEqual([]);
  });

  it("shows no table, column or key name, and no internal reference", () => {
    const found = prose.filter(
      ([path, text]) => !SETTINGS_KEYS.test(path) && (/\b[a-z]+_[a-z_]+\b/.test(text) || /\([A-Z]\d+\)/.test(text)),
    );
    expect(found).toEqual([]);
  });
});
