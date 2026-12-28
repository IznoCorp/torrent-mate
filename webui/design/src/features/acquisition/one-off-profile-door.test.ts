// A season asked once stands behind no follow: its card opens no profile page, which could only say « Média non suivi ».
//
// WHAT MAKES THIS NON-VACUOUS. `/acquisition/followed` lists the standing follows alone, and the card, its panel and the
// releases screen all offered « Ouvrir le profil » on a request made once from a sheet.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { QueueCard } from "../../lib/engine-queue";
import type { FollowFacts } from "./follow-facts";

const held = vi.hoisted(() => ({ blocked: [] as unknown[] }));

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
  useUiState: () => ({ phase: "ready", scen: "" }),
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
  todoFilterInForce: () => "all", todoSortInForce: () => "urgency",
}));

/** A season every release of which the profile refused, asked by the account through *via*. */
function refused(via: string): QueueCard {
  return {
    title: "Severance", kind: "show", ids: { tvdb: 371980 }, poster: null, season: 2, episode: null, journeyId: null,
    mediaId: null, acquisitionId: "a-1", allFiltered: true, requesters: [{ id: "a", name: "A", via }],
    ladder: [{ rung: "searched", state: "blocked", reason: "no_conform_release", at: null }],
  } as unknown as QueueCard;
}

describe("the profile's door on what no follow holds", () => {
  it("stands on a followed show's card and not on a season asked once, which offers its own way out", async () => {
    const { TodoTab } = await import("./todo-tab");
    held.blocked = [refused("follow")];
    expect(renderToStaticMarkup(createElement(TodoTab))).toContain("data-profile=");

    held.blocked = [refused("request")];
    const once = renderToStaticMarkup(createElement(TodoTab));
    expect(once).not.toContain("data-profile=");
    expect(once).not.toContain("data-resolution=");
    expect(once).toContain("data-request-drop=");
  });

  it("leads the panel of a follow alone", async () => {
    const { primaryAction } = await import("./follow-actions");
    const facts = (isFollowed: boolean) => ({
      follow: { title: "Severance", kind: "show", status: "pending", ids: { tvdb: 371980 } },
      isFollowed, toProfile: true, toResolve: true, costDoor: null, followKey: "tvdb:371980", closure: null,
      hasSheet: true, sheetTarget: {}, journey: null, incomplete: false,
    }) as unknown as FollowFacts;

    expect(primaryAction(facts(true))?.target).toEqual({ profile: "Severance", "follow-key": "tvdb:371980" });
    expect(primaryAction(facts(false))?.target).toEqual({ mediasheet: "Severance" });
  });
});
