// A suggestion's words are the interface's own: the server sends a code and the values (K3-G7).
//
// WHAT MAKES THIS NON-VACUOUS. Each reason the contract can send is worded and read back whole, in
// French, with the piece that is emphasised; a year nobody knows is checked to leave no « null » and
// no stray separator behind.
import { describe, expect, it } from "vitest";
import i18next from "i18next";
import FRENCH from "../../i18n/fr.json";
import SUGGESTIONS from "../../mocks/seeds/suggestions.json";
import { dateLabel, today } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";
import { factsLine, reasonPieces, reasonSegments } from "./suggestion-words";

await i18next.init({
  lng: "fr",
  resources: { fr: { translation: FRENCH } },
  interpolation: { escapeValue: false },
});

type Reason = Schemas["SuggestionReason"];

/** A reason's sentence, whole. */
const whole = (why: Reason) =>
  reasonPieces(why).map((piece) => (typeof piece === "string" ? piece : piece.emphasis)).join("");

/** What a reason's sentence emphasises. */
const emphasised = (why: Reason) =>
  reasonPieces(why).flatMap((piece) => (typeof piece === "string" ? [] : [piece.emphasis]));

describe("a suggestion's reason", () => {
  it("names the owned titles and emphasises the first", () => {
    const why: Reason = { code: "similar_to_owned", titles: ["Supergirl", "Disclosure Day"], count: null, season: null, airsOn: null };
    expect(whole(why)).toBe("Ressemble à Supergirl et Disclosure Day, dans la médiathèque."); // french-ok: the rendered words this test asserts
    expect(emphasised(why)).toEqual(["Supergirl"]);
  });

  it("names the title watched", () => {
    const why: Reason = { code: "similar_to_viewed", titles: ["Silo"], count: null, season: null, airsOn: null };
    expect(whole(why)).toBe("Parce que vous avez vu Silo.");
    expect(emphasised(why)).toEqual(["Silo"]);
  });

  it("names the followed title", () => {
    const why: Reason = { code: "similar_to_followed", titles: ["Silo"], count: null, season: null, airsOn: null };
    expect(whole(why)).toBe("Parce que vous suivez Silo.");
    expect(emphasised(why)).toEqual(["Silo"]);
  });

  it("emphasises the count, not a title, when the titles were counted", () => {
    const why: Reason = { code: "similar_to_owned", titles: ["Ninja Turtles", "Supergirl"], count: 4, season: null, airsOn: null };
    expect(whole(why)).toBe("Recoupé par 4 titres de la médiathèque, dont Ninja Turtles et Supergirl."); // french-ok: the rendered words this test asserts
    expect(emphasised(why)).toEqual(["4"]);
  });

  it("counts without naming when no title is served", () => {
    const why: Reason = { code: "similar_to_followed", titles: [], count: 1, season: null, airsOn: null };
    expect(whole(why)).toBe("Recoupé par 1 titre que vous suivez."); // french-ok: the rendered words this test asserts
    expect(emphasised(why)).toEqual(["1"]);
  });

  it.each(["similar_to_viewed", "similar_to_owned", "similar_to_followed"] as const)(
    "says a whole sentence for %s when the server can name no title",
    (code) => {
      const why: Reason = { code, titles: [], count: null, season: null, airsOn: null };
      expect(whole(why)).toMatch(/^(Proposé d'après|Proche de) .+\.$/); // french-ok: the rendered words this test asserts
      expect(emphasised(why)).toEqual([]);
    },
  );

  // « On ne montre pas qu'il y a enregistrement de leur historique de lecture ! », the operator, 2027-01-02. french-ok: his words
  it("says nothing of a viewing to who may not see viewings, in a card nor in what the lists are", () => {
    for (const language of ["fr", "en"]) {
      const words = ["discover.reason.for_you.unnamed", "discover.about.from", "discover.about.fromSource", "discover.about.seasons"]
        .map((key) => i18next.t(key, { lng: language, provider: "TMDB" })).join(" ");
      expect(words).not.toMatch(/regard|visionn|\bvue?s?\b|watch|seen|viewed|Plex/i);
    }
  });

  it("says which season is new, and whether it is out or still to come", () => {
    const why = (airsOn: string): Reason => ({ code: "new_season", titles: [], count: null, season: 4, airsOn });
    expect(whole(why("2020-03-05"))).toBe(i18next.t("discover.reason.new_season.out", { season: 4, date: dateLabel("2020-03-05") }));
    expect(whole(why("2999-03-05"))).toBe(i18next.t("discover.reason.new_season.ahead", { season: 4, date: dateLabel("2999-03-05") }));
    expect(whole(why(today()))).toContain(i18next.t("discover.reason.new_season.out", { season: 4, date: dateLabel(today()) }));
  });

  it("keeps a title that carries the sentence's own punctuation as one piece", () => {
    const why: Reason = { code: "similar_to_owned", titles: ["Moi, et {{titles}}."], count: null, season: null, airsOn: null };
    expect(emphasised(why)).toEqual(["Moi, et {{titles}}."]);
  });

  it("hands the panel the same pieces under its own name for emphasis", () => {
    const why: Reason = { code: "similar_to_followed", titles: ["Silo"], count: null, season: null, airsOn: null };
    expect(reasonSegments(why)).toContainEqual({ e: "Silo" });
  });

  it("words every seeded card without a code or a placeholder left in it", () => {
    for (const suggestion of SUGGESTIONS as unknown as Schemas["Suggestion"][]) {
      expect(whole(suggestion.why)).not.toMatch(/discover\.|\{\{|undefined|null/);
    }
  });
});

describe("a suggestion's facts line", () => {
  it("says the year and the kind in the interface's words", () => {
    expect(factsLine({ year: 2020, kind: "movie", standing: null })).toBe("2020 · Film");
    expect(factsLine({ year: 2024, kind: "show", standing: null })).toBe("2024 · Série"); // french-ok: the rendered words this test asserts
  });

  it("says the kind alone when no year is known", () => {
    expect(factsLine({ year: null, kind: "show", standing: null })).toBe("Série"); // french-ok: the rendered words this test asserts
  });
});
