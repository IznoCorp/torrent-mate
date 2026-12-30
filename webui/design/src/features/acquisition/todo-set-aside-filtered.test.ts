// « Mis de côté », folded under « À traiter », holds what the filter and the search keep, and its figure counts that.
//
// WHAT MAKES THIS NON-VACUOUS. Its figure was of every folder set aside: « Mis de côté 2 » stood under a search that
// one of them answers, and under a cause none of them has.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";

const held = vi.hoisted(() => ({ blocked: [] as unknown[], filter: "all", search: "" }));

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/engine-drawing", () => ({
  useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }),
  posterArtwork: () => ({ source: undefined, icon: "", label: "?" }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "", todoSearch: held.search }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }) },
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
  heldRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));
vi.mock("../../lib/queue", async (original) => {
  const real = await original<typeof import("../../lib/queue")>();
  return {
    STAGED_MEDIUM: real.STAGED_MEDIUM,
    carriedMedium: real.carriedMedium,
    queueKey: (scenario: string) => ["queue", scenario],
    queueNow: () => ({ takeable: [], blocked: [], stuck: [] }),
    useStaging: () => ({ data: { stuck: [], moving: [], settled: [] } }),
    useAcquisitionQueue: () => ({
      data: { takeable: [], inFlight: [], blocked: held.blocked, arrivals: [] }, isError: false,
    }),
  };
});
vi.mock("./resumed", () => ({ useResumedMessage: () => undefined }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useTriggerOff: () => null,
  useGrabNextSearch: () => ({ data: undefined }),
}));
vi.mock("./todo-pills", () => ({
  TODO_SEARCH_KEY: "todoSearch", TodoPills: () => null,
  todoFilterInForce: () => held.filter, todoSortInForce: () => "urgency",
}));

/** A folder a person left aside. */
function leftAside(title: string): QueueCard {
  return {
    title, kind: "movie", ids: null, poster: null, season: null, episode: null, journeyId: null,
    acquisitionId: `a-${title}`, mediaId: `m-${title}`,
    ladder: [{ rung: "identified", state: "aside" }],
  } as unknown as QueueCard;
}

/** What the fold's section says, or null when it is not drawn. */
async function fold(): Promise<string | null> {
  const { TodoTab } = await import("./todo-tab");
  const drawn = renderToStaticMarkup(createElement(TodoTab));
  const at = drawn.indexOf('data-part="section/set-aside"');
  return at < 0 ? null : drawn.slice(at).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  Object.assign(held, { blocked: [leftAside("Winter Harbour"), leftAside("Autumn Quarry")], filter: "all", search: "" });
});

describe("the fold « Mis de côté »", () => {
  it("counts every folder set aside when nothing narrows the list", async () => {
    expect(await fold()).toContain(`${i18next.t("screens.acquisition.todoSetAside")} 2`);
  });

  it("counts and holds what the search keeps", async () => {
    held.search = "harbour";
    const said = await fold();
    expect(said).toContain(`${i18next.t("screens.acquisition.todoSetAside")} 1`);
    expect(said).not.toContain("Autumn Quarry");
  });

  it("is not drawn under a cause none of its folders has", async () => {
    held.filter = "disks";
    expect(await fold()).toBeNull();
  });
});
