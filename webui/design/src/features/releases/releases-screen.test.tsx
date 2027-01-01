// The release list's empty note, read over a list WITH candidates: « None of them fits? » says the candidates were
// all turned down; the « no release matches the profile » sentence is for an answer with no candidate at all.
//
// WHAT THIS HOLDS THAT NOTHING ELSE DOES: the wording's choice between the two answers, read from the rendered
// screen rather than from the catalogue. The sentence is written out here, not read back from fr.json.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Release } from "./types";
import type { Schemas } from "../../lib/contract-schemas";
import { dateLabel } from "../../lib/clock";
import { outcomeSentence } from "../../lib/follow-outcome";
import {
  REFUSED_FOLLOWS,
  refusedFollow,
} from "../../mocks/refused-follow-samples";

type Follow = Schemas["Follow"];

// The candidates the read answers with, set per test.
const reads = vi.hoisted(() => ({
  releases: [] as unknown[] | undefined,
  failed: false,
  queueFailed: false,
  follows: [] as unknown[],
  queue: undefined as { inFlight: unknown[]; arrivals: unknown[]; blocked: unknown[] } | undefined,
  followsRead: true,
  noTracker: false,
  title: "Dune",
  // The key the screen's address carries, and the season asked once the server holds under it.
  key: undefined as string | undefined,
  requests: undefined as unknown[] | undefined,
}));
// What the account holds, and whether it asked for the medium.
const may = vi.hoisted(() => ({ rights: [] as string[], own: true }));
vi.mock("../../lib/account", async (original) => ({
  ...(await original<typeof import("../../lib/account")>()),
  heldRights: () => ({ forbidden: [], id: "me", holds: (right: string) => may.rights.includes(right), holdsAny: () => false }),
}));
vi.mock("../../lib/rights", async (original) => ({
  ...(await original<typeof import("../../lib/rights")>()), isOwn: () => may.own,
}));
vi.mock("./no-tracker", () => ({ useNoTrackerOn: (asked: boolean) => asked && reads.noTracker }));
vi.mock("@tanstack/react-router", () => ({
  useParams: () => ({ title: reads.title }),
  // The key the door wrote: the one a test poses, else that of the follow it serves, else the default film's.
  useSearch: () => {
    const [id] = Object.entries((reads.follows[0] as { ids?: Record<string, number> } | undefined)?.ids ?? { tmdb: 438631 });
    return { key: reads.key ?? `${id[0]}:${id[1]}` };
  },
}));
vi.mock("../../lib/own-quality", () => ({
  useFollowOf: (key: string) =>
    (reads.follows as { ids?: Record<string, number> }[]).find((one) =>
      Object.entries(one.ids ?? {}).some(([provider, id]) => `${provider}:${id}` === key)),
  useFollowsRead: () => reads.followsRead,
  useRequestOf: (key: string | null) => ({ data: key === null ? undefined : reads.requests }),
}));
vi.mock("./queries", () => ({
  useReleases: () => ({ data: reads.releases, isError: reads.failed }),
}));
vi.mock("../../lib/engine-drawing", () => ({
  useEngineDrawing: () => ({ icons: {} }),
}));
vi.mock("../../ui/icon", () => ({ Icon: () => null }));
vi.mock("../../lib/queue", () => ({
  useAcquisitionQueue: () => ({ data: reads.queue, isError: reads.queueFailed }),
}));
vi.mock("../../lib/store-access", () => ({
  useStoreContent: () => ({ state: { scen: "" } }),
}));
vi.mock("../../lib/mock-sample", () => ({ readsTheMocksSample: () => false }));

/** A candidate release, with the fields the row draws. */
const candidate = (name: string): Release =>
  ({
    name,
    resolution: "1080p",
    source: "WEB-DL",
    language: "fr",
    seeders: 12,
    sizeGigabytes: 2.5,
    score: 80,
    tracker: "c411",
    ratioCost: { sizeBytes: 2.5 * 1024 ** 3, downloadFactor: null, costBytes: null },
  }) as Release;

/** A film looked for under the screen's default title: a standing follow with an open ask. */
const SOUGHT = { title: "Dune", ids: { tmdb: 438631 }, kind: "movie", status: "pending" };

beforeEach(() => {
  may.rights = ["acquisition.quality.own", "configuration.view"];
  may.own = true;
  reads.noTracker = false;
  reads.title = "Dune";
  reads.key = undefined;
  reads.requests = undefined;
  reads.follows = [SOUGHT];
  reads.queue = undefined;
  reads.followsRead = true;
});

describe("the way out when nothing passes", () => {
  // AN ACCOUNT WAS LED to a page where it could change nothing (preprod, 2027-01-01).
  it("offers the profile, and the advice to widen it, to whom may settle it alone", async () => {
    const { ReleasesScreen } = await import("./releases-screen");
    const advice = i18next.t("screens.releases.emptyBody");
    reads.releases = [];
    reads.follows = [{ ...SOUGHT, searchCount: 1 }];
    const drawn = () => renderToStaticMarkup(createElement(ReleasesScreen)).replaceAll("&#x27;", "'");
    expect(drawn()).toContain(advice);
    may.rights = [];
    expect(drawn()).not.toContain("data-profile=");
    expect(drawn()).not.toContain(advice);
    may.rights = ["acquisition.quality.own"];
    may.own = false;
    expect(drawn()).not.toContain("data-profile=");
  });

  it("opens the profile of a standing follow, and of a season asked once, never of a title nothing asks for", async () => {
    const { ReleasesScreen } = await import("./releases-screen");
    reads.releases = [];
    reads.follows = [{ ...SOUGHT, ids: { tmdb: 438631 }, searchCount: 1 }];
    expect(renderToStaticMarkup(createElement(ReleasesScreen))).toContain('data-profile="Dune"');
    reads.follows = [];
    reads.queue = { inFlight: [], arrivals: [], blocked: [{ title: "Dune", ids: { tmdb: 438631 }, kind: "show", season: 1, acquisitionId: "a-1" }] };
    expect(renderToStaticMarkup(createElement(ReleasesScreen))).not.toContain("data-profile=");
    reads.queue = { inFlight: [], arrivals: [], blocked: [{ title: "Dune", kind: "show", ids: { tvdb: 4242 }, season: 1, acquisitionId: "a-1" }] };
    reads.key = "tvdb:4242";
    reads.requests = [{ ...SOUGHT, ids: { tvdb: 4242 } }];
    expect(renderToStaticMarkup(createElement(ReleasesScreen))).toContain('data-follow-key="tvdb:4242"');
  });
});

/** The visible text of the screen, whitespace folded. */
async function screenText(): Promise<string> {
  await i18next.changeLanguage("fr");
  const { ReleasesScreen } = await import("./releases-screen");
  const html = renderToStaticMarkup(createElement(ReleasesScreen));
  return html
    .replace(/<[^>]*>/g, "")
    .replace(/&#x27;/g, "'")
    .replace(/[ \n]+/g, " ");
}

describe("the release list's empty note", () => {
  it("reads « None of them fits? » over a list with candidates", async () => {
    reads.releases = [candidate("Dune.2021.1080p.WEB-DL")];
    expect(await screenText()).toContain("Aucune ne convient ?"); // french-ok: the empty note's title over candidates
  });

  it("reads « no release matches the profile » over an answer with no candidate", async () => {
    reads.releases = [];
    const text = await screenText();
    expect(text).toContain("Aucune release conforme au profil."); // french-ok: the empty note's title over no candidate
    expect(text).not.toContain("Aucune ne convient ?"); // french-ok: the title that must not show over no candidate
  });
});

// The releases screen of a follow whose last search kept nothing says what « Suivis » says (row 857),
// never « 0 candidat retenu » beside it.
describe("the release list of a follow whose last search kept nothing", () => {
  it("releases-refused-french-only: says how many were found and that none is in French", async () => {
    reads.title = REFUSED_FOLLOWS.frenchOnly.title;
    reads.follows = [refusedFollow("frenchOnly")];
    reads.releases = [];
    const text = await screenText();
    expect(text).toContain("3 trouvées, aucune en français"); // french-ok: the ruled sentence, refused.language.vf_other
    expect(text).not.toContain("0 candidat"); // french-ok: the count line it replaces
    expect(text).not.toContain("Aucune release conforme au profil."); // french-ok: the note title it replaces
  });

  it("releases-nothing-on-trackers: says the trackers returned nothing", async () => {
    reads.title = REFUSED_FOLLOWS.nothingOnTrackers.title;
    reads.follows = [refusedFollow("nothingOnTrackers")];
    reads.releases = [];
    const text = await screenText();
    expect(text).toContain("Aucune release trouvée sur les trackers"); // french-ok: the ruled sentence
    expect(text).not.toContain("0 candidat"); // french-ok: the count line it replaces
    // NO PROFILE LISTS WHAT NO TRACKER HOLDS: the advice to widen it sent to a page that changes nothing.
    expect(text).not.toContain("Élargir le profil"); // french-ok: the advice it must not give
    expect(text).not.toContain("Ouvrir le profil de qualité"); // french-ok: the button it must not draw
    expect(text).toContain("Prochaine recherche"); // french-ok: what it says instead
  });

  it("says the same of a follow carried from the version before, whose asks alone are served", async () => {
    reads.title = REFUSED_FOLLOWS.nothingOnTrackers.title;
    const asks = { foundNothing: 2, allFiltered: 0, inconclusive: 0, notSearched: 0 };
    const { searchRefusals: unused, nextSearchAt: none, ...carried } = refusedFollow("nothingOnTrackers");
    expect([unused, none]).not.toContain(undefined);
    reads.follows = [{ ...carried, askCounts: asks }];
    reads.releases = [];
    const text = await screenText();
    expect(text).toContain("Aucune release trouvée sur les trackers"); // french-ok: the ruled sentence
    expect(text).not.toContain("Élargir le profil"); // french-ok: the advice it must not give
    expect(text).not.toContain("Prochaine recherche"); // french-ok: a date the server does not give

    // ONE ASK SET ASIDE BY THE PROFILE, and widening it may list a release: the advice stands.
    reads.follows = [{ ...carried, askCounts: { ...asks, allFiltered: 1 } }];
    expect(await screenText()).toContain("Élargir le profil"); // french-ok: the advice it keeps
  });
});

// A tracker down at the search: its releases are missing from the list a person picks from, and the list says so.
describe("releases found while a tracker did not answer", () => {
  it("names the tracker over the list, and nothing where all answered", async () => {
    reads.title = REFUSED_FOLLOWS.frenchOnly.title;
    const follow = { ...refusedFollow("frenchOnly"), searchRefusals: undefined, allFiltered: undefined };
    reads.releases = [candidate("Quiet.Harbour.2021.MULTi.1080p.WEB-DL")];
    reads.follows = [{ ...follow, searchSetAside: { rawCount: 1, causes: [], acceptedAudio: ["VF"], unansweredTrackers: ["C411"] } }];
    const sentence = i18next.t("screens.acquisition.unanswered", { count: 1, trackers: "C411" });
    expect(await screenText()).toContain(sentence);
    reads.follows = [follow];
    expect(await screenText()).not.toContain(sentence);
  });
});

// Two films bear the title and no name states the year: the engine takes none, and the list is a person's to read.
describe("releases whose name does not state the year", () => {
  const unsaid = (name: string) => ({ ...candidate(name), yearUnsaid: true });

  it("says it on the release, beside one that states it", async () => {
    reads.releases = [candidate("Mulan.2020.1080p.WEB-DL"), unsaid("Mulan.1080p.WEB-DL")];
    const text = await screenText();
    expect(text.split(i18next.t("screens.releases.yearUnsaid"))).toHaveLength(2);
    expect(text).toContain(i18next.t("screens.releases.pickCurrent"));
    expect(text).not.toContain(i18next.t("screens.releases.yearUnsaidAll"));
  });

  it("says none is taken by itself, and calls none retained, where the search kept them for a pick", async () => {
    reads.title = REFUSED_FOLLOWS.frenchOnly.title;
    reads.follows = [{
      ...refusedFollow("frenchOnly"),
      searchRefusals: { rawCount: 4, causes: [{ cause: "language", count: 2 }, { cause: "year", count: 2 }], acceptedAudio: ["VF"] },
    }];
    reads.releases = [unsaid("Mulan.1080p.WEB-DL"), unsaid("Mulan.720p.WEB-DL")];
    const text = await screenText();
    expect(text).toContain(i18next.t("screens.releases.yearUnsaidAll"));
    expect(text).not.toContain(i18next.t("screens.releases.qhint"));
    expect(text).not.toContain(i18next.t("screens.releases.pickCurrent"));
    expect(text).toContain(i18next.t("screens.releases.pickThis"));
  });

  it("says why none is taken where the search kept them for being too light for the film", async () => {
    reads.title = REFUSED_FOLLOWS.frenchOnly.title;
    reads.follows = [{
      ...refusedFollow("frenchOnly"),
      searchRefusals: { rawCount: 1, causes: [{ cause: "undersized", count: 1 }], acceptedAudio: ["VF"] },
    }];
    reads.releases = [candidate("Quiet.Harbour.2021.1080p.WEB-DL")];
    const text = await screenText();
    expect(text).toContain(i18next.t("screens.releases.undersizedAll"));
    expect(text).not.toContain(i18next.t("screens.releases.pickCurrent"));
    expect(text).toContain(i18next.t("screens.releases.pickThis"));
  });

  // A series lists the releases of several requests: those of one season alone may be too light.
  it("says it on the release of the request it is said of, beside another request's", async () => {
    const card = (season: number, cause: string) => ({
      title: "Dune", ids: { tmdb: 438631 }, kind: "show", season, episode: null, acquisitionId: `a-${season}`,
      searchRefusals: { rawCount: 1, causes: [{ cause, count: 1 }], acceptedAudio: ["VF"] },
    });
    const pack = (season: number) => ({ ...candidate(`Dune.S0${season}.1080p.WEB-DL`), id: `r-${season}`, season, episode: null });
    const word = i18next.t("surfaces.ladder.undersized");
    reads.queue = { inFlight: [card(1, "undersized"), card(2, "language")], arrivals: [], blocked: [] };
    reads.releases = [pack(1), pack(2)];
    const mixed = await screenText();
    expect(mixed.split(word)).toHaveLength(2);
    expect(mixed).not.toContain(i18next.t("screens.releases.undersizedAll"));
    // The first of the list is not the one retained.
    expect(mixed).not.toContain(i18next.t("screens.releases.qhint"));
    expect(mixed).not.toContain(i18next.t("screens.releases.pickCurrent"));

    reads.releases = [pack(1)];
    const alone = await screenText();
    expect(alone).toContain(i18next.t("screens.releases.undersizedAll"));
    // Said once, by the sentence: no chip repeats it.
    expect(alone.split(word)).toHaveLength(2);
  });

  // The releases stay listed through a search that concluded nothing: so does why none is taken.
  it.each([
    ["an outage", false],
    ["a dead swarm", true],
  ])("still says it after a search that concluded nothing (%s)", async (_kind, seeders) => {
    reads.title = REFUSED_FOLLOWS.frenchOnly.title;
    const causes = [...(seeders ? [{ cause: "seeders" as const, count: 2 }] : []), { cause: "year" as const, count: 2 }];
    const follow = {
      ...refusedFollow("frenchOnly"), status: "unverified" as const, allFiltered: undefined, searchInconclusive: true,
      searchRefusals: { rawCount: 2, causes, acceptedAudio: ["VF" as const] },
    };
    reads.follows = [follow];
    reads.releases = [unsaid("Mulan.1080p.WEB-DL"), unsaid("Mulan.720p.WEB-DL")];
    const text = await screenText();
    expect(text).toContain(i18next.t("screens.releases.yearUnsaidAll"));
    expect(text).not.toContain(i18next.t("screens.releases.qhint"));
    // THE CARD SAYS WHAT THE LAST SEARCH MET, never the count of the one before it.
    expect(outcomeSentence(follow as unknown as Follow, i18next.t)).toBe(seeders
      ? i18next.t("screens.acquisition.verdictSentence", { verdict: i18next.t("screens.acquisition.refused.seeders.tooFew", { count: 2 }) })
      : i18next.t("screens.acquisition.searchInconclusive"));
  });
});

// Row 903: while the answer is out the screen said « 0 candidats retenus par le profil de qualité » and the empty
// note — a false sentence about the profile. Pending, it says it is searching; failed, that the search did not
// answer; « 0 candidats » is said of a landed empty answer only.
describe("the release list before its answer lands", () => {
  const COUNT = () => i18next.t("screens.releases.rescount", { count: 0 });

  const FAILED = () => i18next.t("surfaces.error.lead", { subject: i18next.t("screens.releases.subject") });

  it("says it is searching, and nothing of the profile, while the answer is out", async () => {
    reads.releases = undefined;
    reads.failed = false;
    const text = await screenText();
    expect(text).toContain(i18next.t("screens.releases.searching"));
    expect(text).not.toContain(COUNT());
    expect(text).not.toContain(i18next.t("screens.releases.emptyBody"));
  });

  it("says the search did not answer when its read failed", async () => {
    reads.releases = undefined;
    reads.failed = true;
    const text = await screenText();
    expect(text).toContain(FAILED());
    // A FAILED READ OFFERS A WAY TO ASK IT AGAIN.
    expect(text).toContain(i18next.t("surfaces.error.retry"));
    expect(text).not.toContain(i18next.t("screens.releases.searching"));
    expect(text).not.toContain(COUNT());
  });

  it("says the search did not answer when the queue it waits on failed, never « searching » for ever", async () => {
    // The search is asked only once the queue answered: on a failed queue read it is never asked, so its own read
    // neither lands nor fails.
    reads.releases = undefined;
    reads.failed = false;
    reads.queueFailed = true;
    try {
      const text = await screenText();
      expect(text).toContain(FAILED());
      expect(text).not.toContain(i18next.t("screens.releases.searching"));
    } finally {
      reads.queueFailed = false;
    }
  });

  it("counts 0 candidates on a landed empty answer, and says nothing of searching", async () => {
    reads.releases = [];
    reads.failed = false;
    const text = await screenText();
    expect(text).toContain(COUNT());
    expect(text).not.toContain(i18next.t("screens.releases.searching"));
  });
});

// Journeys of 2026-12-25: the screen of a title nothing is sought under — a removed follow reached by its address,
// a series up to date — said « 0 candidat retenu par le profil de qualité » and « Élargir le profil… », blaming
// the profile for an emptiness that is « nothing is being acquired ».
describe("the release list of a title nothing is sought under", () => {
  const COUNT = () => i18next.t("screens.releases.rescount", { count: 0 });

  it("says nothing is being acquired when no follow carries the title, and nothing of the profile", async () => {
    reads.follows = [];
    reads.releases = [];
    const text = await screenText();
    expect(text).toContain(i18next.t("screens.releases.nothingSought"));
    expect(text).not.toContain(COUNT());
    expect(text).not.toContain("Aucune release conforme au profil."); // french-ok: the note title that blamed the profile
    expect(text).not.toContain(i18next.t("screens.releases.emptyBody"));
    expect(text).not.toContain(i18next.t("screens.releases.openProfile"));
  });

  it.each(["up_to_date", "ended"])("says it of a follow that is %s", async (status) => {
    reads.follows = [{ title: "Dune", ids: { tmdb: 438631 }, kind: "show", status }];
    reads.releases = [];
    const text = await screenText();
    expect(text).toContain(i18next.t("screens.releases.nothingSought"));
    expect(text).not.toContain(COUNT());
  });

  // A ONE-OFF REQUEST is never among the follows, nor is another account's follow for an account that does not
  // see the others': no follow carries the title while the queue holds its open items.
  it("does not say it while the queue holds an open item of the title no follow lists", async () => {
    reads.follows = [];
    reads.queue = { inFlight: [], arrivals: [], blocked: [{ title: "Dune", ids: { tmdb: 438631 }, season: 2, acquisitionId: "a-1" }] };
    reads.releases = [];
    const text = await screenText();
    expect(text).not.toContain(i18next.t("screens.releases.nothingSought"));
    expect(text).toContain(COUNT());
    // NO FOLLOW HOLDS IT: there is no profile page to open.
    expect(text).not.toContain(i18next.t("screens.releases.openProfile"));
  });

  it("says it when the queue answered and holds nothing of the title", async () => {
    reads.follows = [];
    reads.queue = { inFlight: [], arrivals: [], blocked: [{ title: "Silo", ids: { tmdb: 125988 }, season: 2, acquisitionId: "a-2" }] };
    reads.releases = [];
    expect(await screenText()).toContain(i18next.t("screens.releases.nothingSought"));
  });

  it("does not say it before the follows were read", async () => {
    reads.follows = [];
    reads.followsRead = false;
    reads.releases = [];
    expect(await screenText()).not.toContain(i18next.t("screens.releases.nothingSought"));
  });
});

// Journeys of 2026-12-25: the picker exists to show why the engine ranked so, and was served no tracker — a
// criterion of the score, and the account a grab spends.
describe("a release's row", () => {
  it("names the tracker that offers it", async () => {
    reads.releases = [{ ...candidate("Dune.2021.1080p.WEB-DL"), tracker: "lacale" }];
    const { ReleasesScreen } = await import("./releases-screen");
    const html = renderToStaticMarkup(createElement(ReleasesScreen));
    expect(html).toMatch(/data-chip="tracker"[^>]*>lacale</);
  });

  it("says « Freeleech » of a release its tracker states free, and nothing of a counted or an unsaid one", async () => {
    reads.releases = [
      { ...candidate("Dune.2021.1080p.WEB-DL-FREE"), freeleech: true },
      { ...candidate("Dune.2021.1080p.WEB-DL-COUNTED"), freeleech: false },
      { ...candidate("Dune.2021.1080p.WEB-DL-UNSAID"), freeleech: null },
    ];
    const { ReleasesScreen } = await import("./releases-screen");
    const html = renderToStaticMarkup(createElement(ReleasesScreen));
    expect(html.match(/data-chip="freeleech"/g)).toHaveLength(1);
    expect(html).toMatch(/data-chip="freeleech"[^>]*>Freeleech</);
    expect(html.indexOf('data-chip="freeleech"')).toBeLessThan(html.indexOf("WEB-DL-COUNTED"));
  });

  it("says what a release costs in ratio: its size counted, a part of it, or unknown — never free unsaid", async () => {
    const sizeBytes = 2.5 * 1024 ** 3;
    reads.releases = [
      { ...candidate("FREE"), freeleech: true, ratioCost: { sizeBytes, downloadFactor: 0, costBytes: 0 } },
      { ...candidate("COUNTED"), freeleech: false, ratioCost: { sizeBytes, downloadFactor: 1, costBytes: sizeBytes } },
      { ...candidate("HALF"), freeleech: false, ratioCost: { sizeBytes, downloadFactor: 0.5, costBytes: sizeBytes / 2 } },
      { ...candidate("UNSAID"), freeleech: null },
    ];
    const { ReleasesScreen } = await import("./releases-screen");
    const html = renderToStaticMarkup(createElement(ReleasesScreen));
    // french-ok: the rendered words
    expect([...html.matchAll(/data-chip="ratio-cost"[^>]*>([^<]+)</g)].map((found) => found[1])).toEqual([
      "Coût ratio : 2,5 Gio", "Coût ratio : 1,3 Gio (50 % de la taille)", "Coût ratio : inconnu", // french-ok: the rendered words
    ]);
  });
});

// The ratio's setting (`acquire.prefer_low_ratio_cost`): when cost decided which release comes first, its row says why.
describe("the first release's line", () => {
  const drawn = async (firstForCost: Release["firstForCost"]) => {
    reads.releases = [{ ...candidate("Dune.2021.1080p.WEB-DL"), firstForCost }];
    const { ReleasesScreen } = await import("./releases-screen");
    return renderToStaticMarkup(createElement(ReleasesScreen));
  };

  it("says it is freeleech, or that the ratio stands better on its tracker", async () => {
    expect(await drawn("freeleech")).toContain("elle est en freeleech et n"); // french-ok: the rendered words
    expect(await drawn("tracker")).toContain("votre ratio se porte mieux sur ce tracker"); // french-ok: the rendered words
  });

  it("keeps its usual words when cost decided nothing", async () => {
    const html = await drawn(null);
    expect(html).not.toContain("pour le ratio"); // french-ok: the rendered words
    expect(html).toContain("la plus légère"); // french-ok: the rendered words
  });
});

// A medium whose follow was removed after a release was grabbed (preprod reading of 2026-12-26, « Avatar 5 »): the
// server answers no candidate by construction, and the screen blamed the quality profile because the title's card
// counted as an acquisition under way.
describe("the release list of a title whose release was already taken, its follow removed", () => {
  const RUNGS = ["requested", "searched", "grabbed", "downloading", "arrived"];
  const cardAt = (done: number) => ({
    title: "Dune", ids: { tmdb: 438631 },
    ladder: RUNGS.map((rung, index) => ({ rung, state: index < done ? "done" : index === done ? "now" : "pending" })),
  });

  it("says a release was already taken, and neither blames nor opens the profile", async () => {
    reads.follows = [];
    reads.releases = [];
    reads.queue = { inFlight: [], arrivals: [], blocked: [cardAt(4)] };
    const text = await screenText();
    expect(text).toContain(i18next.t("screens.releases.alreadyTaken"));
    expect(text).not.toContain(i18next.t("screens.releases.rescount", { count: 0 }));
    expect(text).not.toContain(i18next.t("screens.acquisition.noConformRelease"));
    expect(text).not.toContain(i18next.t("screens.releases.openProfile"));
  });

  it("keeps the count line while the title's search still runs", async () => {
    reads.follows = [];
    reads.releases = [];
    reads.queue = { inFlight: [cardAt(1)], arrivals: [], blocked: [] };
    const text = await screenText();
    expect(text).not.toContain(i18next.t("screens.releases.alreadyTaken"));
    expect(text).toContain(i18next.t("screens.acquisition.noConformRelease"));
  });
});

// A film never searched has no candidate for the profile to keep: the screen says what it waits on, and advises
// nothing about the profile.
describe("the release list of a medium nothing was searched for yet", () => {
  const nothingOfTheProfile = (text: string) => {
    expect(text).not.toContain(i18next.t("screens.releases.rescount", { count: 0 }));
    expect(text).not.toContain(i18next.t("screens.releases.widenProfile"));
  };

  beforeEach(() => {
    reads.releases = [];
    reads.failed = false;
    reads.title = "Secret";
  });

  it("says the date of a film that is not out", async () => {
    reads.follows = [{ title: "Secret", ids: { tmdb: 438631 }, kind: "movie", status: "pending", searches: 0, releaseDate: "2027-12-17" }];
    const text = await screenText();
    expect(text).toContain(i18next.t("screens.releases.notReleased", { date: dateLabel("2027-12-17") }));
    nothingOfTheProfile(text);
  });

  it("says a film announced with no date", async () => {
    reads.follows = [{ title: "Secret", ids: { tmdb: 438631 }, kind: "movie", status: "pending", searches: 0, releaseUndated: true }];
    const text = await screenText();
    expect(text).toContain(i18next.t("screens.releases.notReleasedUndated"));
    nothingOfTheProfile(text);
  });

  it("says that no search has run", async () => {
    reads.follows = [{ title: "Secret", ids: { tmdb: 438631 }, kind: "movie", status: "pending", searches: 0 }];
    const text = await screenText();
    expect(text).toContain(i18next.t("screens.releases.neverSearched"));
    nothingOfTheProfile(text);
  });

  // `searches` COUNTS CONCLUDED SEARCHES ALONE: one that met an outage or a refused key is refunded, and the picker said
  // « no search has run » where the follow's own card said the last search concluded nothing.
  it.each([
    ["searchInconclusive", { searchInconclusive: true }],
    ["searchKeyRefused", { searchInconclusive: true, searchKeyRefused: true }],
  ])("says what the card says of a follow searched with no conclusion (%s)", async (key, served) => {
    for (const searches of [0, 2]) {
      const follow = { title: "Secret", ids: { tmdb: 438631 }, kind: "movie", status: "pending", searches, ...served };
      reads.follows = [follow];
      const text = await screenText();
      expect(text).toContain(i18next.t(`screens.acquisition.${key}`));
      expect(outcomeSentence(follow as unknown as Follow, i18next.t)).toBe(i18next.t(`screens.acquisition.${key}`));
      expect(text).not.toContain(i18next.t("screens.releases.neverSearched"));
      nothingOfTheProfile(text);
    }
  });

  it("goes on counting the candidates of a search that ran", async () => {
    reads.follows = [{ title: "Secret", ids: { tmdb: 438631 }, kind: "movie", status: "pending", searches: 2 }];
    expect(await screenText()).toContain(i18next.t("screens.releases.rescount", { count: 0 }));
  });
});

describe("a search that concluded nothing with no tracker switched on", () => {
  it("says no tracker is enabled, in place of « sans conclusion »", async () => {
    await i18next.changeLanguage("fr");
    const { ReleasesScreen } = await import("./releases-screen");
    reads.releases = [];
    reads.follows = [{ ...SOUGHT, searches: 1, searchInconclusive: true }];
    reads.noTracker = true;
    const html = renderToStaticMarkup(createElement(ReleasesScreen)).replaceAll("&#x27;", "'");
    expect(html).toContain(i18next.t("screens.releases.noTrackerOn"));
    expect(html).not.toContain(i18next.t("screens.acquisition.searchInconclusive"));
  });
});
