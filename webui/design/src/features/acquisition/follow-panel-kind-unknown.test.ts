// A release whose kind nothing says is not drawn « Film » on its panel (row 529, D7).
//
// WHAT MAKES THIS NON-VACUOUS. The panel's line under the title said « Film » for the season pack
// `Env100.Proof.S04…` the server served with `kind: null`, because the facts fall back to `movie` to draw no
// season block for it (row 147). The fall-back stays for what the panel does not claim; what it SAYS is now
// read from `kindKnown`: the same card with `kind: "show"` says « Série », and one with `kind: null` says neither.
// The producer is driven over the facts of each, so a sheet that still reads `isFilm` alone fails the first.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import { producerFor, type PanelCache } from "../../ui/panel/contract";
import { followFacts } from "./follow-facts";
import "./panel-follow";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }) },
}));
vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  queueKey: (scenario: string) => ["queue", scenario],
  heldCardWhere: (held: PanelCache["held"], which: (one: QueueCard) => boolean) =>
    held<{ blocked: QueueCard[] }>(["queue", ""])?.blocked.find(which),
  queueNow: () => ({ takeable: [], blocked: [], stuck: [], moving: [], settled: [], inFlight: [] }),
}));
vi.mock("../../lib/held-identity", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/held-identity")>()),
  heldIdentity: () => undefined,
}));

const RELEASE = "Env100.Proof.S04.MULTi.VFF.1080p.WEB.x264-FW";

/** The card the server serves for a release dropped by hand: its kind as given. */
function arrival(kind: QueueCard["kind"]): QueueCard {
  return {
    title: RELEASE, kind, ids: null, poster: null, season: null, episode: null, journeyId: "j-1",
    acquisitionId: null, mediaId: null,
    ladder: [{ rung: "arrived", state: "done", reason: null, at: 1 }, { rung: "identified", state: "blocked",
      reason: "step_error", at: null }],
  } as unknown as QueueCard;
}

/** What the panel reads: the queue holding this card in « À traiter », and a library that does not know it. */
function cacheOf(card: QueueCard, membershipKind: "movie" | "show" | null = null): PanelCache {
  const queue = { takeable: [], inFlight: [], blocked: [card], arrivals: [] };
  return {
    held: <Result,>(key: readonly unknown[]) => (key[0] === "queue" ? queue
      : JSON.stringify(key).includes("membership") ? { inLibrary: false, kind: membershipKind }
      : /status|season/i.test(JSON.stringify(key)) ? undefined : []) as Result,
  } as PanelCache;
}

/** The line under the panel's title, as the producer composes it. */
function metaOf(card: QueueCard, membershipKind: "movie" | "show" | null = null): string {
  const cache = cacheOf(card, membershipKind);
  const descriptor = producerFor("media")?.(RELEASE, cache);
  return String(descriptor?.meta ?? "");
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("the kind a panel says of a release", () => {
  it("knows nothing of a card whose kind nothing says, and still draws no seasons for it", () => {
    const facts = followFacts(RELEASE, cacheOf(arrival(null)));
    expect(facts?.kindKnown).toBe(false);
    expect(facts?.isFilm).toBe(true);
    expect(facts?.fraction).toBeNull();
  });

  it("says neither « Film » nor « Série » for it", () => {
    const meta = metaOf(arrival(null));
    expect(meta).not.toContain(i18next.t("panels.follow.film"));
    expect(meta).not.toContain(i18next.t("panels.follow.series"));
  });

  it("says « Série » for a card the server says is a show", () => {
    expect(followFacts(RELEASE, cacheOf(arrival("show")))?.kindKnown).toBe(true);
    expect(metaOf(arrival("show"))).toContain(i18next.t("panels.follow.series"));
  });

  it("says « Film » for a card the server says is a movie", () => {
    expect(metaOf(arrival("movie"))).toContain(i18next.t("panels.follow.film"));
  });

  it("knows the kind the library holds when its card says nothing", () => {
    expect(followFacts(RELEASE, cacheOf(arrival(null), "show"))?.kindKnown).toBe(true);
    expect(metaOf(arrival(null), "show")).toContain(i18next.t("panels.follow.series"));
  });
});
