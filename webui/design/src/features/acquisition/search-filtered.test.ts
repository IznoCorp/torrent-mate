// A row whose releases all failed his profile says it in words, and its door opens the releases (rows 615, 616).
//
// WHAT MAKES THIS NON-VACUOUS. LOLA's card read « 3 sur 8 · attrape » (nothing grabs), and its foot « Résoudre → »
// opened the identification of a folder that does not exist: « Aucun média identifié… », « Chercher manuellement ».
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { mediumCardMarkup, type MediumCard } from "./card-markup";
import { opensReleases } from "./todo-order";
import { primaryAction, secondaryActions } from "./follow-actions";
import type { FollowFacts } from "./follow-facts";
import type { QueueCard } from "../../lib/engine-queue";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

const KEYS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];

/** LOLA's card: asked and searched passed, the profile rejected every release found. */
function filtered(extra: Partial<MediumCard> = {}): MediumCard {
  return {
    title: "LOLA",
    ladder: KEYS.map((rung, index) => ({ rung, state: index < 2 ? "done" : "pending" })) as MediumCard["ladder"],
    foundNothing: true,
    allFiltered: true,
    ...extra,
  };
}

/** The words of a part of the card. */
function partOf(markup: string, part: string): string {
  return new RegExp(`data-part="${part}"[^>]*>([^<]*)<`).exec(markup)?.[1] ?? "";
}

describe("a card whose releases all failed the profile", () => {
  beforeAll(async () => {
    await i18next.changeLanguage("fr");
  });

  it("stands on the search and says the cause in words, never « rien trouvé » nor the grab", () => {
    const markup = mediumCardMarkup(filtered());
    expect(markup).toContain(i18next.t("surfaces.ladder.figure", { position: 2, count: 8 }));
    expect(partOf(markup, "chip")).toBe(i18next.t("surfaces.ladder.allFiltered"));
    expect(markup).toContain(i18next.t("surfaces.card.searchFilteredBare"));
    expect(markup).not.toContain(i18next.t("surfaces.ladder.rungsInProgress.grabbed"));
    expect(markup).not.toContain(i18next.t("surfaces.ladder.foundNothing"));
    expect(markup).not.toContain(i18next.t("surfaces.card.searchVerdictBare"));
  });

  it("names the row's own next search day", () => {
    const at = Math.floor(Date.now() / 1000) + 5 * 24 * 3600;
    const markup = mediumCardMarkup(filtered({ nextSearchAt: at }));
    const day = new Date(at * 1000).toLocaleDateString("fr", { day: "numeric", month: "long" });
    expect(markup).toContain(i18next.t("surfaces.card.searchFiltered", { day }));
  });
});

/** A card of « À traiter » blocked on the operator, with the folder and the tunnel the arguments say. */
function blockedCard(folder: string | null, journey: string | null, allFiltered = true): QueueCard {
  return { title: "LOLA", mediaId: folder, journeyId: journey, allFiltered, ladder: [] } as unknown as QueueCard;
}

describe("the door of a blocked card with no folder", () => {
  it("opens the releases where no staged folder and no tunnel stand behind it", () => {
    expect(opensReleases(blockedCard(null, null))).toBe(true);
  });

  // Review finding 3: a blocked card with no folder is not always a profile rejection. A broken tracker key
  // (`tracker_auth`) blocks the same way and waits on the tracker's settings: the releases fix nothing there.
  it("keeps its own door for a block whose releases did not all fail the profile", () => {
    expect(opensReleases(blockedCard(null, null, false))).toBe(false);
    expect(opensReleases({ ...blockedCard(null, null), allFiltered: undefined } as unknown as QueueCard)).toBe(false);
  });

  it("stays the identification for a staged folder or a tunnel", () => {
    expect(opensReleases(blockedCard("folder-id", null))).toBe(false);
    expect(opensReleases(blockedCard(null, "tunnel-id"))).toBe(false);
  });
});

describe("the follow panel of a blocked follow with no folder", () => {
  const facts = (toReleases: boolean) => ({
    follow: { title: "LOLA", kind: "movie", status: "pending" }, isFilm: true, isFollowed: true, incomplete: false,
    toTake: false, toResolve: true, toReleases, plexMatch: false, plexNotFound: false, tunnelError: false,
    closure: null, setAside: false, hasSheet: true, resolveMedium: null, errorMedium: null, setAsideMedium: null,
    inLibrary: false, followOffer: null,
  }) as unknown as FollowFacts;

  it("leads with the releases, not the identification, and does not offer them twice", () => {
    const primary = primaryAction(facts(true));
    expect(primary.target).toEqual({ releases: "LOLA" });
    expect(secondaryActions(facts(true)).filter((one) => one?.target?.releases !== undefined)).toEqual([]);
  });

  it("keeps the identification for a block that has a folder", () => {
    expect(primaryAction(facts(false)).target).toMatchObject({ resolution: "LOLA" });
  });
});
