// The decision surfaces on what the v1 server serves, not on the maquette's mocks (row 146, report-142).
//
// On the maquette a decision's `folder` is the card's own title, so a screen that found the decision by
// that name looked right. The server serves the ABSOLUTE staging path of the folder the sort renamed, and
// the card is still titled by the release: the two never match, and three surfaces drew it:
//
//   1. « Résoudre » said « aucun candidat » while the decision held five — the screen looked the pending
//      decision up by the folder's name; the contract joins a decision to its card by `mediaId`.
//   2. « Réglées récemment » drew each settled decision's `folder`: a local path on screen, where the
//      media's title is what the contract serves (`SettledDecision.title`).
//   3. « Chercher manuellement » opened « Identifier « » » with no name, and a search pre-filled with the
//      release's codec and group (« Pluto DVDRip XviD-TMDEV »), which no provider answers: « 0 résultat ».
//
// WHAT MAKES THIS NON-VACUOUS. Every decision here is shaped as the server serves it: an absolute `folder`
// that is not the release's name, a `mediaId` that differs from both. What is asserted is read off the
// rendered screen and off what the registered verb hands the doors, never off a helper's return value.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const RELEASE = "Pluto.FRENCH.DVDRip.XviD-TMDEV";
const STAGED_PATH = "/Volumes/Staging/001-MOVIES/Pluto";
const MEDIUM = "5f1e0c3a9b2d4e67";

type Verb = (value: string, element?: HTMLElement) => void;

// What the rendered screens read, and what the verb handed the doors.
const held = vi.hoisted(() => ({
  // What the screen's address carries beside its folder.
  search: {} as { medium?: string; journey?: string },
  verbs: new Map<string, Verb>(),
  pending: [] as unknown[],
  settled: [] as unknown[],
  // How the decisions read stands: answered, still out, or refused.
  read: "answered" as "answered" | "out" | "refused",
  state: {} as Record<string, unknown>,
  // The cards the cache holds, by the list that holds them.
  cards: { stuck: [], moving: [], settled: [], arrivals: [], blocked: [], inFlight: [] } as Record<string, unknown[]>,
  // The route's `$folder`, as the router hands it.
  param: "",
  written: [] as Record<string, unknown>[],
  added: [] as unknown[][],
  said: [] as string[],
}));

vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: Verb) => void held.verbs.set(name, run),
}));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: ({ message }: { message: string }) => void held.said.push(message) },
  panel: { close: () => undefined },
  screens: { add: (...args: unknown[]) => void held.added.push(args), resolution: () => undefined },
  bridge: { back: () => undefined },
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  redraw: () => undefined,
}));
vi.mock("../../lib/engine-drawing", () => ({
  useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }),
  posterArtwork: () => ({ source: undefined, icon: "", label: "?" }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => held.state,
  useStoreContent: () => 0,
  store: {
    read: () => ({ state: held.state }),
    write: (patch: Record<string, unknown>) => (held.written.push(patch), void Object.assign(held.state, patch)),
    touch: () => undefined,
  },
}));
vi.mock("../../lib/queue", async (original) => {
  const real = await original<typeof import("../../lib/queue")>();
  return {
    stagedMediumOf: real.stagedMediumOf,
    queueNow: () => ({ takeable: [], blocked: [], stuck: [] }),
    queueActions: undefined,
    useStaging: () => ({ data: { stuck: held.cards.stuck, moving: held.cards.moving, settled: held.cards.settled } }),
    useAcquisitionQueue: () => ({
      data: { takeable: [], inFlight: held.cards.inFlight, blocked: held.cards.blocked, arrivals: held.cards.arrivals },
    }),
  };
});
vi.mock("./plex-verbs", () => ({ heldMatch: () => null, answerMatch: async () => undefined }));
vi.mock("./decision-queries", () => ({
  useDecisions: () => (held.read === "answered"
    ? { data: { pending: held.pending, settled: held.settled }, isError: false }
    : { data: undefined, isError: held.read === "refused", error: null, refetch: () => undefined }),
  pendingMediumOf: () => undefined,
  filedDecisionOf: () => undefined,
  filedFolderOf: () => undefined,
}));
vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ folder: held.param }), useSearch: () => held.search }));

const { searchNameOf, sayResolved, resolveMedium } = await import("./resolution-verbs");
const { ResolutionScreen } = await import("./resolution-screen");
const { identityQuery } = await import("../../lib/library-identity");

/** A candidate, as the server serves one. */
const candidate = (title: string, id: number) => ({ title, year: 2020 + id % 5, provider: "tmdb", id, score: 1, poster: null });

/** The decision waiting on the sorted folder, as the server serves it: the folder is the staging path. */
const pendingDecision = () => ({
  id: "3", folder: STAGED_PATH, mediaId: MEDIUM, journeyId: null, kind: "movie", title: "Pluto",
  reason: "ambiguous", at: 1, candidates: [candidate("Pluto", 1), candidate("Pluto", 2), candidate("Pluto", 3)],
});

/** A decision settled, as the server serves it. */
const settledDecision = (folder: string, title: string) => ({
  id: "1", folder, mediaId: null, journeyId: null, kind: "movie", title, reason: "ambiguous",
  state: "resolved", at: 1, candidates: [], settledBy: "engine",
});

/** The candidates screen, drawn in French, its text only (the markup's apostrophes read back as typed). */
const screenText = (): string =>
  renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(ResolutionScreen)))
    .replace(/<[^>]*>/g, " ")
    .replace(/&#x27;/g, "'")
    .replace(/[ \n]+/g, " ");

beforeEach(async () => {
  held.search = {};
  held.pending = [];
  held.settled = [];
  held.read = "answered";
  held.state = {};
  held.cards = { stuck: [], moving: [], settled: [], arrivals: [], blocked: [], inFlight: [] };
  held.param = RELEASE;
  held.written.length = 0;
  held.added.length = 0;
  held.said.length = 0;
  await i18next.changeLanguage("fr");
});

describe("« Résoudre » on a decision whose folder is the server's staging path", () => {
  const none = i18next.t("screens.resolution.noCandidates");

  it("offers the candidates of the decision of the card it was opened from", () => {
    held.pending = [pendingDecision()];
    held.state = { resolveTarget: RELEASE, resolveMedium: MEDIUM };
    const text = screenText();
    expect(text).not.toContain(none);
    expect(text.match(/Pluto/g)?.length).toBeGreaterThanOrEqual(3);
  });

  it("finds the decision of a screen reached cold by the staged medium its address carries", () => {
    held.pending = [pendingDecision()];
    held.search = { medium: MEDIUM };
    expect(screenText()).not.toContain(none);
  });

  it.each(["stuck", "moving", "settled", "arrivals", "blocked", "inFlight"])(
    "takes no staged medium from a card in the cache's %s that merely bears the folder's name",
    (list) => {
      held.pending = [pendingDecision()];
      held.cards[list] = [{ title: RELEASE, mediaId: MEDIUM }];
      expect(screenText()).toContain(none);
    },
  );

  it("offers none where two cards of that title name two different folders, never the first one's", () => {
    held.pending = [pendingDecision()];
    held.cards.stuck = [{ title: RELEASE, mediaId: MEDIUM }, { title: RELEASE, mediaId: "aaaaaaaaaaaaaaaa" }];
    expect(screenText()).toContain(none);
  });

  it("ignores the staged medium a door left for another folder", () => {
    held.pending = [{ ...pendingDecision(), mediaId: "bbbbbbbbbbbbbbbb" }];
    held.state = { resolveTarget: "Another.Folder", resolveMedium: "bbbbbbbbbbbbbbbb" };
    expect(screenText()).toContain(i18next.t("screens.resolution.gone"));
    expect(screenText().match(/Pluto/g)?.length ?? 0).toBeLessThan(3);
  });

  it("takes the door's medium for the folder the router names in its other normal form", () => {
    // The route's parameter and the store's target are the same name, composed differently.
    const decomposed = "Ame\u0301lie.FRENCH.DVDRip.XviD-TMDEV";
    held.param = decomposed;
    held.pending = [pendingDecision()];
    held.state = { resolveTarget: decomposed, resolveMedium: MEDIUM };
    expect(screenText()).not.toContain(none);
  });

  it("falls back on the folder's name where the decision names no staged medium", () => {
    held.pending = [{ ...pendingDecision(), folder: RELEASE, mediaId: null }];
    held.cards.stuck = [{ title: RELEASE, mediaId: MEDIUM }];
    expect(screenText()).not.toContain(none);
  });

  it("never lends the candidates of another folder's decision", () => {
    held.pending = [{ ...pendingDecision(), mediaId: "ffffffffffffffff" }];
    held.state = { resolveTarget: RELEASE, resolveMedium: MEDIUM };
    expect(screenText()).toContain(none);
  });
});

describe("« Réglées récemment »", () => {
  it("names each decision by its folder's name in the mono face, never by the path that holds it", () => {
    held.settled = [settledDecision("/Volumes/Staging/001-MOVIES/Pluto (2024)", "Pluto")];
    const markup = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(ResolutionScreen)));
    const settled = markup.split(i18next.t("screens.resolution.settledHeading"))[1];
    // The folder is drawn in `<code>`, as the validated drawing has it, and its text has no separator.
    const [, drawn] = /<code>([^<]*)<\/code>/.exec(settled) ?? [];
    expect(drawn).toBe("Pluto (2024)");
    expect(settled).not.toContain("/Volumes");
    expect(settled).not.toContain("001-MOVIES");
    expect(settled).not.toMatch(/<code>[^<]*\//);
  });

  it("leaves a folder the maquette already names by a bare name as it is", () => {
    held.settled = [settledDecision("The Bombing of Pan Am 103", "The Bombing of Pan Am S01E03")];
    const settled = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(ResolutionScreen))).split(
      i18next.t("screens.resolution.settledHeading"),
    )[1];
    expect(settled).toContain("<code>The Bombing of Pan Am 103</code>");
  });
});

// THE MATTER: « /resolution/Metropolis (1927) » said no medium was identified, no provider had a candidate, and
// offered to leave the folder as it is, on the screen that listed it « Réglée ».
describe("the screen of a folder already settled", () => {
  const FOLDER = "Metropolis (1927)";
  const metropolis = (extra: Record<string, unknown> = {}) => ({
    ...settledDecision(`/Volumes/Staging/001-MOVIES/${FOLDER}`, "Metropolis"),
    reason: "clean_match",
    choice: { title: "Metropolis", provider: "tmdb", id: 19, via: "auto_match", poster: null },
    ...extra,
  });
  const drawn = () => renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(ResolutionScreen)));

  it("says it is settled, by whom, and offers no act that no longer applies", () => {
    held.param = FOLDER;
    held.settled = [metropolis()];
    const markup = drawn();
    const text = screenText();
    expect(text).toContain(i18next.t("screens.resolution.settledHere"));
    expect(text).toContain(i18next.t("screens.resolution.via.auto_match"));
    expect(text).not.toContain(i18next.t("screens.resolution.via.pick"));
    expect(text).not.toContain(i18next.t("screens.resolution.noMediaIdentified"));
    expect(text).not.toContain(i18next.t("screens.resolution.noCandidates"));
    for (const act of ["data-leave", "data-not-media", "data-manual"]) expect(markup).not.toContain(act);
    // THE MEDIUM IT NAMED IS ONE TAP AWAY, by its identity.
    expect(markup).toMatch(/data-mediasheet="Metropolis"[^>]*data-provider="tmdb"[^>]*data-provider-id="19"/);
    // AND THE DECISION IS DRAWN ONCE.
    expect(markup.split(`<code>${FOLDER}</code>`).length - 1).toBe(2);
  });

  // THE ACTS OF AN ARBITRATION stood on screen for as long as the answer took, and for good where it was refused.
  it.each(["out", "refused"] as const)("claims nothing and offers no act while its decisions are unread (%s)", (state) => {
    held.param = FOLDER;
    held.read = state;
    const markup = drawn();
    const text = screenText();
    expect(text).not.toContain(i18next.t("screens.resolution.noMediaIdentified"));
    expect(text).not.toContain(i18next.t("screens.resolution.noCandidates"));
    for (const act of ["data-leave", "data-not-media", "data-manual"]) expect(markup).not.toContain(act);
    expect(text.includes(i18next.t("surfaces.reading"))).toBe(state === "out");
  });

  it("still takes up a folder left as it was", () => {
    held.param = FOLDER;
    held.settled = [metropolis({ state: "dismissed", choice: undefined, settledBy: "operator" })];
    expect(drawn()).toContain("data-manual");
    expect(screenText()).not.toContain(i18next.t("screens.resolution.settledHere"));
  });

  it("keeps the arbitration of a folder that waits again", () => {
    held.param = FOLDER;
    held.settled = [metropolis()];
    held.pending = [{ ...pendingDecision(), folder: FOLDER }];
    expect(drawn()).toContain("data-leave");
  });
});

describe("the screen of a folder nothing knows", () => {
  const drawn = () => renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(ResolutionScreen)));

  it("says it is not there, and offers no act on it", () => {
    held.param = "x";
    expect(screenText()).toContain(i18next.t("screens.resolution.gone"));
    for (const act of ["data-leave", "data-not-media", "data-manual"]) expect(drawn()).not.toContain(act);
    expect(screenText()).not.toContain(i18next.t("screens.resolution.noCandidates"));
  });

  it("announces no proposal above a folder that has none", () => {
    held.cards.stuck = [{ title: RELEASE, mediaId: MEDIUM }];
    expect(screenText()).toContain(i18next.t("screens.resolution.noCandidates"));
    expect(screenText()).not.toMatch(/Voici ce que/); // french-ok: the announcement that must be gone
    expect(screenText()).not.toContain(i18next.t("screens.resolution.gone"));
  });
});

describe("the name « Chercher manuellement » searches", () => {
  it.each([
    ["Pluto.FRENCH.DVDRip.XviD-TMDEV", "Pluto"],
    ["Backrooms.2026.MULTi.2160p.WEB-DL.H264-GRP", "Backrooms 2026"],
    // A title word that is also a tag stays: the name is cut at the first tag, not filtered of them.
    ["Web.2024.1080p", "Web 2024"],
    ["Web-Series.2020", "Web-Series 2020"],
    ["The.French.Dispatch.2021.1080p.WEB-DL", "The French Dispatch 2021"],
    ["French.Kiss.1995", "French Kiss 1995"],
    ["The.Avc.Show.2020.1080p", "The Avc Show 2020"],
    ["Avc", "Avc"],
    // Whatever follows the first tag goes, listed or not.
    ["Pluto.2020.1080p.BluRay.REMUX.AVC.DTS-HD.MA.5.1-GRP", "Pluto 2020"],
    ["Pluto.2020.AMZN.WEB-DL.DDP5.1.H.264-GRP", "Pluto 2020"],
    ["Pluto.2020.PROPER.iNTERNAL.1080p.HDTV.x264-GRP", "Pluto 2020"],
    ["Pluto.2020.UHD.BluRay.2160p.HDR.x265-GRP", "Pluto 2020"],
    // Brackets and a lone dash separate.
    ["Pluto - XviD-TMDEV", "Pluto"],
    ["Pluto (2024) [1080p] x264", "Pluto 2024"],
  ])("reads %s as %s", (folder, expected) => {
    expect(searchNameOf(folder)).toBe(expected);
  });
});

describe("« Chercher manuellement »", () => {
  it("searches the release's title alone, without its source, codec and group", () => {
    held.verbs.get("manual")?.(RELEASE);
    expect(held.added).toEqual([["Pluto", "identify"]]);
  });

  it("keeps the year a folder names, and cuts at the tags that follow it", () => {
    held.verbs.get("manual")?.("Backrooms.2026.MULTi.2160p.WEB-DL.H264-GRP");
    expect(held.added).toEqual([["Backrooms 2026", "identify"]]);
  });

  it("names the folder the search identifies, whatever opened the arbitration", () => {
    held.verbs.get("manual")?.(RELEASE);
    expect(held.state).toMatchObject({ resolveTarget: RELEASE });
  });

  it("never carries another folder's staged medium to the folder it names", () => {
    held.state = { resolveTarget: "Other.Folder", resolveMedium: "cccccccccccccccc" };
    held.verbs.get("manual")?.(RELEASE);
    expect(held.state.resolveTarget).toBe(RELEASE);
    expect(resolveMedium()).toBeUndefined();
  });

  // A RELOAD KEEPS THE ADDRESS ALONE, and the search's own address names no medium: the association was refused.
  it.each([null, "Other.Folder"])("carries what the screen's address names, the door being gone or another's (%s)", (door) => {
    vi.stubGlobal("location", { search: `?medium=${MEDIUM}&journey=t-9` });
    held.state = { resolveTarget: door, resolveMedium: door === null ? undefined : "cccccccccccccccc" };
    held.verbs.get("manual")?.(RELEASE);
    vi.unstubAllGlobals();
    expect(held.state).toMatchObject({ resolveTarget: RELEASE, resolveMedium: MEDIUM, resolveJourney: "t-9" });
  });

  it("keeps the staged medium its own door carried", () => {
    held.state = { resolveTarget: RELEASE, resolveMedium: MEDIUM };
    held.verbs.get("manual")?.(RELEASE);
    expect(resolveMedium()).toBe(MEDIUM);
  });
});

// « Corriger » OPENS THE SCREEN ON THE DECISION'S FOLDER, which the server serves as a path: the heading was the path,
// the search was pre-filled with it and found nothing, and the outcome repeated it.
describe("the screen « Corriger » opens on a staged film", () => {
  const PATH = "/Volumes/Staging/001-MOVIES/The Silent Quarry (2018)";
  const TITLE = "The Silent Quarry";

  beforeEach(() => {
    held.param = PATH;
    held.pending = [{ ...pendingDecision(), folder: PATH }];
    held.state = { resolveTarget: PATH, resolveMedium: undefined };
  });

  it("is headed by the title, and says the path nowhere", () => {
    const markup = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(ResolutionScreen)));
    expect(/<h2[^>]*><code>([^<]*)<\/code>/.exec(markup)?.[1]).toBe(TITLE);
    expect(markup).toContain(`aria-label="${TITLE}"`);
    expect(screenText()).not.toContain("/Volumes");
    expect(screenText()).not.toContain(i18next.t("screens.resolution.noCandidates"));
  });

  it("searches the title, for the folder it is about", () => {
    held.verbs.get("manual")?.(PATH);
    expect(held.added).toEqual([[TITLE, "identify"]]);
    expect(held.written.at(-1)).toMatchObject({ resolveTarget: PATH });
  });

  it.each(["identified", "continued", "refused"] as const)("says what it came to by the title (%s)", (outcome) => {
    sayResolved(outcome, PATH, "The Loud Quarry");
    expect(held.said).toHaveLength(1);
    expect(held.said[0]).toContain(TITLE);
    expect(held.said[0]).not.toContain("/");
  });

  it("says by the title that nothing waits on it", async () => {
    await held.verbs.get("leave")?.(PATH);
    expect(held.said.join(" ")).toContain(TITLE);
    expect(held.said.join(" ")).not.toContain("/");
  });

  it("leaves a title that holds a slash as it is", () => {
    held.param = "Night/Day";
    held.pending = [];
    expect(renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(ResolutionScreen)))).toContain("<code>Night/Day</code>");
  });
});

// A FILED SHOW WHOSE FOLDER BEARS A WRONG YEAR: « the providers returned no candidate » was said while they had the
// show, two years off, and while nobody had answered at all.
describe("the screen « Corriger » opens on a filed medium", () => {
  const FILED = "/disk/shows/City Hunter (1985)";
  const target = { folder: FILED };

  /**
   * The screen, drawn on what the identity read answered.
   *
   * @param said What it said beside the folder.
   * @returns Its text.
   */
  function drawnOn(said: { candidates: unknown[]; providersAnswered: boolean }): string {
    held.param = FILED;
    held.state = { resolveTarget: FILED, resolveCorrection: { folder: FILED, target } };
    const client = new QueryClient();
    client.setQueryData(identityQuery(target).queryKey, {
      kind: "show", title: "City Hunter", year: 1985, seen: "s",
      folders: [{ path: FILED, disk: "disk", files: [{ name: "tvshow.nfo", part: "sheet" }], standing: null }], ...said,
    } as never);
    return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(ResolutionScreen)))
      .replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'");
  }

  const noneThere = () => i18next.t("screens.resolution.correctNoCandidates");
  const unheard = () => i18next.t("screens.resolution.correctUnanswered");

  it("shows the year of each candidate, whichever the folder's is", () => {
    const text = drawnOn({ candidates: [{ ...candidate("Nicky Larson", 72877), year: 1987 }], providersAnswered: true });
    expect(text).toContain("Nicky Larson");
    expect(text).toContain("1987");
    expect(text).not.toContain(noneThere());
  });

  it("says that the providers have none only when they were heard", () => {
    expect(drawnOn({ candidates: [], providersAnswered: true })).toContain(noneThere());
    const silent = drawnOn({ candidates: [], providersAnswered: false });
    expect(silent).toContain(unheard());
    expect(silent).not.toContain(noneThere());
  });

  it("claims nothing of the providers where only a decision is read", () => {
    held.pending = [{ ...pendingDecision(), candidates: [] }];
    held.state = { resolveTarget: RELEASE, resolveMedium: MEDIUM };
    expect(screenText()).toContain(i18next.t("screens.resolution.noCandidates"));
    expect(i18next.t("screens.resolution.noCandidates")).not.toContain("fournisseurs");
  });
});

// The replay of 2026-12-29: reloaded, the correction of a medium no decision is recorded for said « Aucun média
// identifié », showed no file and offered « Ce n'est pas un média » over a film of the library.
describe("the correction screen opened by its address alone, on a library folder no decision names", () => {
  const LIBRARY = "/disk/films/The Quiet Harbour (2004)";
  const queryKey = identityQuery({ folder: LIBRARY }).queryKey;
  const identity = {
    kind: "movie", title: "The Quiet Harbour", year: 2004, seen: "state", candidates: [candidate("The Quiet Harbour", 7)],
    folders: [{ path: LIBRARY, disk: "disk", files: [{ name: "The Quiet Harbour.nfo", part: "sheet" }], standing: null }],
  };

  /**
   * Draws the screen as a reload leaves it: nothing kept, the folder's read answered or refused.
   *
   * @param outcome What the read came to.
   * @returns The markup.
   */
  function reloaded(outcome: { data: object } | { status: number; code: string }): string {
    held.param = LIBRARY;
    const client = new QueryClient({ defaultOptions: { queries: { retryOnMount: false } } });
    if ("data" in outcome) client.setQueryData(queryKey, outcome.data);
    else client.getQueryCache().build(client, { queryKey }).setState({ status: "error", error: { title: "", params: {}, ...outcome } as unknown as Error });
    return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(ResolutionScreen)));
  }

  it("opens on the same medium: its files, its candidates, a search by hand", () => {
    const html = reloaded({ data: identity });
    expect(html).toContain("The Quiet Harbour.nfo");
    expect(html).toContain('data-provider-id="7"');
    expect(html).toContain("data-manual");
    expect(html).not.toContain("data-not-media");
    expect(html).not.toContain("data-leave");
    expect(html).not.toContain(i18next.t("screens.resolution.noMediaIdentified"));
  });

  it("says that it could not be read, never that no medium is identified", () => {
    const html = reloaded({ status: 503, code: "library.disk_unreachable" });
    expect(html).toContain('data-part="surface-error"');
    expect(html).not.toContain(i18next.t("screens.resolution.noMediaIdentified"));
    expect(html).not.toContain("data-not-media");
  });

  it("keeps its own ways out for a path that is no library folder", () => {
    const html = reloaded({ status: 422, code: "request.invalid" });
    expect(html).toContain("data-leave");
    expect(html).not.toContain('data-part="surface-error"');
  });
});
