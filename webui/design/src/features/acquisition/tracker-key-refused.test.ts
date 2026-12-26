// A search every tracker refused for its identifier is said so, on the blocked card and on the follow ([888]).
//
// WHAT MAKES THIS NON-VACUOUS. The card is RENDERED and the follow's sentence composed from what the server
// serves (`trackerKeyRefused`, `searchKeyRefused`). The blocked card gave no reason at all, and the follow said
// « La dernière recherche n'a rien conclu. », the outage's sentence, over a refusal no wait repairs.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { outcomeSentence } from "../../lib/follow-outcome";
import { mediumCardMarkup, type MediumCard } from "./card-markup";
import type { Follow } from "./types";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

// A waiting row's ladder: asked, searched, nothing grabbed.
const LADDER = [
  { rung: "requested", state: "done", at: 1 },
  { rung: "searched", state: "done", at: 2 },
  { rung: "grabbed", state: "pending", at: null },
] as unknown as MediumCard["ladder"];

/** A sentence as markup writes it: its apostrophes escaped. */
const inMarkup = (words: string) => words.replace(/'/g, "&#39;");

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("a search every tracker refused for its identifier", () => {
  it("is the reason its blocked card says", () => {
    const words = i18next.t("surfaces.card.trackerKeyRefused");
    const markup = mediumCardMarkup({ title: "An Invented Film", ladder: LADDER, trackerKeyRefused: true });

    // The catalogue holds the words: a missing key would be drawn, and compared, as its own name.
    expect(words).not.toBe("surfaces.card.trackerKeyRefused");
    expect(markup.includes(words) || markup.includes(inMarkup(words))).toBe(true);
    expect(mediumCardMarkup({ title: "An Invented Film", ladder: LADDER })).not.toContain(words.slice(0, 24));
  });

  it("is the follow's sentence, never the inconclusive one", () => {
    const follow = { title: "An Invented Film", searches: 2, searchInconclusive: true, searchKeyRefused: true } as unknown as Follow;
    const t = i18next.t.bind(i18next) as unknown as Parameters<typeof outcomeSentence>[1];

    expect(outcomeSentence(follow, t)).toBe(i18next.t("screens.acquisition.searchKeyRefused"));
    expect(outcomeSentence(follow, t)).not.toBe(i18next.t("screens.acquisition.searchInconclusive"));
    expect(outcomeSentence({ ...follow, searchKeyRefused: undefined } as unknown as Follow, t)).toBe(
      i18next.t("screens.acquisition.searchInconclusive"),
    );
  });
});
