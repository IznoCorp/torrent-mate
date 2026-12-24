// What holds a search is said by ONE mapper for the queue card's « cherché » and for the follow (row 948).
//
// WHAT MAKES THIS NON-VACUOUS. A tracker refusing the key read « La dernière recherche n'a rien conclu » on the
// follow and nothing at all on the card: each case checks the refusal's own words, and that the card and the follow
// say the SAME sentence for the same served reason, outage and refusal.
import { beforeAll, describe, expect, it } from "vitest";
import i18next from "../i18n";
import { causeSentence } from "../features/acquisition/card-markup";
import type { Follow } from "../features/acquisition/types";
import { outcomeSentence } from "./follow-outcome";
import { searchHoldSentence } from "./search-hold";

const follow = (searchHold: Follow["searchHold"]): Follow => ({
  title: "A film",
  kind: "movie",
  year: 2022,
  status: "pending",
  showStatus: null,
  addedAt: 1_700_000_000,
  nextAirDate: null,
  searches: 3,
  ids: { tmdb: 1 },
  poster: null,
  searchInconclusive: true,
  ...(searchHold === undefined ? {} : { searchHold }),
});

beforeAll(async () => {
  await i18next.changeLanguage("fr");
});

describe("the sentence of a held search", () => {
  it("says the tracker refuses the key, naming it", () => {
    const said = searchHoldSentence("tracker_key_refused", "tracker-a", i18next.t);
    expect(said).toBe(i18next.t("surfaces.ladder.searchReasons.tracker_key_refused", { tracker: "tracker-a" }));
    expect(said).toContain("tracker-a");
    expect(said).not.toBe(i18next.t("screens.acquisition.searchInconclusive"));
  });

  it("says the refusal unnamed when no tracker is named, never an empty placeholder", () => {
    const said = searchHoldSentence("tracker_key_refused", null, i18next.t);
    expect(said).toBe(i18next.t("surfaces.ladder.searchReasons.tracker_key_refused_unnamed"));
    expect(said).not.toContain("{{");
  });

  it("is null for a reason no search is held by", () => {
    expect(searchHoldSentence("step_error", null, i18next.t)).toBeNull();
  });
});

describe("the card and the follow say one hold", () => {
  it.each([
    ["tracker_key_refused", "tracker-a"],
    ["tracker_key_refused", null],
    ["tracker_unreachable", "tracker-a"],
  ] as const)("%s, %s", (reason, tracker) => {
    const card = causeSentence({ rung: "searched", state: "blocked", reason, tracker, resumes: "hand" } as never);
    expect(outcomeSentence(follow({ reason, tracker }), i18next.t)).toBe(searchHoldSentence(reason, tracker, i18next.t));
    expect(card.startsWith(searchHoldSentence(reason, tracker, i18next.t) ?? "<none>")).toBe(true);
  });

  it("keeps the inconclusive sentence where no tracker holds the search", () => {
    expect(outcomeSentence(follow(undefined), i18next.t)).toBe(i18next.t("screens.acquisition.searchInconclusive"));
  });
});
