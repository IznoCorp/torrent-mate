// What is said of a medium is read from its identity, never from a title another medium bears.
//
// WHAT MAKES THIS NON-VACUOUS. Each case poses two media of one title and asks about one: a reading by the title
// answers with the other's decision, or calls the two one medium.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { isSameMedium } from "./adds-out";
import { settledDecisionOf } from "../features/acquisition/decision-block";
import type { Decisions } from "../features/acquisition/decision-queries";

vi.mock("./shell-doors", () => ({ icons: {}, panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined }));

const record = (year: number | null, ids: Record<string, number>, kind = "show") =>
  ({ title: "Invented Twin", year, ids, kind });

describe("two records of one title", () => {
  it.each([
    ["a year apart, at two providers", record(2026, { tmdb: 1 }), record(2025, { tvdb: 7 })],
    ["with a year nobody says", record(2026, { tmdb: 1 }), record(null, { tvdb: 7 })],
    ["a film and a show", record(2026, { tmdb: 1 }, "movie"), record(2026, { tvdb: 7 })],
    ["a remake numbered apart", record(2026, { tmdb: 1 }), record(2026, { tmdb: 2 })],
  ])("are not said one medium, %s", (_case, one, other) => {
    expect(isSameMedium(one as never, other as never)).toBe(false);
  });
});

describe("the decision of a medium", () => {
  const settled = (title: string, id: number) => ({
    title, folder: `/staging/${title} ${id}`, kind: "show", mediaId: null, journeyId: `j-${id}`, state: "resolved",
    choice: { provider: "tvdb", id },
  });

  it("is not another medium's that merely bears its title", () => {
    const decisions = { pending: [], settled: [settled("Invented Twin", 8)] } as unknown as Decisions;
    expect(settledDecisionOf(decisions, { title: "Invented Twin", ids: { tvdb: 7 }, kind: "show" })).toBeNull();
  });
});

describe("a medium nothing numbers", () => {
  it("takes no decision by its title", () => {
    const decisions = { pending: [], settled: [{ title: "Invented Twin", folder: "/staging/another", kind: "show",
      mediaId: null, journeyId: "j-1", state: "resolved", choice: { provider: "tvdb", id: 8 } }] } as unknown as Decisions;
    expect(settledDecisionOf(decisions, { title: "Invented Twin" })).toBeNull();
  });
});
