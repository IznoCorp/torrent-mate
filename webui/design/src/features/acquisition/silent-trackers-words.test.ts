// Several trackers that do not answer are said in the plural, and lead to their tab, not to a panel none has.
//
// WHAT MAKES THIS NON-VACUOUS. The card is RENDERED, with the one field the server serves: their names joined. It
// said « c411, digitalcore ne répond pas », and its door named a tracker « c411, digitalcore » that does not exist.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Rights } from "../../lib/rights";
import { blockDoor, mediumCardMarkup, type MediumCard } from "./card-markup";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

/**
 * The ladder of a card waiting on silent trackers.
 *
 * @param tracker What the server names.
 * @returns The ladder.
 */
function ladderOf(tracker: string): MediumCard["ladder"] {
  return [
    { rung: "requested", state: "done", at: 1 },
    { rung: "searched", state: "waiting", reason: "tracker_unreachable", resumes: "auto", tracker, at: 2 },
  ] as unknown as MediumCard["ladder"];
}

/**
 * The words a card waiting on silent trackers draws, tags out.
 *
 * @param tracker What the server names.
 * @returns The words, every space plain.
 */
function wordsOf(tracker: string): string {
  return mediumCardMarkup({ title: "An Invented Film", ladder: ladderOf(tracker) }).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("a card that waits on trackers", () => {
  it("agrees with one, and with several", () => {
    expect(wordsOf("alpha")).toContain("alpha ne répond pas : la recherche attend."); // french-ok: the rendered line
    expect(wordsOf("alpha")).toContain("dès que alpha répond."); // french-ok: the rendered line
    expect(wordsOf("alpha, beta")).toContain("alpha et beta ne répondent pas : la recherche attend."); // french-ok: the rendered line
    expect(wordsOf("c411, v3x, digitalcore")).toContain("C411, V3X et DigitalCore ne répondent pas"); // french-ok: the rendered line
    expect(wordsOf("alpha, beta")).toContain("dès que alpha et beta répondent."); // french-ok: the rendered line
  });

  it("leads to the one tracker, and to the tab that lists them when there are several", () => {
    const rights = { holds: () => true, holdsAny: () => true } as unknown as Rights;
    const dial = (tracker: string) => blockDoor({ ladder: ladderOf(tracker) }, rights)?.attributes?.["data-dial"];
    expect(dial("alpha")).toBe("trackers:alpha");
    expect(dial("alpha, beta")).toBe("trackers");
  });
});
