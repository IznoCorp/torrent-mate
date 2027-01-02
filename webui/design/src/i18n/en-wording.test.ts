// The English catalogue read whole by people who read English (lot english-interface, 2027-01-02): what each kind of
// defect looked like. One word for one thing, the punctuation of English, and no word that only its builder knows.
import { describe, expect, it } from "vitest";
import EN from "./en.json";

/** Every string of the catalogue with its path, its placeholders' names taken out: they are the code's words. */
function leaves(node: unknown, path = ""): [string, string][] {
  if (typeof node === "string") return [[path, node.replace(/\{\{.*?\}\}/g, "{{}}")]];
  return Object.entries(node as Record<string, unknown>).flatMap(([key, one]) => leaves(one, path === "" ? key : `${path}.${key}`));
}

describe("the English catalogue", () => {
  it.each([
    ["French quotation marks", /[«»]/],
    ["a space inside quotation marks", /“\s|\s”/],
    ["a typographic apostrophe, where every other one is straight", /’/],
    ["a figure written the French way", /\d,\d(?!\d\d)|\d[\u00a0\u202f ]\d{3}\b/],
    ["« movie », the interface says « film »", /\bmovies?\b/i],
    ["« series », the interface says « show »", /(?<!-)\bseries\b/i],
    ["« medium » for a title", /\bmediums?\b(?! (confidence|priority))/i],
    ["« staging area », the interface says « sorting area »", /staging (area|folder)|staging director/i],
    ["« shelve », the interface says « file »", /\bshelv/i],
    ["« relaunch », the button says « Rerun »", /\brelaunch/i],
    ["« pass » for a run", /\b(next|last|this|each|every|whole|scheduled|automatic) pass(es)?\b/i],
    ["« command » for control", /\bcommanded\b|\bcommand (the|a) (television|device|player)/i],
    ["« sharing » for the seeding a tracker asks", /\bsharing (obligations?|rules|time|ratio)\b|\bbe shared\b(?!\.$)/i],
    ["word said twice in a row", /\b(\w{3,})s? \1s?\b/i],
  ])("holds no %s", (_, refused) => {
    expect(leaves(EN).filter(([, text]) => refused.test(text))).toEqual([]);
  });
});
