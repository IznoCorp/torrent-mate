// A ratio deferral names the torrent's own ratio, and stands with no tracker and no figure (rows 821 and 836, L7).
//
// WHAT MAKES THIS NON-VACUOUS. The card is RENDERED. A deferral serving its tracker and its floor names both; one
// serving neither — the ingest reading a floor no tracker carries — said « le ratio sur  est trop bas, et ce
// tracker n'a aucun seuil réglé », an empty placeholder and a claim nobody served.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { mediumCardMarkup, type MediumCard } from "./card-markup";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

const TRACKER = "invented-tracker";

/**
 * The words a card deferred on its ratio draws, tags out.
 *
 * @param tracker The tracker the deferral names, or null.
 * @param minimumRatio The floor it names, or null.
 * @returns The words.
 */
function wordsOf(tracker: string | null, minimumRatio: number | null): string {
  const ladder = [
    { rung: "requested", state: "done", at: 1 },
    { rung: "arrived", state: "waiting", reason: "ratio_below_threshold", resumes: "auto", tracker, minimumRatio, at: 2 },
  ] as unknown as MediumCard["ladder"];
  return mediumCardMarkup({ title: "An Invented Film", ladder }).replace(/<[^>]*>/g, " ").replace(/[ \n]+/g, " ");
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("a card deferred on its ratio", () => {
  it("names the tracker and the floor where both are served, as the torrent's own ratio", () => {
    const words = wordsOf(TRACKER, 1.5);
    expect(words).toContain(i18next.t("surfaces.ladder.reasons.ratio_below_threshold", { tracker: TRACKER, minimum: "1,5" }));
    expect(words).toContain(i18next.t("surfaces.ladder.lifts.ratio_below_threshold", { minimum: "1,5" }));
  });

  it("stands with neither served: no tracker, no figure, no empty placeholder", () => {
    const words = wordsOf(null, null);
    expect(words).toContain(i18next.t("surfaces.ladder.ratioWithoutThreshold"));
    expect(words).toContain(i18next.t("surfaces.ladder.liftWithoutThreshold"));
    expect(words).not.toContain("null");
    // THE BROKEN SENTENCE NEVER REACHES THE CARD: « le ratio sur  est … » — no tracker slot left empty.
    expect(words).not.toMatch(/\bsur\s+(est|\.|,)/);
    expect(words).not.toContain("{{");
  });

  it("leaves no empty slot nor double space in the markup with the tracker null", () => {
    for (const minimum of [null, 1.5]) {
      const ladder = [
        { rung: "requested", state: "done", at: 1 },
        { rung: "arrived", state: "waiting", reason: "ratio_below_threshold", resumes: "auto", tracker: null, minimumRatio: minimum, at: 2 },
      ] as unknown as MediumCard["ladder"];
      const sentences = mediumCardMarkup({ title: "An Invented Film", ladder }).split(/<[^>]*>/).filter((part) => part.trim() !== "");
      for (const sentence of sentences) {
        expect(sentence).not.toMatch(/ {2}/);
        expect(sentence).not.toMatch(/\bsur\s+(est|\.|,)/);
        expect(sentence).not.toContain("null");
      }
    }
  });

  it("says the neutral sentence where a floor is served without its tracker", () => {
    expect(wordsOf(null, 1.5)).toContain(i18next.t("surfaces.ladder.ratioWithoutThreshold"));
  });

  it("says the ratio read and the floor it is under where the server serves both, naming no tracker (row 849)", () => {
    const ladder = [
      { rung: "requested", state: "done", at: 1 },
      { rung: "arrived", state: "waiting", reason: "ratio_below_threshold", resumes: "auto", tracker: null, minimumRatio: 1.5, ratio: 0.42, at: 2 },
    ] as unknown as MediumCard["ladder"];
    const words = mediumCardMarkup({ title: "An Invented Film", ladder }).replace(/<[^>]*>/g, " ").replace(/[ \n]+/g, " ");
    expect(words).toContain(i18next.t("surfaces.ladder.ratioUnderFilingFloor", { ratio: "0,42", minimum: "1,5" }));
    expect(words).toContain(i18next.t("surfaces.ladder.liftAtFilingFloor", { minimum: "1,5" }));
    expect(words).not.toContain("{{");
  });
});
