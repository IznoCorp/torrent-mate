// One word per thing: « classement » is the ranking of releases, « rangé » the filing of a medium.
//
// The « Remplacer » dialog said « jusqu'au classement de la nouvelle » two lines above « votre profil et votre
// classement seuls » (preprod reading of 2026-12-26): a reader took the first for « until the new one is ranked ».
import { describe, expect, it } from "vitest";
import FR from "../../i18n/fr.json";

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

describe("the filing of a medium", () => {
  it("is never called « classement », which names the ranking of releases", () => {
    const found = texts(FR, "").filter(([, text]) => /jusqu'au classement/i.test(text)); // french-ok: the wording the catalogue must not hold
    expect(found).toEqual([]);
  });

  it("is said « rangée » in the replacement dialog", () => {
    const stays = texts(FR, "").filter(([path]) => path.endsWith(".staysUntilFiled"));
    expect(stays).toHaveLength(1);
    expect(stays[0][1]).toMatch(/rangée/); // french-ok: the word the dialog must hold
  });
});
