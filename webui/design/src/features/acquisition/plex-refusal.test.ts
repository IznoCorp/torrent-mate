// What the operator reads when the server refuses « Corriger ».
//
// On a folder Plex shows no item for, the server refuses the correction for several causes (still nothing,
// Plex unreachable, …) and the contract names none of them: the words say the refusal and assert no cause.
// A refusal that carries a code keeps the code's own words, and no refusal is ever said as a success.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { answerMatch } from "./plex-verbs";

const FOLDER = "Star Trek: Strange New Worlds (2022)";
const HELD = "Star Trek: Strange New Worlds";

const world = vi.hoisted(() => ({ match: null as unknown, failure: null as unknown, said: [] as string[] }));

vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => void world.said.push(message) },
}));
vi.mock("../../lib/queue", () => ({
  journeyAddress: () => "/api/v1/acquisition/journeys/tunnel-1/plex-match",
  // THE RESOLUTION SCREEN'S DOOR reads the journey off the card its folder names.
  queueNow: () => ({ settled: [{ title: FOLDER, journeyId: "tunnel-1", ids: { tvdb: 382389 }, plexMatch: world.match }] }),
}));
vi.mock("./verb-outcome", () => ({ sendVerb: async () => ({ kind: "refused", failure: world.failure }) }));

/** Taps « Corriger » on a held match the server refuses, and answers every message shown. */
async function refusedCorrection(match: unknown, failure: object): Promise<string[]> {
  world.match = match;
  world.failure = { title: "Conflict", detail: "wire words, never shown", ...failure };
  await answerMatch("correct", FOLDER, { title: FOLDER, ids: { tvdb: 382389 } }, "tunnel-1");
  return world.said;
}

const NOTHING_FOUND = { title: HELD, found: false, ids: null };
const ANOTHER_ITEM = { title: "Star Trek: Discovery", found: true, ids: { tvdb: 328711 } };
const GENERIC = "Le serveur a refusé : l'action n'a pas été faite."; // french-ok: the rendered copy the test asserts, fr.json's words

beforeEach(async () => {
  world.said = [];
  await i18next.changeLanguage("fr");
});

describe("a refused « Corriger »", () => {
  it("on a folder Plex shows no item for, with no code, says the refusal and asserts no cause", async () => {
    expect(await refusedCorrection(NOTHING_FOUND, { status: 409 }))
      .toEqual(["La correction n'a pas été faite : le serveur l'a refusée sans dire pourquoi."]); // french-ok: the rendered copy the test asserts, fr.json's words
  });

  it("keeps a code's own words, on that folder too", async () => {
    expect(await refusedCorrection(NOTHING_FOUND, { status: 409, code: "internal" }))
      .toEqual([i18next.t("refusals.internal")]);
  });

  it("keeps the generic words when Plex did find an item", async () => {
    expect(await refusedCorrection(ANOTHER_ITEM, { status: 409 })).toEqual([GENERIC]);
  });

  it("says a server that broke down as such, never as a refusal", async () => {
    expect(await refusedCorrection(NOTHING_FOUND, { status: 502 })).toEqual([i18next.t("refusals.internal")]);
  });
});

/** Taps « Confirmer » on a held match the server refuses, and answers every message shown. */
async function refusedConfirmation(match: unknown, failure: object): Promise<string[]> {
  world.match = match;
  world.failure = { title: "Conflict", detail: "wire words, never shown", ...failure };
  await answerMatch("confirm", FOLDER, undefined, "tunnel-1");
  return world.said;
}

// One row per cause: the code, then what is read in French and in English.
const WORDS_BY_CODE = [
  ["plex_correction.no_match",
    // french-ok: the rendered copy the test asserts, fr.json's words
    "La correction n'a pas été faite : Plex ne montre pas ce qui a été rangé.",
    "The correction was not made: Plex does not show what was filed."],
  ["plex_correction.plex_unreachable",
    // french-ok: the rendered copy the test asserts, fr.json's words
    "La correction n'a pas été faite : Plex ne répond pas. Réessayez plus tard.",
    "The correction was not made: Plex is not answering. Try again later."],
  ["plex_correction.identity_not_held",
    // french-ok: the rendered copy the test asserts, fr.json's words
    "La correction n'a pas été faite : le choix envoyé n'est pas l'identité retenue pour ce média.",
    "The correction was not made: the choice sent is not the identity chosen for this title."],
  ["plex_correction.ambiguous",
    // french-ok: the rendered copy the test asserts, fr.json's words
    "La correction n'a pas été faite : Plex propose plusieurs matchs pour cette identité, aucun n'est choisi à votre place.",
    "The correction was not made: Plex offers several matches for this identity, and none is picked for you."],
  ["plex_correction.no_candidate",
    // french-ok: the rendered copy the test asserts, fr.json's words
    "La correction n'a pas été faite : Plex ne propose aucun match pour cette identité.",
    "The correction was not made: Plex offers no match for this identity."],
  ["plex_correction.match_refused",
    // french-ok: the rendered copy the test asserts, fr.json's words
    "La correction n'a pas été faite : Plex a refusé le nouveau match.",
    "The correction was not made: Plex refused the new match."],
] as const;

describe("a refused « Corriger » that names its cause", () => {
  it.each(WORDS_BY_CODE)("says %s in French", async (code, french) => {
    expect(await refusedCorrection(ANOTHER_ITEM, { status: 409, code })).toEqual([french]);
  });

  it.each(WORDS_BY_CODE)("says %s in English", async (code, _french, english) => {
    await i18next.changeLanguage("en");
    expect(await refusedCorrection(NOTHING_FOUND, { status: 409, code })).toEqual([english]);
  });
});

describe("a refused « Confirmer »", () => {
  it("on a folder Plex shows no item for, with no code, is never worded as a refused correction", async () => {
    expect(await refusedConfirmation(NOTHING_FOUND, { status: 409 })).toEqual([GENERIC]);
  });
});
