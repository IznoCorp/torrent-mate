// TMDB's own remarks beside a role are said in the reader's language, and nothing of a character's name is.
//
// WHAT MAKES THIS NON-VACUOUS. The roles are those of the library's sheets (2026-12-30), drawn as TMDB wrote them until
// then: « (voice) » on 294 media, « (uncredited) » on 296, « Self » on 74.
import { beforeEach, describe, expect, it } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import { roleWords } from "./role-words";

const { roleMarks: marks, roleSelf: self, roleSelfParts: parts } = fr.screens.media;
const said = (role: string) => roleWords(role, i18next.t);

beforeEach(async () => { await i18next.changeLanguage("fr"); });

describe("a role's remarks", () => {
  it.each([
    ["Marge Simpson (voice)", `Marge Simpson (${marks.voice})`],
    ["Man (Voice) (uncredited)", `Man (${marks.voice}) (${marks.uncredited})`],
    ["Man (voice, uncredited)", `Man (${marks.voice}, ${marks.uncredited})`],
    ["(archive footage)", `(${marks.archive_footage})`],
    ["Self", self],
    ["Herself (archive footage)", `${self} (${marks.archive_footage})`],
    ["Self - Host", `${self} - ${parts.host}`],
    ["Self - Medical Expert", `${self} - Medical Expert`],
    ["Self - (Archive Footage)", `${self} (${marks.archive_footage})`],
  ])("says « %s » in words", (role, words) => expect(said(role)).toBe(words));

  it.each(["Self-Destruct Voice", "Will Self", "Selfish Man", "Bart (17 ans)", "Voice of Mr. Bell", "The Voice (Griff Gang)"])(
    "leaves « %s » as it is", (role) => expect(said(role)).toBe(role));
});
