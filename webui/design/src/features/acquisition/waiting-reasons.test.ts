// A request that waits says why wherever it is opened, and offers no act that cannot help it.
//
// WHAT MAKES THIS NON-VACUOUS. On the built application, a film nobody shared read « sans conclusion » and no more, its
// journey sheet said « cherché » and nothing of what the search met, and a film refused for adult content or a release
// already tried led with the quality profile, which lifts neither. The sentences are written out, never read back from
// fr.json. // french-ok: the words on screen, quoted
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";
import type { Action, PanelCache } from "../../ui/panel/contract";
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
const { askSentence } = await import("./follow-vocabulary");
const { grabFailedSentence } = await import("../../lib/follow-outcome");
await import("./panel-follow");
await import("./panel-journey");

const ME = { id: "me", name: "Me", via: "follow" };
const TITLE = "The Invented Lighthouse";

const card = (more: Record<string, unknown>): QueueCard => ({
  title: TITLE, kind: "movie", ids: { tmdb: 1 }, season: null, episode: null, poster: null, journeyId: null, mediaId: null,
  acquisitionId: "wanted-1", requester: ME, requesters: [ME],
  ladder: [{ rung: "requested", state: "done" }, { rung: "searched", state: "done" }, { rung: "grabbed", state: "pending" }],
  ...more,
} as unknown as QueueCard);

const refused = (causes: Record<string, number>): QueueCard => card({
  foundNothing: true, allFiltered: true,
  searchRefusals: {
    rawCount: Object.values(causes).reduce((sum, count) => sum + count, 0),
    causes: Object.entries(causes).map(([cause, count]) => ({ cause, count })), acceptedAudio: ["VF"],
  },
});

function cacheOf(queue: Record<string, QueueCard[]>, follows: Follow[] = []): PanelCache {
  held.queue = queue;
  return {
    held: <Result>(key: readonly unknown[]) => {
      const address = String(key[0]);
      if (address === "/api/v1/acquisition/to-handle") return { arrivals: [], inFlight: [], takeable: [], ...held.queue } as Result;
      if (address === "/api/v1/acquisition/followed") return (key[2] === "completeness" ? undefined : follows) as Result;
      if (address === "/api/v1/acquisition/status") return { cadence: "", nextSearch: null, runState: null } as Result;
      if (address === "/api/v1/decisions/") return { pending: [], settled: [] } as Result;
      if (address === "/api/v1/acquisition/queued-acts") return { acts: [] } as Result;
      if (address.includes("journeys")) return queue.blocked?.[0]?.ladder as Result;
      if (address.includes("incomplete")) return [] as Result;
      if (address.includes("membership")) return { inLibrary: false, kind: "movie" } as Result;
      return undefined;
    },
  };
}

const { rowReasons } = await import("./follow-caption");
const plain = (text: string) => text.replace(/\u00a0/g, " ");

/** What the journey sheet of a card says in its notes. */
function sheetNotes(one: QueueCard): string {
  const drawn = producerFor("ladder")!("wanted-1", cacheOf({ blocked: [one] }))?.blocs ?? [];
  return plain(drawn.flatMap((block) => (block?.type === "note" ? [String(block.text)] : [])).join("\n"));
}

/** The attributes of the act the follow panel of a stopped card leads with. */
function doors(one: QueueCard): string[] {
  const follow = {
    title: TITLE, kind: "movie", year: 2026, ids: { tmdb: 1 }, poster: null, status: "pending", key: "tmdb:1",
    addedAt: 1_700_000_000, searches: 1, requesters: [ME], requester: ME, allFiltered: true, searchRefusals: one.searchRefusals,
  } as unknown as Follow;
  const drawn = producerFor("follow")!("tmdb:1", cacheOf({ blocked: [one] }, [follow]))?.blocs ?? [];
  return drawn.flatMap((block) => (block?.type === "actions" ? (block.actions as Action[]) : []))
    .slice(0, 1).flatMap((action) => Object.keys(action.target ?? {}));
}

beforeAll(async () => {
  await i18next.changeLanguage("fr");
});

beforeEach(() => {
  held.rights = rightsOf({
    id: "me", name: "Me", email: "me@example.invalid", avatar: "", signInKind: "plex", language: "fr", forbiddenWrites: [],
    role: { id: "r", name: "r", kind: "admin", rights: [], bypassesRights: true } as unknown as Schemas["Role"],
  } as never);
});

describe("a search that concluded nothing says why", () => {
  const counts = { foundNothing: 0, allFiltered: 0, inconclusive: 1, notSearched: 0 };
  const said = (more: Record<string, unknown>) =>
    plain(askSentence({ status: "unverified", askCounts: counts, searchInconclusive: true, ...more } as never, null) ?? "");

  it("says that nobody shares what was found", () => {
    const refusals = { rawCount: 3, causes: [{ cause: "seeders", count: 3 }], acceptedAudio: ["VF"] };
    expect(said({ searchRefusals: refusals })).toContain("3 trouvées, aucune avec assez de sources"); // french-ok: rendered copy asserted
  });

  it.each([
    ["silent", "La dernière recherche n'a eu de réponse d'aucun tracker."], // french-ok: rendered copy asserted
    ["partly", "Une partie des trackers n'a pas répondu à la dernière recherche, et les autres n'avaient rien."], // french-ok: rendered copy asserted
    ["not_asked", "La dernière recherche n'a interrogé aucun tracker : ils sont mis de côté après des échecs."], // french-ok: rendered copy asserted
    ["failed", "La dernière recherche s'est arrêtée sur une erreur."], // french-ok: rendered copy asserted
  ])("says what stopped it: %s", (unread, words) => {
    expect(said({ searchUnread: unread })).toContain(words);
  });
});

describe("the journey sheet of a request that waits says why", () => {
  it("says what its search refused", () => {
    expect(sheetNotes(refused({ language: 3 }))).toContain("3 trouvées, aucune en français"); // french-ok: rendered copy asserted
  });

  it("says why a grab took nothing", () => {
    expect(sheetNotes(card({ grabFailed: "fetch_failed" }))).toContain("son fichier torrent n'a pas pu être téléchargé"); // french-ok: rendered copy asserted
  });

  it("says why the release a person picked was not taken", () => {
    expect(sheetNotes(card({ pickHeld: "gone" }))).toContain("n'est plus proposée par les trackers"); // french-ok: rendered copy asserted
  });

  it("says the trackers refuse the identifier", () => {
    expect(sheetNotes(card({ trackerKeyRefused: true }))).toContain("Les trackers refusent l'identifiant"); // french-ok: rendered copy asserted
  });
});

describe("a request whose tracker went silent after a search that kept releases", () => {
  it("says the outage once", () => {
    const ladder = [
      { rung: "requested", state: "done", reached: true },
      { rung: "searched", state: "waiting", reached: false, reason: "tracker_unreachable", resumes: "auto", tracker: "c411" },
    ];
    const notes = sheetNotes(card({ ladder, searchRefusals: refused({ year: 2 }).searchRefusals, allFiltered: false })).split("\n");
    expect(notes.filter((note) => note.includes("ne répond pas"))).toHaveLength(1); // french-ok: rendered copy asserted
  });
});

describe("the quality profile leads only where it can help", () => {
  it.each(["title", "not_video", "disc", "extras", "recorded", "too_small", "adult", "identity", "tried", "removed"])(
    "not for a search refused for %s alone", (cause) => {
      expect(doors(refused({ [cause]: 2 }))).not.toContain("profile");
    });

  it.each(["language", "resolution", "stereo_3d", "not_better"])("for one refused for %s", (cause) => {
    expect(doors(refused({ [cause]: 2 }))).toContain("profile");
  });

  it("and for one a demand of it shares with another cause", () => {
    expect(doors(refused({ title: 3, language: 2 }))).toContain("profile");
  });
});

describe("a tracker that refused the identifier at the grab", () => {
  it("is corrected where the search's own sentence says, in Trackers", () => {
    expect(grabFailedSentence("key_refused", i18next.t)).toContain("dans Trackers"); // french-ok: rendered copy asserted
  });
});

describe("a request whose identifier every tracker refused", () => {
  it("leads to Trackers, where it is corrected, never to an identity to pick over no folder", () => {
    const led = doors(card({ trackerKeyRefused: true, allFiltered: false }));
    expect(led).toContain("go");
    expect(led).not.toContain("resolution");
  });
});

describe("the Follows row of a request whose identifier every tracker refused", () => {
  const refused = { title: "An Invented Film", status: "pending", searchKeyRefused: true, searchInconclusive: true,
    askCounts: { foundNothing: 0, allFiltered: 0, inconclusive: 1, notSearched: 0 } };

  it("says why before it counts", () => {
    expect(plain(rowReasons(refused as never, null)[0] ?? "")).toContain("Les trackers refusent l'identifiant"); // french-ok: rendered copy asserted
  });

  it("does not say it twice where the failed grab already did", () => {
    const said = plain(rowReasons({ ...refused, grabFailed: "key_refused" } as never, null).join(" "));
    expect(said).not.toContain("Les trackers refusent l'identifiant"); // french-ok: rendered copy asserted
  });
});
