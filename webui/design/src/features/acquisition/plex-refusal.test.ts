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
  journeyIdOf: async () => "tunnel-1",
  queueNow: () => ({ settled: [{ title: FOLDER, ids: { tvdb: 382389 }, plexMatch: world.match }] }),
}));
vi.mock("./verb-outcome", () => ({ sendVerb: async () => ({ kind: "refused", failure: world.failure }) }));

/** Taps « Corriger » on a held match the server refuses, and answers every message shown. */
async function refusedCorrection(match: unknown, failure: object): Promise<string[]> {
  world.match = match;
  world.failure = { title: "Conflict", detail: "wire words, never shown", ...failure };
  await answerMatch("correct", FOLDER, { title: FOLDER, ids: { tvdb: 382389 } });
  return world.said;
}

const NOTHING_FOUND = { title: HELD, found: false, ids: null };
const ANOTHER_ITEM = { title: "Star Trek: Discovery", found: true, ids: { tvdb: 328711 } };
const GENERIC = "Le serveur a refusé : l'action n'a pas été faite."; // french-ok: the rendered copy the test asserts, fr.json's words

beforeEach(async () => {
  world.said = [];
  await i18next.changeLanguage("fr");
});

describe("a refused « Corriger »", () => {
  it("on a folder Plex shows no item for, with no code, says the refusal and asserts no cause", async () => {
    expect(await refusedCorrection(NOTHING_FOUND, { status: 409 }))
      .toEqual(["La correction n'a pas été faite : le serveur l'a refusée sans dire pourquoi."]); // french-ok: the rendered copy the test asserts, fr.json's words
  });

  it("keeps a code's own words, on that folder too", async () => {
    expect(await refusedCorrection(NOTHING_FOUND, { status: 409, code: "internal" }))
      .toEqual([i18next.t("refusals.internal")]);
  });

  it("keeps the generic words when Plex did find an item", async () => {
    expect(await refusedCorrection(ANOTHER_ITEM, { status: 409 })).toEqual([GENERIC]);
  });

  it("keeps the generic words for an answer that is no refusal of the correction", async () => {
    expect(await refusedCorrection(NOTHING_FOUND, { status: 502 })).toEqual([GENERIC]);
  });
});
