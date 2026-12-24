// A closed tunnel's card reads « clos » and its closure's sentence, never a ladder position (row 869, i).
//
// WHAT MAKES THIS NON-VACUOUS. The card is RENDERED over a ladder whose stopped rung is served `blocked`: the
// strip drew that rung as a red cell and the figure « 5 sur 8 » beside « clos », which read as a failure still
// running. The same ladder on an open card keeps both, so the test fails if the closed face is lost or if the
// strip is dropped everywhere.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { mediumCardMarkup, type MediumCard } from "./card-markup";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

// A ladder stopped on its fifth rung of eight, that rung served `blocked`.
const LADDER = [
  { rung: "requested", state: "done", at: 1 },
  { rung: "searched", state: "done", at: 2 },
  { rung: "grabbed", state: "done", at: 3 },
  { rung: "downloading", state: "done", at: 4 },
  { rung: "arrived", state: "blocked", at: 5 },
  { rung: "identified", state: "pending", at: null },
  { rung: "filed", state: "pending", at: null },
  { rung: "verified", state: "pending", at: null },
] as unknown as MediumCard["ladder"];

/**
 * A card's markup over the stopped ladder, closed or open.
 *
 * @param closed Whether its tunnel is closed.
 * @returns The markup.
 */
function cardOf(closed: boolean): string {
  return mediumCardMarkup({
    title: "An Invented Show", ladder: LADDER,
    ...(closed ? { closure: { reason: "files_absent", at: 1, winner: null } } : {}),
  });
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("a closed tunnel's card", () => {
  it("draws neither the ladder's figure nor its strip, and reads « clos »", () => {
    const markup = cardOf(true);
    expect(markup).not.toContain(i18next.t("surfaces.ladder.figure", { position: 5, count: 8 }));
    expect(markup).not.toContain('data-part="card/strip"');
    expect(markup).toContain(i18next.t("surfaces.ladder.closed"));
  });

  it("keeps both on the same ladder while the tunnel is open", () => {
    const markup = cardOf(false);
    expect(markup).toContain(i18next.t("surfaces.ladder.figure", { position: 5, count: 8 }));
    expect(markup).toContain('data-part="card/strip"');
  });
});
