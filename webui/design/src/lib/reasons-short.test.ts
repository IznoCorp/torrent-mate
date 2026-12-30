// A reason has a SHORT form for a small surface: a few words of cause, never the whole sentence (row 949).
//
// WHAT MAKES THIS NON-VACUOUS. The expected words are typed here, not read back from the catalogue, so a short form
// moved onto another cause, or a long sentence put where a short one belongs, goes red. Mutants:
//   M1 `shortReasonInWords` ignores `cause` (always `unknown`)   → « says each cause in its own few words ».
//   M2 `shortReasonInWords` falls back to `unknown` for a code with no short group (never `null`)
//                                                                → « holds no short form for a code that has none ».
//   M3 a cause this build does not know is returned as the raw cause (no fall back to `unknown`)
//                                                                → « falls back to the plain short fact ».
import { beforeEach, describe, expect, it } from "vitest";
import i18next from "./unit-words";
import { reasonInWords, shortReasonInWords } from "./reasons";

const UNVERIFIED = "step.dispatch.identity_unverified";
const NAME = "Dune (2021)";

/** The auditor's wording of each cause, in French. */
const SHORT: Record<string, string> = {
  old_style_nfo: "fiche NFO en place d'un ancien format", // french-ok: the auditor's wording, typed to pin the catalogue
  no_id: "dossier en place sans identifiant lisible", // french-ok: the auditor's wording, typed to pin the catalogue
  unreadable: "un fichier NFO n'a pas pu être lu", // french-ok: the auditor's wording, typed to pin the catalogue
  staged_no_id: "dossier à ranger sans identifiant lisible", // french-ok: the auditor's wording, typed to pin the catalogue
  no_common_provider: "aucun identifiant commun avec le dossier en place", // french-ok: the auditor's wording, typed to pin the catalogue
};

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("the short form of a reason", () => {
  it.each(Object.entries(SHORT))("says each cause in its own few words: %s", (cause, words) => {
    expect(shortReasonInWords({ code: UNVERIFIED, params: { name: NAME, cause } })).toBe(words);
  });

  it("says the year is what is missing where a refused verification asks it, and how to answer in full", () => {
    const reason = { code: "step.verify.blocked" as const, params: { name: NAME, checks: ["nfo_valid"], missing: "year" } };
    expect(shortReasonInWords(reason)).toBe("l'année du film est inconnue"); // french-ok: the words of the catalogue
    expect(reasonInWords(reason).replace(/\u00a0/g, " "))
      .toBe(`${NAME} : bloqué par la vérification, aucune source ne donne l'année du film. Indiquez-la pour qu'il continue.`); // french-ok: the words of the catalogue
  });

  it("says what else a film without its year lacks, and promises nothing the year alone would not do", () => {
    const checks = ["nfo_valid", "dir_naming", "poster_present"];
    const reason = { code: "step.verify.blocked" as const, params: { name: NAME, checks, missing: "year" } };
    const poster = i18next.t("checks.poster_present");
    expect(shortReasonInWords(reason)?.replace(/\u00a0/g, " ")).toBe(`l'année du film est inconnue ; autres points non remplis : ${poster}`); // french-ok: the words of the catalogue
    expect(reasonInWords(reason).replace(/\u00a0/g, " "))
      .toBe(`${NAME} : bloqué par la vérification, aucune source ne donne l'année du film : indiquez-la. Autres points non remplis : ${poster}.`); // french-ok: the words of the catalogue
  });

  it("names the checks a verification refused for", () => {
    const said = shortReasonInWords({ code: "step.verify.blocked", params: { name: NAME, checks: ["nfo_valid"] } });
    expect(said).toBe("points non remplis, fiche complète (titre, et année pour un film)"); // french-ok: the words of the catalogue
  });

  it("falls back to the plain short fact for a reason with no cause, or a cause this build does not know", () => {
    const plain = "identité du dossier en place non vérifiée"; // french-ok: the auditor's wording, typed to pin the catalogue
    expect(shortReasonInWords({ code: UNVERIFIED, params: { name: NAME } })).toBe(plain);
    expect(shortReasonInWords({ code: UNVERIFIED, params: { name: NAME, cause: "from_a_newer_server" } })).toBe(plain);
  });

  it("holds no short form for a code that has none, so its whole sentence is kept", () => {
    expect(shortReasonInWords({ code: "step.scrape.repaired", params: { name: NAME } })).toBeNull();
    expect(shortReasonInWords({ code: "step.dispatch.no_such_code" as never, params: {} })).toBeNull();
  });

  it("says what kept a sheet from being written, and what to do, on the card and in full", () => {
    const denied = { code: "step.scrape.nfo_failed" as const, params: { name: NAME, errorClass: "PermissionError", cause: "denied" } };
    expect(shortReasonInWords(denied)?.replace(/\u00a0/g, " ")).toBe("fiche non écrite, le disque refuse l'écriture ; vérifiez-le, puis relancez"); // french-ok: the words of the catalogue
    expect(reasonInWords(denied).replace(/\u00a0/g, " ")).toBe(`${NAME} : la fiche n'a pas pu être écrite dans son dossier. Le disque y refuse l'écriture : vérifiez qu'il accepte l'écriture et que ce dossier n'est pas protégé, puis relancez l'étape.`); // french-ok: the words of the catalogue
    const stored = { ...denied, params: { name: NAME, errorClass: "OSError" } };
    expect(reasonInWords(stored)).toContain(i18next.t("reasons.sheetCause.unknown"));
  });

  it("says what kept the former title's files in place, with the same words", () => {
    const denied = { code: "step.scrape.former_left" as const, params: { name: NAME, errorClass: "PermissionError", cause: "denied" } };
    expect(shortReasonInWords(denied)?.replace(/\u00a0/g, " ")).toBe("fichiers de l'ancien titre non retirés, le disque refuse l'écriture ; vérifiez-le, puis relancez"); // french-ok: the words of the catalogue
    expect(reasonInWords(denied)).toContain(i18next.t("reasons.sheetCause.denied"));
    for (const cause of ["full", "gone", "disk", "unknown"])
      expect(shortReasonInWords({ ...denied, params: { name: NAME, cause } }), cause).toMatch(/puis relancez$/); // french-ok: the words of the catalogue
  });

  it.each(["fr", "en"])("is a few words, with no name, no way out and no full stop (%s)", async (language) => {
    await i18next.changeLanguage(language);
    for (const cause of [...Object.keys(SHORT), "unknown"]) {
      const said = shortReasonInWords({ code: UNVERIFIED, params: { name: NAME, cause } }) ?? "";
      expect(said, cause).not.toBe("");
      expect(said.length, cause).toBeLessThanOrEqual(60);
      expect(said, cause).not.toMatch(/\.$/);
      expect(said, cause).not.toContain("{{");
      // A short form claims no more than the cause proves, and offers no act: the whole sentence is the run page's.
      expect(said, cause).not.toContain(i18next.t("screens.media.rescrape"));
    }
  });

  it("never reads the unproven identity as « sans identifiant »", () => {
    expect(shortReasonInWords({ code: UNVERIFIED, params: { name: NAME } })).not.toContain("sans identifiant");
  });

  it("leaves the whole sentence of every reason as it was", () => {
    expect(reasonInWords({ code: UNVERIFIED, params: { name: NAME, cause: "staged_no_id" } })).toBe(
      i18next.t("reasons.step.dispatch.identity_unverified", { name: NAME, causeSaid: i18next.t("reasons.identityCause.staged_no_id") }),
    );
  });
});

describe("a file that is not the whole work", () => {
  const plain = (text: string | null) => text?.replace(/[\u00a0\u202f]/g, " ");

  it("says what it is and both lengths, and that nothing was replaced", () => {
    const params = { name: "1917 (2019)", file: "1917.2019.BONUS.mkv", cause: "bonus", minutes: 24, expected: 119 };
    const reason = { code: "step.scrape.piece_held" as const, params };
    expect(plain(reasonInWords(reason))).toBe(
      "1917 (2019) : 1917.2019.BONUS.mkv est un bonus, pas l'œuvre elle-même (24 min au lieu de 119 min). Ce fichier n'est pas rangé et n'a rien remplacé.", // french-ok: the words of the catalogue
    );
    expect(shortReasonInWords(reason)).toBe("un bonus, pas l'œuvre elle-même"); // french-ok: the words of the catalogue
  });

  it("names the library's file it did not replace, with both lengths", () => {
    const params = { name: "Luther (2010)", file: "S01E01.mkv", minutes: 26, expected: 52 };
    const reason = { code: "step.dispatch.shorter_kept" as const, params };
    expect(plain(reasonInWords(reason))).toContain("S01E01.mkv, déjà dans la médiathèque (26 min au lieu de 52 min)"); // french-ok: the words of the catalogue
    expect(shortReasonInWords(reason)).toBe("arrivée bien plus courte que la copie déjà en place"); // french-ok: the words of the catalogue
  });

  it("says that the library's file is damaged too, and to look for a whole one", () => {
    const params = { name: "Luther (2010)", file: "S01E01.mkv", minutes: 26, expected: 52, held: "damaged" };
    const said = plain(reasonInWords({ code: "step.dispatch.shorter_kept", params }));
    expect(said).toContain("(26 min au lieu de 52 min)"); // french-ok: the words of the catalogue
    expect(said).toContain("une partie de son fichier est vide. Les deux sont gardées. Cherchez une autre version"); // french-ok: the words of the catalogue
  });

  it.each([
    ["arrival", "la copie qui arrive (S01E01.mkv) s'arrête avant la fin", "Cherchez une autre version."], // french-ok: the words of the catalogue
    ["arrival_outlasted", "la copie qui arrive (S01E01.mkv) a une image qui s'arrête bien avant le son", "Cherchez une autre version."], // french-ok: the words of the catalogue
    ["arrival_unmeasured", "la copie qui arrive (S01E01.mkv) n'a pas pu être mesurée", "Relancez quand son disque répond."], // french-ok: the words of the catalogue
    ["held", "la copie de la médiathèque (S01E01.mkv) n'a pas pu être lue", "Relancez quand son disque répond."], // french-ok: the words of the catalogue
  ])("says which copy nothing could read, and what to do: %s", (cause, which, next) => {
    const reason = { code: "step.dispatch.length_unread" as const, params: { name: "Luther (2010)", file: "S01E01.mkv", cause } };
    expect(plain(reasonInWords(reason))).toContain(which);
    expect(plain(reasonInWords(reason))).toContain(next);
    expect(shortReasonInWords(reason)).not.toBe(shortReasonInWords({ ...reason, params: {} }));
  });
});
