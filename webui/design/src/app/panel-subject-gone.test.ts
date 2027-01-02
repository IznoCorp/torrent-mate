// An open panel whose subject left never keeps the state its subject had.
//
// WHAT MAKES THIS NON-VACUOUS. The REAL host and the REAL journey's producer over a cache whose queue loses the card,
// as it does once Plex holds the medium: the panel stood for ever on « vérification Plex en cours », though the journey
// it had just read again answered « vérifié » (preprod, 2026-12-31). // french-ok: the operator's screen
import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../i18n";
import { currentQueueQuery, currentStagingQuery, installQueueActions } from "../lib/queue";

const state = vi.hoisted((): Record<string, unknown> => ({ panelOpen: false, scen: "loaded" }));
const server = vi.hoisted(() => ({ rungs: [] as unknown[], status: 200, asked: [] as string[] }));
vi.mock("../lib/store-access", () => ({
  useUiState: () => ({}), useStoreContent: () => 0,
  store: { read: () => ({ state }), write: () => undefined, touch: () => undefined },
}));
vi.mock("./artwork-arrival", () => ({ installArtworkArrival: () => undefined }));
vi.mock("./layers", () => ({ registerLayer: () => undefined, unwindLayer: () => undefined, closeLayers: () => undefined }));
vi.mock("./page-switch", () => ({ walk: { driven: false } }));
vi.mock("react-dom", () => ({ flushSync: (write: () => void) => write() }));
vi.mock("../lib/query-client", async (importOriginal) => {
  const real = await importOriginal<typeof import("../lib/query-client")>();
  return {
    ...real,
    isRequestFailure: (failure: unknown) => (failure as { status?: number } | null)?.status !== undefined,
    read: async (path: string) => {
      server.asked.push(path);
      if (path.includes("/auth/me")) return { id: "a", forbiddenWrites: [], role: { kind: "admin", rights: [] } };
      if (path.includes("/acquisition/journeys/")) {
        if (server.status !== 200) throw { status: server.status };
        return server.rungs;
      }
      return path.includes("decisions") ? { pending: [], settled: [] } : {};
    },
  };
});
vi.stubGlobal("window", { location: { pathname: "/acquisition", search: "" }, history: { state: null } });
vi.stubGlobal("document", { activeElement: null, querySelectorAll: () => [] });

const doors = await import("../lib/shell-doors");
doors.fillBridgeDoor({ pushLayer: () => undefined } as never);
const { installPanelHost } = await import("./panel-host");
const { DECISIONS_QUERY } = await import("../features/acquisition/decision-queries");
const { registerProducer } = await import("../ui/panel/contract");
await import("../features/acquisition/panel-journey");

const RUNGS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];
const ladder = (last: string) => RUNGS.map((rung) => ({ rung, at: null, state: rung === "verified" ? last : "done" }));
const CARD = {
  title: "Kestrel", kind: "movie", ids: { tmdb: 7 }, acquisitionId: "41", journeyId: "j41", release: "Kestrel.2026-GRP",
  ladder: ladder("waiting"),
};
const queue = (cards: unknown[]) => ({ takeable: [], blocked: [], inFlight: [], arrivals: cards, outages: [], stuck: [] });
const said: string[] = [];
let client: QueryClient;

/** Lets what was asked land. */
async function settle(): Promise<void> {
  for (let turn = 0; turn < 10; turn += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

/** Everything the open panel says. */
const words = () => JSON.stringify(state.panelDescriptor);

/** The panel's line of the last rung, the check in Plex. */
function lastRung(): { c: string; pip: string } {
  const { blocs } = state.panelDescriptor as { blocs: ({ type: string; lignes?: { c: string; pip: string }[] } | null)[] };
  return blocs.find((block) => block?.type === "faits")!.lignes!.at(-1)!;
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  said.length = 0;
  Object.assign(state, { panelOpen: false, panelDescriptor: null });
  Object.assign(server, { rungs: ladder("waiting"), status: 200 });
  client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(currentQueueQuery().queryKey, queue([CARD]) as never);
  client.setQueryData(currentStagingQuery().queryKey, { stuck: [], moving: [], settled: [] } as never);
  client.setQueryData(DECISIONS_QUERY.queryKey, { pending: [], settled: [] } as never);
  installQueueActions(client);
  doors.fillToastDoor({ show: ({ message }: { message: string }) => void said.push(message), hide: () => undefined, read: () => ({ shown: false }) } as never);
  installPanelHost({ read: () => ({ state }), write: (moved: Record<string, unknown>) => void Object.assign(state, moved), store: { subscribe: () => undefined } } as never, client);
});

describe("a journey whose card leaves under its open panel", () => {
  /** Opens the journey, then the queue is read again without its card. */
  async function ends(rungs: unknown[], status = 200): Promise<void> {
    void doors.panel.produce("ladder", "41");
    await settle();
    expect(lastRung().pip).not.toBe("success");
    Object.assign(server, { rungs, status });
    client.setQueryData(currentQueueQuery().queryKey, queue([]) as never);
    await client.invalidateQueries({ queryKey: ["/api/v1/acquisition/journeys"] });
    await settle();
  }

  it("goes on to its last step, under the names its card had", async () => {
    await ends(ladder("done"));
    expect(state.panelOpen).toBe(true);
    expect(lastRung()).toMatchObject({ c: i18next.t("surfaces.ladder.rungs.verified"), pip: "success" });
    expect(words()).toContain("Kestrel.2026-GRP");
    expect(said).toEqual([]);
  });

  it("closes and says so once the journey is kept no more", async () => {
    await ends([], 404);
    expect(state.panelOpen).toBe(false);
    expect(said).toEqual([i18next.t("navigation.panelSubjectGone")]);
  });
});

describe("any other panel whose subject leaves", () => {
  const LIST = ["/list"];
  const key = { queryKey: LIST, queryFn: async () => { if (server.status !== 200) throw { status: server.status }; return []; } };
  registerProducer("thing", {
    followsEvents: true, needs: [key],
    produce: (subject, cache) => (cache.held<string[]>(LIST)?.includes(subject) ? { address: `thing:${subject}`, title: subject, blocs: [] } as never : null),
  });

  it.each([
    { read: "answers without it", status: 200, open: false },
    { read: "fails", status: 500, open: true },
  ])("its read $read", async ({ status, open }) => {
    client.setQueryData(LIST, ["a"]);
    void doors.panel.produce("thing", "a");
    server.status = status;
    if (status !== 200) client.setQueryData(LIST, []);
    await client.invalidateQueries({ queryKey: LIST });
    doors.panel.redraw();
    await settle();
    expect(state.panelOpen).toBe(open);
    expect(said).toHaveLength(open ? 0 : 1);
  });
});
