// TorrentMate is read by people who live elsewhere, each at their own address (the operator, 2027-01-01): a text that
// says « chez vous », the home or the household is wrong for most of them. The library is « la médiathèque », never
// the reader's; what plays on the server's own network is « en local ».
import { describe, expect, it } from "vitest";
import english from "./en.json";
import french from "./fr.json";

const FRENCH = /chez (vous|toi|moi|nous)\b|\bmaison\b|\bfoyer\b|\bdomicile\b|\b(votre|ta|ma) médiathèque|vous possédez|sans le posséder|vos fichiers|fichiers? à vous/i; // french-ok: the words refused
const ENGLISH = /\bhousehold\b|(at|from|your) home\b(?! screen)|\b(your|my) (library|files)\b|files? of yours|(already be|better than) yours|owning it/i;

/** Every text of a catalogue, under its key. */
function texts(words: object, path = ""): [string, string][] {
  return Object.entries(words).flatMap(([key, value]) =>
    typeof value === "string" ? [[`${path}${key}`, value] as [string, string]] : texts(value as object, `${path}${key}.`));
}

describe("a text speaks to whoever reads it, wherever they live", () => {
  it.each([["french", french, FRENCH], ["english", english, ENGLISH]] as const)("in %s", (_, words, refused) => {
    expect(texts(words).filter(([, text]) => refused.test(text))).toEqual([]);
  });
});
