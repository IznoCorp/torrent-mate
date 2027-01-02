// A follow's panel says each fact once: what its last search met, when the next one runs, and who follows it.
//
// The dev replay of 2027-01-02 read a refused film's panel: « 6 trouvées, aucune en français » twice, the next search
// twice, the follower three times, and « hors profil » beside « aucune en français ». // french-ok: the screen quoted
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";
import type { PanelCache } from "../../ui/panel/contract";
import type { QueueCard } from "../../lib/engine-queue";
import type { Follow } from "./types";

const held = vi.hoisted(() => ({ queue: {} as Record<string, unknown[]>, rights: undefined as unknown }));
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
vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  queueNow: () => ({ takeable: [], blocked: [], stuck: [], moving: [], settled: [], inFlight: [], ...held.queue }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => held.rights,
}));

const { rightsOf } = await import("../../lib/rights");
const { producerFor } = await import("../../ui/panel/contract");
const { mediumCardMarkup } = await import("./card-markup");
await import("./panel-follow");

const NOON = new Date(2026, 7, 10, 12, 0);
const NEXT = new Date(2026, 7, 10, 15, 40);
const LEA = { id: "lea", name: "Léa", via: "follow" }; // french-ok: a name
const searchRefusals = { rawCount: 6, causes: [{ cause: "language", count: 6 }], acceptedAudio: ["VF"] };

const film = (more: Record<string, unknown> = {}): Follow => ({
  title: "Kyma", kind: "movie", year: 2026, ids: { tmdb: 1 }, poster: null, status: "pending", key: "tmdb:1",
  addedAt: new Date(2026, 7, 1).getTime() / 1000, searches: 2, requesters: [LEA], requester: LEA, allFiltered: true, searchRefusals,
  askCounts: { foundNothing: 0, allFiltered: 1, inconclusive: 0, notSearched: 0 }, nextSearchAt: NEXT.getTime() / 1000, ...more,
} as unknown as Follow);

const card = (more: Record<string, unknown> = {}): QueueCard => ({
  title: "Kyma", kind: "movie", ids: { tmdb: 1 }, season: null, episode: null, poster: null, journeyId: null, mediaId: null,
  acquisitionId: "wanted-1", requester: LEA, requesters: [LEA], foundNothing: true, allFiltered: true, searchRefusals,
  nextSearchAt: NEXT.getTime() / 1000, ladder: [{ rung: "requested", state: "done" }, { rung: "searched", state: "now" }], ...more,
} as unknown as QueueCard);

/** The notes of the follow's panel, in order. */
function notes(follow: Follow, one: QueueCard, nextSearch: string | null = NEXT.toISOString()): string[] {
  held.queue = { blocked: [one] };
  const [, kind, subject] = /data-panel="([^":]+):([^"]+)"/.exec(mediumCardMarkup(one as never, { list: "stopped" })) ?? [];
  const cache: PanelCache = {
    held: <Result>(key: readonly unknown[]) => {
      const address = String(key[0]);
      if (address === "/api/v1/acquisition/to-handle") return { arrivals: [], inFlight: [], takeable: [], ...held.queue } as Result;
      if (address === "/api/v1/acquisition/followed") return (key[2] === "completeness" ? undefined : [follow]) as Result;
      if (address === "/api/v1/acquisition/status") return { cadence: "", nextSearch, runState: null } as Result;
      if (address === "/api/v1/decisions/") return { pending: [], settled: [] } as Result;
      if (address.includes("incomplete")) return [] as Result;
      if (address.includes("membership")) return { inLibrary: false, kind: "movie" } as Result;
      return undefined;
    },
  };
  return (producerFor(kind)!(subject, cache)?.blocs ?? [])
    .flatMap((block) => (block?.type === "note" && typeof block.text === "string" ? [block.text] : []));
}

const counted = (said: string[], words: RegExp) => said.join("\n").match(new RegExp(words, "gi"))?.length ?? 0;

describe("the panel of a follow whose search was refused", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOON);
    held.rights = rightsOf({
      id: "me", name: "Me", email: "me@example.invalid", avatar: "", signInKind: "plex", language: "fr", forbiddenWrites: [],
      role: { id: "r", name: "r", kind: "admin", rights: [], bypassesRights: true } as unknown as Schemas["Role"],
    } as never);
  });
  afterEach(() => vi.useRealTimers());

  it("says the count, the next search and the follower once each", () => {
    const said = notes(film(), card());

    expect(counted(said, /6.trouvées/)).toBe(1); // french-ok: the rendered words
    expect(counted(said, /prochaine recherche/)).toBe(1); // french-ok: the rendered words
    expect(counted(said, /Léa/)).toBe(1); // french-ok: a name
    expect(said.at(-2)).toMatch(/^suivi depuis le 1er août · 2 recherches$/); // french-ok: the rendered line
  });

  it("says who shares it once when the reader follows it too", () => {
    const both = [{ id: "me", name: "Me", via: "follow" }, LEA];
    expect(counted(notes(film({ requesters: both }), card({ requesters: both })), /Léa/)).toBe(1); // french-ok: a name
  });

  it("keeps what several asks say apart, without the hour its card said", () => {
    const said = notes(film({ askCounts: { foundNothing: 3, allFiltered: 1, inconclusive: 0, notSearched: 0 } }), card());

    expect(counted(said, /4.en attente/)).toBe(1); // french-ok: the rendered words
    expect(counted(said, /prochaine recherche/)).toBe(1); // french-ok: the rendered words
  });

  it("still says that no search is scheduled, which its card does not", () => {
    const said = notes(film(), card(), null);

    expect(counted(said, /6.trouvées/)).toBe(1); // french-ok: the rendered words
    expect(said).toContain("Aucune recherche automatique programmée."); // french-ok: the rendered words
  });

  it("names on the card's chip the cause its sentence names", () => {
    const text = mediumCardMarkup(card() as never, { list: "stopped" }).replace(/<[^>]+>/g, "\n");

    expect(counted([text], /aucune en français/)).toBe(2); // french-ok: the rendered words
    expect(text).not.toContain("hors profil");
  });
});
