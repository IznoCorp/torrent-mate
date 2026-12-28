// The journey sheet of a card whose follow was removed: no act that needs that follow, and the one that ends its request.
//
// WHAT MAKES THIS NON-VACUOUS. « Réaffecter… » and « Ne plus attendre cet épisode » address the follow by its key: the
// server finds no standing follow there and can only refuse. The same card under a standing follow offers both.
import { describe, expect, it, vi } from "vitest";
import "../../i18n";
import type { PanelCache } from "../../ui/panel/contract";

const ME = "me";

vi.mock("../../lib/account", async (original) => ({
  ...(await original<typeof import("../../lib/account")>()),
  heldRights: () => ({ known: true, id: ME, forbidden: [], holds: () => true, holdsAny: () => true }),
}));
vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined,
  screens: undefined,
  toast: { show: () => undefined },
  redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }), touch: () => undefined },
}));

const { producerFor } = await import("../../ui/panel/contract");
await import("./panel-journey");

/**
 * The acts of an episode's journey sheet, its complete download kept for seeding only.
 *
 * @param via Where its asker asked.
 * @returns The acts' attributes, by name.
 */
function actsOf(via: string): string[] {
  const ladder = [
    { rung: "grabbed", state: "done", at: null },
    { rung: "downloading", state: "done", at: null },
    { rung: "arrived", state: "waiting", at: null, reason: "kept_for_seeding", resumes: "hand" },
  ];
  const card = {
    title: "Glass Harbour", journeyId: null, acquisitionId: "7", ids: { tvdb: 900001 }, kind: "show", season: 1, episode: 2,
    requester: { name: "alex", via }, requesters: [{ id: ME, name: "alex", via }], ladder,
  };
  const cache: PanelCache = {
    held: <Result>(key: readonly unknown[]) => {
      if (key[0] === "/api/v1/acquisition/journeys") return ladder as Result;
      return key[0] === "/api/v1/acquisition/to-handle"
        ? { arrivals: [], inFlight: [], blocked: [card], takeable: [] } as Result
        : undefined;
    },
  };
  const descriptor = producerFor("ladder")!("7", cache);
  if (descriptor === null) throw new Error("the journey sheet did not open");
  const text = JSON.stringify(descriptor);
  return ["request-drop", "episode-set-aside", "reassign"].filter((name) => text.includes(`"${name}`));
}

describe("the journey sheet's acts on a download never filed", () => {
  it("offers the acts of a standing follow", () => {
    expect(actsOf("follow")).toEqual(["episode-set-aside", "reassign"]);
  });

  it.each(["followRemoved", "requestRemoved"])("offers the end of the request alone once it is gone (%s)", (via) => {
    expect(actsOf(via)).toEqual(["request-drop"]);
  });
});
