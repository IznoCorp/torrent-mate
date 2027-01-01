// What a follow's wanted rows say, counted per outcome, on its card and its panel (row 633, row 631 finding 2).
//
// WHAT MAKES THIS NON-VACUOUS. « Unknown Serial Killers of America » has no catalogue and 18 wanted rows, every one
// searched and nothing found: its card said « — · Non vérifié · 187 recherches » and no word of what the searches
// found, because the card's outcome sentence is drawn only for a `pending` follow. The founding rule stands (no
// catalogue ⇒ « Non vérifié »); the card and the panel ADD what the rows say, from the server's `askCounts`.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { producerFor, type PanelCache } from "../../ui/panel/contract";
import type { FollowFacts } from "./follow-facts";
import type { AcquisitionStatus } from "./queries";
import { acquisitionStatusQuery } from "./queries";
import type { Follow } from "./types";
import { askLine } from "./follow-vocabulary";
import "./panel-follow";

const schedule = vi.hoisted(() => ({ nextSearch: null as string | null | undefined }));
const held = vi.hoisted(() => ({ follows: [] as unknown[] }));
const facts = vi.hoisted(() => ({ value: null as unknown }));

vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useFollows: () => ({ data: held.follows, error: null, isError: false }),
  useGrabNextSearch: () => ({ data: schedule.nextSearch }),
}));
vi.mock("./follow-facts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./follow-facts")>()),
  followFacts: () => facts.value,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "", followMode: "list", pill: "tout", filter: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }) },
}));
vi.mock("../../lib/account", async (importOriginal) => {
  const rights = { known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true };
  return { ...(await importOriginal<typeof import("../../lib/account")>()), useRights: () => rights, heldRights: () => rights };
});

const NOTHING = { foundNothing: 18, allFiltered: 0, inconclusive: 0, notSearched: 0 };

/** The follow whose shape the row names: no catalogue, so « Non vérifié »; eighteen asks; a hundred and eighty-seven searches. */
const unknownSerialKillers: Follow = {
  title: "Unknown Serial Killers of America",
  kind: "show",
  year: 2024,
  status: "unverified",
  showStatus: null,
  addedAt: 1_700_000_000,
  nextAirDate: null,
  searches: 187,
  fresh: false,
  ids: { tvdb: 1 },
  poster: null,
  askCounts: NOTHING,
};

/** The Suivis tab's visible text with these follows held and this next fire served. */
async function tabText(follows: Follow[], nextSearch: string | null | undefined): Promise<string> {
  const { FollowsTab } = await import("./follows-tab");
  schedule.nextSearch = nextSearch;
  held.follows = follows;
  return renderToStaticMarkup(createElement(FollowsTab)).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
}

/** The words of the follow's sheet, as one string. */
function panelWords(follow: Follow, nextSearch: string | null): string {
  facts.value = {
    follow, seasons: [], seasonsPending: false, catalogue: null, isFilm: false, incomplete: false, isFollowed: true, inLibrary: false,
    stage: null, toTake: false, toResolve: false, plexMatch: false, tunnelError: false, failures: [], closure: null, setAside: false,
    hasSheet: true, fraction: null,
  } as unknown as FollowFacts;
  const status = { cadence: "40 3,15 * * *", nextSearch, runState: null } as unknown as AcquisitionStatus;
  const cache: PanelCache = {
    held: <Result,>(key: readonly unknown[]) =>
      JSON.stringify(key) === JSON.stringify(acquisitionStatusQuery.queryKey) ? (status as unknown as Result) : undefined,
  };
  const descriptor = producerFor("media")?.("follow:unknown", cache);
  if (!descriptor) throw new Error("the follow sheet has no descriptor");
  return JSON.stringify(descriptor);
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("the line a follow's asks make", () => {
  it("counts the asks and says their one outcome", () => {
    expect(askLine(NOTHING)).toBe("18 demandes · rien trouvé"); // french-ok: the rendered line the test asserts, from fr.json's words
  });

  it("says 1 demande in the singular", () => {
    expect(askLine({ ...NOTHING, foundNothing: 1 })).toBe("1 demande · rien trouvé"); // french-ok: the rendered line the test asserts, from fr.json's words
  });

  it("counts each outcome apart where the asks differ", () => {
    expect(askLine({ foundNothing: 12, allFiltered: 4, inconclusive: 1, notSearched: 1 }))
      .toBe("18 demandes · 12 rien trouvé, 4 hors profil, 1 sans conclusion, 1 pas encore cherchée"); // french-ok: the rendered line the test asserts, from fr.json's words
  });

  it("says nothing of a follow whose asks are none", () => {
    expect(askLine({ foundNothing: 0, allFiltered: 0, inconclusive: 0, notSearched: 0 })).toBeNull();
  });
});

describe("the Suivis card of a follow with no catalogue and concluded searches", () => {
  const FIRE = new Date(2026, 7, 10, 15, 40).toISOString();

  it("adds the count per outcome and keeps « Non vérifié » and the searches", async () => {
    const text = await tabText([unknownSerialKillers], FIRE);
    expect(text).toContain("18 demandes · rien trouvé"); // french-ok: the rendered line the test asserts, from fr.json's words
    expect(text).toContain(i18next.t("screens.acquisition.status.unverified"));
    expect(text).toContain(i18next.t("screens.acquisition.searchesMany", { count: 187 }));
  });

  it("says when the next search is, where one is scheduled", async () => {
    expect(await tabText([unknownSerialKillers], FIRE)).toContain("Prochaine recherche à 15 h 40."); // french-ok: the rendered line the test asserts, from fr.json's words
  });

  // THE SAME WORDS ON EVERY ROW said nothing of one: the line over the list says it, and each sheet.
  it("leaves it to its sheet, where the server schedules none", async () => {
    expect(await tabText([unknownSerialKillers], null)).not.toContain(i18next.t("screens.acquisition.nextSearchNone"));
  });

  it("says nothing of asks for a follow the server serves no counts of", async () => {
    const { askCounts: unused, ...bare } = unknownSerialKillers;
    expect(unused).toBeDefined();
    expect(await tabText([bare], FIRE)).not.toContain("demande");
  });
});

describe("a followed show whose next episode is dated", () => {
  const dated: Follow = { ...unknownSerialKillers, status: "up_to_date", nextAirDate: "2099-01-03" };

  it("says the day on its card, after what the card already says", async () => {
    const text = await tabText([dated], null);
    expect(text).toContain("187 recherches · prochain épisode le 3 janv. 2099"); // french-ok: the rendered line the test asserts, from fr.json's words
  });

  it("says it on its sheet", () => {
    expect(panelWords(dated, null)).toContain("Prochain épisode le 3 janv. 2099."); // french-ok: the rendered line the test asserts, from fr.json's words
  });
});

describe("the follow sheet of the same follow", () => {
  it("adds the same line, with the next search", () => {
    const at = new Date(2026, 7, 10, 9, 45).toISOString();
    expect(panelWords(unknownSerialKillers, at)).toContain("18 demandes · rien trouvé. Prochaine recherche à 9\u00a0h\u00a045."); // french-ok: the rendered line the test asserts, from fr.json's words
  });

  it("says none is scheduled, where the server schedules none", () => {
    expect(panelWords(unknownSerialKillers, null)).toContain(
      `18 demandes · rien trouvé. ${i18next.t("screens.acquisition.nextSearchNone")}`); // french-ok: the rendered line the test asserts, from fr.json's words
  });

  it("draws no line for a follow with no counts", () => {
    const { askCounts: unused, ...bare } = unknownSerialKillers;
    expect(unused).toBeDefined();
    expect(panelWords(bare, null)).not.toContain("demande");
  });
});
