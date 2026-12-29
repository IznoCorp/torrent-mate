// Two media of one title are told apart by their year, else by their number.
import { beforeAll, describe, expect, it } from "vitest";
import i18next from "../i18n";
import { chosenNamed } from "../features/acquisition/chosen-name";
import type { PendingDecision } from "../features/acquisition/types";

/** A decision on the folder « Alone », offering some candidates. */
const decision = (year: number | null, ...candidates: { id: number; year: number | null }[]) => ({
  title: "Alone", year, folder: "/staging/Alone",
  candidates: candidates.map((one) => ({ title: "Alone", provider: "tvdb", poster: null, score: 1, ...one })),
}) as unknown as PendingDecision;
const plain = (words: string) => words.replace(/\u00a0/g, " ");

beforeAll(async () => void await i18next.changeLanguage("fr"));

describe("the medium chosen for a folder", () => {
  it.each([
    ["the year, when the folder says another", decision(2020, { id: 7, year: 2015 }), "« Alone » de 2015"], // french-ok: rendered
    ["the year, when the folder says none", decision(null, { id: 7, year: 2015 }), "« Alone » de 2015"], // french-ok: rendered
    ["the number, when the folder is of that year too", decision(2015, { id: 7, year: 2015 }), "« Alone » (TVDB 7)"], // french-ok: rendered
    ["the number, when another candidate is of that year", decision(2020, { id: 7, year: 2015 }, { id: 8, year: 2015 }), "« Alone » (TVDB 7)"], // french-ok: rendered
    ["the number, when no year is known", decision(2020, { id: 7, year: null }), "« Alone » (TVDB 7)"], // french-ok: rendered
  ])("is named with %s", (_when, asked, name) => {
    expect(plain(chosenNamed({ title: "Alone", provider: "tvdb", providerId: 7 }, asked))).toBe(name);
  });

  it("is named by its title alone when that says enough", () => {
    expect(plain(chosenNamed({ title: "Dune", provider: "tmdb", providerId: 1, year: 2021 }, decision(2020)))).toBe("« Dune »"); // french-ok: rendered
  });

  it("is told from the folder said beside it, whose name carries its year", () => {
    const named = (year: number) => plain(chosenNamed({ title: "Alone", provider: "tmdb", providerId: 1, year }, undefined, "/films/Alone (2020)"));
    expect([named(2020), named(2015)]).toEqual(["« Alone » (TMDB 1)", "« Alone » de 2015"]); // french-ok: rendered
  });
});
