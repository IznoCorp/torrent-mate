// An id address that leads to nothing is SAID on the screen (served-state P2, the auditor's fourteenth ruling).
//
// WHAT MAKES THIS NON-VACUOUS. Nothing of the panel's own path is stubbed: the REAL panel host is installed over
// a COLD query cache, so `panel.holds` answers « held » while its reads are out, exactly as on a cold load, and the
// boot's own door `reopenAddressedPanel` opens through it. The layer is a fetch that answers the served shapes
// with no follow, no card and no decision of the ids asked. Without the saying in `producePanel`, the answer lands
// without the subject and ends on the console alone — what these tests catch. The same holds for a TAP whose id is
// gone, and a read that FAILED is said in the layer's outage words, never « ouvrez-le depuis sa carte ».
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { QueryClient } from "@tanstack/react-query";
import i18next from "../lib/unit-words";

const client = vi.hoisted(() => ({ value: undefined as unknown }));
const shown = vi.hoisted(() => ({ messages: [] as string[] }));
const answers = vi.hoisted(() => ({ failing: null as null | { status: number; body: unknown }, follows: [] as unknown[], network: false,
  membership: [] as unknown, cards: [] as unknown[] }));

vi.stubGlobal("location", { pathname: "/acquisition", search: "" });
vi.stubGlobal("window", {
  location: { pathname: "/acquisition", search: "" },
  history: { state: null, length: 1, pushState: () => undefined, replaceState: () => undefined },
});
vi.mock("../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/query-client")>()),
  get sharedQueryClient() {
    return client.value;
  },
}));
vi.mock("../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "", page: "acquisition" } }), write: () => undefined },
}));
vi.mock("../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/account")>()),
  heldRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));
// WHAT THE HOST INSTALLS BESIDE ITS VERBS, and none of it is the path under test: a DOM observer, the Back ladder.
vi.mock("./artwork-arrival", () => ({ installArtworkArrival: () => undefined }));
vi.mock("./layers", () => ({ registerLayer: () => undefined, unwindLayer: () => undefined }));
vi.mock("./page-switch", () => ({ walk: { driven: false } }));

/** The served answers: the shapes the contract carries, holding no follow, no card and no decision. */
function served(path: string): unknown {
  if (path.includes("/auth/me")) return { id: "a", forbiddenWrites: [], role: { kind: "admin", rights: [] } };
  if (path.includes("/acquisition/to-handle")) return { takeable: [], inFlight: answers.cards, blocked: [], arrivals: [], outages: [] };
  if (path.includes("/staging/media")) return { stuck: [], moving: [], settled: [] };
  if (path.includes("/decisions")) return { pending: [], settled: [] };
  if (path.includes("/acquisition/followed")) return answers.follows;
  if (path.includes("/library/membership")) return answers.membership;
  return [];
}

vi.stubGlobal("fetch", async (address: string) => {
  if (answers.network && address.includes("/acquisition/followed")) throw new TypeError("Failed to fetch");
  const failing = answers.failing;
  if (failing !== null && address.includes("/acquisition/followed"))
    return { ok: false, status: failing.status, json: async () => failing.body, clone: () => ({ json: async () => failing.body }) };
  return { ok: true, status: 200, json: async () => served(address) };
});

const { createQueryClient } = await import("../lib/query-client");
// THE NAMESPACE, never a destructured copy: the host fills the panel door after this import.
const doors = await import("../lib/shell-doors");
const { installPanelHost } = await import("./panel-host");
await import("../features/acquisition/panel-follow");
const { followsQuery } = await import("../features/acquisition/queries");
const { currentQueueQuery } = await import("../lib/queue");
await import("../features/acquisition/panel-journey");
const { reopenAddressedPanel } = await import("./addressed-panels");

/** What the host wrote of the panel: whether one is open. */
const state: Record<string, unknown> = { scen: "", page: "acquisition", panelOpen: false };

/** A store the host writes the open panel to: it answers what was written, and is subscribed to. */
const store = {
  read: () => ({ state }),
  write: (written: Record<string, unknown>) => void Object.assign(state, written),
  store: { subscribe: () => () => undefined },
};

/** Lets every read the host asked for answer, and the open that waited on them run. */
async function settle(): Promise<void> {
  for (let turn = 0; turn < 20; turn += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  const cold = createQueryClient();
  client.value = cold;
  installPanelHost(store as never, cold as QueryClient);
  doors.fillToastDoor({ show: (said: { message: string }) => void shown.messages.push(said.message) } as never);
  shown.messages = [];
  answers.failing = null;
  answers.follows = [];
  answers.network = false;
  answers.membership = [];
  answers.cards = [];
  state.panelOpen = false;
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
});

describe("an id address typed or reloaded cold", () => {
  for (const address of ["follow:tvdb:999999", "journey:tunnel-gone", "acquisition:wanted-gone", "dossier:gone", "ladder:wanted-gone"]) {
    it(`says that ${address.split(":")[0]}: of an id nobody serves opens nothing`, async () => {
      expect(doors.panel?.holds(address.split(":")[0], address.slice(address.indexOf(":") + 1))).toBe(true);
      expect(reopenAddressedPanel("?panel=" + address, false)).toBe(true);
      await settle();
      // A FOLLOW'S ADDRESS OF AN ID NOBODY FOLLOWS ANY MORE says the follow was removed.
      const over = address.startsWith("journey:") || address.startsWith("acquisition:");
      const said = address.startsWith("follow:") ? "navigation.followRemoved" : over ? "navigation.journeyOver" : "navigation.panelNotReopened";
      expect(shown.messages).toEqual([i18next.t(said)]);
      expect(shown.messages[0]).not.toBe(said);
    });
  }

  // A FILM THAT ARRIVED ENDS ITS OWN FOLLOW: its address advised adding again a film the library holds.
  it.each([
    ["the library holds it", { inLibrary: true, rows: 1, incomplete: false, ids: { tmdb: 27205 }, kind: "movie" }, [], "navigation.followEndedHeld"],
    ["the library holds a part of it", { inLibrary: true, rows: 1, incomplete: true, ids: { tvdb: 27205 }, kind: "show" }, [],
      "navigation.followEndedIncomplete", "tvdb"],
    ["its request still stands", { inLibrary: false, rows: 0, incomplete: false, ids: null, kind: null },
      [{ title: "Inception", kind: "movie", ids: { tmdb: 27205 }, ladder: [] }], "navigation.followEndedAsked"],
    ["the library holds a series of the same number", { inLibrary: true, rows: 1, incomplete: false, ids: { tmdb: 27205 }, kind: "show" }, [], "navigation.followEnded"],
  ])("says a follow that ended for what stands of its medium: %s", async (_case, membership, cards, said, provider = "tmdb") => {
    answers.membership = membership;
    answers.cards = cards;
    reopenAddressedPanel(`?panel=follow:${provider}:27205`, false);
    await settle();
    expect(shown.messages).toEqual([i18next.t(said)]);
    expect(shown.messages[0]).not.toBe(said);
  });

  it("says a read that failed in the layer's outage words, never « open it from its card »", async () => {
    answers.failing = { status: 503, body: { status: 503, title: "Service Unavailable", detail: "down" } };
    reopenAddressedPanel("?panel=follow:tvdb:999999", false);
    await settle();
    expect(shown.messages).toHaveLength(1);
    expect(shown.messages[0]).not.toBe(i18next.t("navigation.panelNotReopened"));
    expect(shown.messages[0]).toBe(i18next.t("refusals.internal"));
  });

  it("says a read no server answered in the surfaces' outage words", async () => {
    answers.failing = { status: 0, body: undefined };
    answers.network = true;
    reopenAddressedPanel("?panel=follow:tvdb:999999", false);
    await settle();
    expect(shown.messages).toEqual([i18next.t("surfaces.error.body").replace(/\s+/g, " ").trim()]);
  });
});

// THE AUDITOR'S ROUND 2, answer b: an id the served answers did not carry at a first open opens once its card is
// served — the unresolved answer is not kept for the session.
describe("an id served after a first open that found nothing", () => {
  it("opens its panel once its card is served", async () => {
    doors.panel?.produce("acquisition", "wanted-late");
    await settle();
    expect(shown.messages).toEqual([i18next.t("navigation.journeyOver")]);
    const late = { title: "Late", kind: "movie", ids: { tmdb: 4 }, poster: null, season: null, episode: null,
      journeyId: null, acquisitionId: "wanted-late", mediaId: null, ladder: [{ rung: "wanted", state: "current", reason: null, at: 1 }] };
    (client.value as QueryClient).setQueryData(currentQueueQuery().queryKey,
      { takeable: [late], inFlight: [], blocked: [], arrivals: [], outages: [] });
    doors.panel?.produce("acquisition", "wanted-late");
    await settle();
    expect(state.panelOpen).toBe(true);
  });
});

describe("a tap whose id is gone", () => {
  it("says it, the panel's reads answered without its subject", async () => {
    doors.panel?.produce("journey", "tunnel-gone");
    await settle();
    expect(shown.messages).toEqual([i18next.t("navigation.journeyOver")]);
  });

  it("closes an open panel whose subject left, and says it once, no act having said its own", async () => {
    answers.follows = [{ title: "Gone Show", kind: "show", status: "pending", year: 2020, ids: { tvdb: 7 }, poster: null }];
    doors.panel?.produce("follow", "tvdb:7");
    await settle();
    expect(state.panelOpen).toBe(true);
    (client.value as QueryClient).setQueryData(followsQuery().queryKey, []);
    doors.panel?.redraw();
    await settle();
    expect(state.panelOpen).toBe(false);
    expect(shown.messages).toHaveLength(1);
  });
});
