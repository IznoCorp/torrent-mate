// A show's journeys, one a season: each card opens its own, and the show's panel leads to every one of them.
//
// WHAT MAKES THIS NON-VACUOUS. A show of five seasons downloading: its panel said « Voir le parcours » and opened the
// first season's whichever was tapped, and nothing anywhere showed the four others (operator, on the preprod,
// 2026-12-30). One of the five is stopped here, and it is not the first.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Action, PanelCache } from "../../ui/panel/contract";
import type { AcquisitionQueue } from "../../lib/queue";
import type { MediumCard } from "./card-markup";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: { show: () => undefined }, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }), touch: () => undefined },
}));
const held = vi.hoisted(() => ({ queue: {} as Record<string, unknown[]> }));
vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  queueNow: () => ({ takeable: [], blocked: [], stuck: [], moving: [], settled: [], inFlight: [], ...held.queue }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

const { producerFor } = await import("../../ui/panel/contract");
const { mediumCardMarkup } = await import("./card-markup");
await import("./panel-journey");
await import("./panel-journeys");
await import("./panel-follow");

const TITLE = "The Invented Kitchen";
const IDS = { tvdb: 9001 };
const RUNGS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];

type Card = Record<string, unknown> & { season: number; episode: number | null };

/** The ladder of a journey standing on one rung, in one state. */
const standingOn = (rung: string, more: Record<string, unknown> = { state: "now" }) => {
  const at = RUNGS.indexOf(rung);
  return RUNGS.map((name, index) => ({ rung: name, state: index < at ? "done" : "pending", ...(index === at ? more : {}) }));
};

/** The card of one season, or of one episode asked alone. */
const card = (season: number, episode: number | null = null, more: Record<string, unknown> = {}): Card => ({
  title: TITLE, kind: "show", ids: IDS, season, episode, mediaId: null,
  journeyId: `tunnel-${season}-${episode ?? "all"}`, acquisitionId: `wanted-${season}-${episode ?? "all"}`,
  requester: { name: "camille", via: "request" }, ladder: standingOn("downloading"), ...more,
});

const STOPPED = card(3, null, {
  mediaId: "folder-3", failedStep: "scrape", failedReason: null,
  ladder: standingOn("identified", { state: "blocked", reason: "step_error", resumes: "hand" }),
});

/** Five seasons downloading, served out of order, the third one stopped. */
const FOUR = [card(2), card(5), card(1), card(4)];

/** What the panels read: a queue, the show's follow, nothing in the library. */
function cacheOf(queue: Partial<Record<keyof AcquisitionQueue, unknown[]>>, more: Record<string, unknown> = {},
  ladder: unknown = standingOn("downloading")): PanelCache {
  held.queue = { arrivals: [], inFlight: [], blocked: [], takeable: [], ...queue } as Record<string, unknown[]>;
  const follow = { title: TITLE, kind: "show", status: "acquiring", ids: IDS, year: 2022, poster: null,
    requesters: [{ id: "a", name: "camille" }], ...more };
  return {
    held: <Result>(key: readonly unknown[]) => {
      if (key[0] === "/api/v1/acquisition/to-handle") return held.queue as Result;
      if (key[0] === "/api/v1/acquisition/followed") return (key[2] === "completeness" ? undefined : [follow]) as Result;
      if (key[0] === "/api/v1/decisions/") return { pending: [], settled: [] } as Result;
      if (key[0] === "/api/v1/acquisition/journeys") return ladder as Result;
      if (String(key[0]).includes("incomplete")) return [] as Result;
      if (String(key[0]).includes("membership")) return { inLibrary: false, kind: "show" } as Result;
      if (String(key[0]).startsWith("/api/v1/media")) return { title: TITLE, ids: IDS, kind: "show" } as Result;
      return undefined;
    },
  };
}

/** A panel's acts, in the order it offers them. */
const actsOf = (kind: string, subject: string, cache: PanelCache): Action[] =>
  (producerFor(kind)!(subject, cache)?.blocs ?? []).flatMap((block) =>
    block?.type === "actions" ? (block as { actions: (Action | null)[] }).actions.filter((act) => act !== null) : []);

/** A panel's notes. */
const notesOf = (kind: string, subject: string, cache: PanelCache): string[] =>
  (producerFor(kind)!(subject, cache)?.blocs ?? []).flatMap((block) =>
    block?.type === "note" ? [(block as { text: string }).text] : []);

const LIST = "show:tvdb:9001";
const FOLLOW = "tvdb:9001";

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("a card's strip", () => {
  it("opens the journey of its own season, by finger, keyboard and screen reader", () => {
    for (const one of [...FOUR, STOPPED]) {
      const markup = mediumCardMarkup(one as unknown as MediumCard);
      const own = `data-journey="wanted-${one.season}-all"`;
      const button = /<button(?:(?!<button)[^])*?data-part="card\/strip-row"[^>]*>/.exec(markup)?.[0] ?? "";
      expect(button).toContain(own);
      expect(button).toMatch(new RegExp(`aria-label="[^"]*S0${one.season}[^"]*étape \\d sur 8"`));
      expect(/<span(?:(?!<span)[^])*?data-part="chip"[^>]*>/.exec(markup)?.[0]).toContain(own);
      // The rest of the card opens what it opened.
      expect(/<button(?:(?!<button)[^])*?data-part="card\/body"[^>]*>/.exec(markup)?.[0])
        .toContain(`data-panel="journey:tunnel-${one.season}-all"`);
    }
  });

  it("offers nothing on a card no journey is served for", () => {
    const markup = mediumCardMarkup(card(1, null, { journeyId: null, acquisitionId: null }) as unknown as MediumCard);
    expect(markup).toContain('<div class="striprow');
    expect(markup).not.toContain("data-journey");
  });
});

describe("the panel a season's card opens", () => {
  it.each([1, 2, 3, 4, 5])("leads to its own journey (season %i)", (season) => {
    const cache = cacheOf({ inFlight: FOUR, arrivals: [STOPPED] });
    const journeys = actsOf("journey", `tunnel-${season}-all`, cache).filter((act) => act.target?.journey !== undefined);
    expect(journeys.map((act) => act.target?.journey)).toEqual([`wanted-${season}-all`]);
  });
});

describe("the show's panel", () => {
  it("counts the journeys under way and leads to their list, never to the first alone", () => {
    const acts = actsOf("follow", FOLLOW, cacheOf({ inFlight: FOUR, arrivals: [STOPPED] }));
    const ways = acts.filter((act) => act.target?.journey !== undefined || String(act.target?.panel).startsWith("journeys:"));
    expect(ways.map((act) => [act.text, act.target])).toEqual([["Voir les parcours (5)", { panel: `journeys:${LIST}` }]]);
  });

  it("keeps « Voir le parcours » where one is under way", () => {
    const acts = actsOf("follow", FOLLOW, cacheOf({ inFlight: [card(2)] }));
    expect(acts.find((act) => act.target?.journey !== undefined)).toMatchObject(
      { text: "Voir le parcours", ton: "primary", target: { journey: "wanted-2-all" } });
  });

  it("names the season an act of « À traiter » is of, and the season that failed", () => {
    const cache = cacheOf({ inFlight: FOUR, arrivals: [STOPPED] });
    const requeue = (acts: Action[]) => acts.find((act) => act.target?.["journey-requeue"] !== undefined);
    expect(requeue(actsOf("follow", FOLLOW, cache)))
      .toMatchObject({ mention: "Saison 3", target: { "journey-id": "tunnel-3-all" } });
    expect(notesOf("follow", FOLLOW, cache).filter((note) => note.startsWith("Saison 3"))).toHaveLength(1);
    // ALONE, THE PANEL IS ITS CARD'S: nothing to tell apart.
    const alone = requeue(actsOf("follow", FOLLOW, cacheOf({ arrivals: [STOPPED] })));
    expect([alone !== undefined, alone?.mention]).toEqual([true, undefined]);
  });

  it("opens the journey of the season that asks for a choice, not the first season's", () => {
    const asks = card(4, null, { failedStep: "scrape", mediaId: "folder-4", failedReason: { code: "step.verify.video_broken", params: {} },
      ladder: STOPPED.ladder });
    const lead = actsOf("follow", FOLLOW, cacheOf({ inFlight: [card(1), card(2)], arrivals: [asks] }))[0];
    expect(lead).toMatchObject({ mention: "Saison 4", target: { journey: "wanted-4-all" } });
  });

  it("does not say of the show what one season alone says", () => {
    const waits = card(1, null, { ladder: standingOn("arrived", { state: "waiting", reason: "medium_held" }) });
    const cache = cacheOf({ inFlight: [waits, card(2)] });
    expect(producerFor("follow")!(FOLLOW, cache)?.puce?.[1]).not.toBe(i18next.t("surfaces.ladder.causeShort.medium_held"));
    const notes = notesOf("follow", FOLLOW, cache);
    expect(notes).not.toContain(i18next.t("surfaces.ladder.reasons.medium_held"));
    expect(notes.filter((note) => note.startsWith("demandé par"))).toEqual(["demandé par camille"]);
  });
});

describe("the list of a show's journeys", () => {
  const linesOf = (queue: Parameters<typeof cacheOf>[0]) => actsOf("journeys", LIST, cacheOf(queue));

  it("holds one line a season, in order, each with its own state and its own journey", () => {
    const lines = linesOf({ inFlight: [card(6, 2), ...FOUR], arrivals: [STOPPED] });
    expect(lines.map((line) => line.text)).toEqual(["Saison 1", "Saison 2", "Saison 3", "Saison 4", "Saison 5", "S06E02"]);
    expect(lines.map((line) => line.target?.journey)).toEqual(
      ["wanted-1-all", "wanted-2-all", "wanted-3-all", "wanted-4-all", "wanted-5-all", "wanted-6-2"]);
    expect(lines[0]).toMatchObject({ detail: "téléchargement", mention: "étape 4 sur 8" });
  });

  it("says a stopped one is, and why, in its card's own words", () => {
    const line = linesOf({ inFlight: FOUR, arrivals: [STOPPED] })[2];
    expect(line.detail).toMatch(/^À traiter\u00a0: identification — /);
    const why = (line.detail ?? "").split(" — ")[1];
    expect(why.length).toBeGreaterThan(5);
    expect(mediumCardMarkup(STOPPED as unknown as MediumCard).replaceAll("&#39;", "'")).toContain(why);
  });

  it("says the Plex check of a season filed", () => {
    const filed = card(1, null, { ladder: standingOn("verified"), plexCheck: { since: 1_798_000_000 } });
    expect(linesOf({ arrivals: [filed], inFlight: [card(2)] })[0].detail).toMatch(/^vérification dans Plex — /);
  });

  it("leaves an episode its season covers to that season", () => {
    const covered = card(1, 3, { absorbedBy: "wanted-1-all" });
    const stoppedCovered = card(1, 4, { absorbedBy: "wanted-1-all", mediaId: "folder-14", ladder: STOPPED.ladder });
    expect(linesOf({ inFlight: [card(1), card(2), covered], arrivals: [stoppedCovered] }).map((line) => line.text))
      .toEqual(["Saison 1", "Saison 2"]);
  });

  it("lets a season that is done go, and says so when none is left", () => {
    const done = card(1, null, { ladder: RUNGS.map((rung) => ({ rung, state: "done" })) });
    expect(linesOf({ arrivals: [done], inFlight: [card(2)] }).map((line) => line.text)).toEqual(["Saison 2"]);
    expect(notesOf("journeys", LIST, cacheOf({ arrivals: [done] }))).toEqual(["Plus aucun parcours en cours."]);
  });

  it("lists the live tunnel of a season, not the closed one that shares its request", () => {
    const closed = card(1, null, { journeyId: "tunnel-old", closure: { reason: "torrent_deleted", at: 1, winner: null } });
    const lines = linesOf({ arrivals: [closed, card(1)], inFlight: [card(2)] });
    expect(lines.map((line) => [line.text, line.detail])).toEqual([["Saison 1", "téléchargement"], ["Saison 2", "téléchargement"]]);
  });
});

describe("a season's own journey", () => {
  it("names the season in its head", () => {
    const cache = cacheOf({ inFlight: FOUR });
    expect([1, 2].map((season) => producerFor("ladder")!(`wanted-${season}-all`, cache)?.title))
      .toEqual([`${TITLE} · S01`, `${TITLE} · S02`]);
  });

  it("says all is well while Plex is asked, since when and until when, and only then", () => {
    const checked = (more: Record<string, unknown> = {}) => card(5, null, {
      ladder: standingOn("verified"), plexCheck: { since: 1_798_000_000, until: 1_798_001_800 }, ...more });
    const fine = (queue: Parameters<typeof cacheOf>[0]) =>
      notesOf("ladder", "wanted-5-all", cacheOf(queue)).filter((note) => note.startsWith("Tout va bien"));
    const [said] = fine({ arrivals: [checked()] });
    expect(said.match(/\d+\sh\s\d+/g)).toHaveLength(2);
    expect(fine({ inFlight: [card(5)] })).toEqual([]);
    expect(fine({ arrivals: [checked({ plexMatch: { title: "Another", found: true },
      ladder: standingOn("verified", { state: "waiting", reason: "plex_match", resumes: "hand" }) })] })).toEqual([]);
  });
});

// SETTLED FOR EVERYBODY, AND STILL READ (operator, 2026-12-30): a closed journey somebody marked seen left every list.
describe("a closed journey marked seen", () => {
  const settled = card(2, null, { closure: { reason: "superseded", winner: "Show.S02.1080p", at: 1, seenAt: 1767128340,
    seenBy: { id: "b", name: "Léa" } } });
  const cache = () => cacheOf({ inFlight: [card(1)], closed: [settled] });

  it("is read from its show, after those under way", () => {
    expect(actsOf("journeys", LIST, cache()).map((act) => act.target?.journey)).toEqual(["wanted-1-all", "wanted-2-all"]);
    expect(actsOf("follow", FOLLOW, cache()).find((act) => act.target?.panel !== undefined)?.text).toBe("Voir les parcours (2)");
    expect(actsOf("follow", FOLLOW, cacheOf({ closed: [settled] })).some((act) => act.target?.journey === "wanted-2-all")).toBe(true);
  });

  it("says who settled it, and runs nothing again", () => {
    expect(notesOf("ladder", "wanted-2-all", cache())).toContainEqual(expect.stringMatching(/^Vu par Léa, le /));
    const verbs = actsOf("ladder", "wanted-2-all", cache()).flatMap((act) => Object.keys(act.target ?? {}));
    expect(verbs).not.toContain("journey-requeue");
    expect(verbs).not.toContain("journey-rescrape");
  });

  it("gives its place to the live one of the same acquisition", () => {
    const live = card(2);
    expect(actsOf("journeys", LIST, cacheOf({ inFlight: [live], closed: [settled] }))).toHaveLength(1);
  });
});

describe("the panel of a show others follow", () => {
  const LEA = { id: "b", name: "Léa" };

  it("offers to follow it too, and nothing to leave", () => {
    const cache = cacheOf({ inFlight: FOUR }, { requesters: [LEA], keptGoingBy: [LEA] });
    const acts = actsOf("follow", FOLLOW, cache);
    expect(acts.filter((act) => act.target?.follow !== undefined).map((act) => act.text)).toEqual(["Suivre aussi"]);
    expect(notesOf("follow", FOLLOW, cache)).toContainEqual(expect.stringMatching(/^Suivi par Léa\. /));
    expect(acts.some((act) => act.target?.remove !== undefined || act.target?.["pause-own"] !== undefined)).toBe(false);
  });

  it("offers one's own pause before everybody's, and leaving for oneself, once followed together", () => {
    const acts = actsOf("follow", FOLLOW, cacheOf({ inFlight: FOUR },
      { requesters: [LEA, { id: "a", name: "camille" }], keptGoingBy: [LEA], ownPaused: false, paused: false }));
    const pauses = acts.filter((act) => act.target?.pause !== undefined || act.target?.["pause-own"] !== undefined);
    expect(pauses.map((act) => [act.text, act.detail])).toEqual([
      ["Mettre en pause pour moi", "Léa la suit encore\u00a0: les recherches continuent."], ["Mettre en pause pour tous", undefined]]);
    expect(acts.find((act) => act.target?.remove !== undefined)).toMatchObject({ text: "Ne plus suivre", detail: "Léa la suit encore." });
  });
});

// OFFERED WHILE PLEX WAS WAITED FOR, and refused by the server every time: the medium was filed (2027-01-01).
describe("« Refaire l'identification » on a journey's sheet", () => { // french-ok: the act's own name
  it.each([["identified", true], ["shelved", true], ["verified", false]])(
    "standing on %s, offered: %s", (rung, offered) => {
      const one = card(1, null, { ladder: standingOn(rung) });
      const acts = actsOf("ladder", "wanted-1-all", cacheOf({ inFlight: [one] }, {}, standingOn(rung)));
      expect(acts.some((act) => "journey-rescrape" in (act.target ?? {}))).toBe(offered);
    });
});
