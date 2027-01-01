// The arbitration's exits answer the staged medium of the card it was opened from (row 106): a tap on a
// card's « Résoudre » carries its `mediaId`, the screen opener keeps it beside the target, and the
// pick, the « Laisser tel quel » and the add screen's identification each hand it to the queue's acts.
//
// WHAT MAKES THIS NON-VACUOUS. The chain is run whole, with its real links: the registered
// `resolution` verb, the real screen opener of `app/history-bridge.ts` (only its navigation is
// stubbed), the registered `resolve`, `leave` and `add` verbs. The id differs from the title, so a
// link that drops the medium (and would leave the queue to fall back on the title) is seen: what the
// queue's act receives is asserted, never what a helper returns.
import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// THE TAP, AS `lib/verbs` HANDS IT: the verb's value and the element it was read on.
const verbs = vi.hoisted(() => new Map<string, (value: string, element?: HTMLElement) => void>());
// What the queue's acts received: the act, the folder, the choice, the medium.
const received = vi.hoisted(() => [] as unknown[][]);
// The UI state the store holds.
const state = vi.hoisted(() => ({ current: {} as Record<string, unknown> }));
// The stuck cards the queue's cache holds.
const stuckCards = vi.hoisted(() => [] as { title: string; mediaId: string | null }[]);

vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element?: HTMLElement) => void) => void verbs.set(name, act),
}));
vi.mock("../../lib/navigate", () => ({ go: () => undefined, currentPathname: () => "/add" }));
vi.mock("../../app/layers", () => ({ announceEntries: () => undefined }));
vi.mock("@tanstack/react-router", () => ({ createBrowserHistory: () => ({}) }));
vi.mock("../../lib/store-access", () => ({
  store: {
    read: () => ({ state: state.current }),
    write: (patch: Record<string, unknown>) => void Object.assign(state.current, patch),
    touch: () => undefined,
  },
}));
vi.mock("../../lib/queue", async (original) => {
  const real = await original<typeof import("../../lib/queue")>();
  return {
    stagedMediumOf: real.stagedMediumOf,
    firstStuckFolder: () => "Severance",
    queueNow: () => ({ takeable: [], blocked: [], stuck: stuckCards }),
    queueActions: {
      // The identity and what the send came to are `identify-resolves-decision.test.ts`'s.
      pick: (...args: unknown[]) => void received.push(["pick", ...args.slice(0, 3)]),
      leave: (...args: unknown[]) => (received.push(["leave", ...args]), Promise.resolve("left")),
      resolve: (...args: unknown[]) => void received.push(["resolve", ...args]),
    },
  };
});
vi.mock("./plex-verbs", () => ({ heldMatch: () => null, answerMatch: async () => undefined }));
vi.mock("./add-visit", () => ({ identifying: () => true, markAdded: () => undefined, forgetAdded: () => undefined }));
vi.mock("./search-queries", () => ({
  searchResults: () => ({ results: [{ title: "Severance (2022)", kind: "show", ids: { tvdb: 371980 } }] }),
}));
vi.mock("../../lib/navigation-entry", async (original) => ({
  ...(await original<typeof import("../../lib/navigation-entry")>()),
  entriesAbovePage: () => 0,
}));

const doors = await import("../../lib/shell-doors");
doors.fillToastDoor({ show: () => undefined } as unknown as Parameters<typeof doors.fillToastDoor>[0]);
doors.fillPanelDoor({ close: () => undefined } as unknown as Parameters<typeof doors.fillPanelDoor>[0]);
doors.fillBridgeDoor({ back: () => undefined, rewind: () => undefined } as unknown as Parameters<typeof doors.fillBridgeDoor>[0]);
const { installScreenBridge } = await import("../../app/history-bridge");
installScreenBridge();
await import("./resolution-verbs");
await import("./add-verbs");
const { installDecisionLookup } = await import("./decision-queries");

const TITLE = "Severance";
const MEDIUM = "bbbbbbbbbbbbbbbb";
// THE IDENTITY THE ADD SCREEN HANDS THE QUEUE beside the title (row 573): the result's TVDB id, reached by a search.
const IDENTITY = { provider: "tvdb", providerId: 371980, via: "search_override", title: "Severance (2022)", kind: "show" };

/**
 * Taps a card's « Résoudre », as its foot or its panel draws it.
 *
 * @param carried The card's staged medium as the act carries it (`data-staged-medium`).
 */
function openFromCard(carried: string): void {
  verbs.get("resolution")?.(TITLE, { dataset: { stagedMedium: carried } } as unknown as HTMLElement);
}

beforeEach(() => {
  received.length = 0;
  state.current = {};
  stuckCards.length = 0;
});

describe("the arbitration opened from a card", () => {
  it("keeps the card's staged medium beside its target", () => {
    openFromCard(MEDIUM);
    expect(state.current).toMatchObject({ resolveTarget: TITLE, resolveMedium: MEDIUM });
  });

  it("picks a candidate on the card's own staged medium", () => {
    openFromCard(MEDIUM);
    verbs.get("resolve")?.("Severance (2022)");
    expect(received).toEqual([["pick", TITLE, "Severance (2022)", MEDIUM]]);
  });

  it("leaves the automatic result on the card's own staged medium", () => {
    openFromCard(MEDIUM);
    verbs.get("leave")?.("");
    expect(received).toEqual([["leave", TITLE, MEDIUM]]);
  });

  it("identifies the folder from the add screen on the card's own staged medium", () => {
    openFromCard(MEDIUM);
    verbs.get("add")?.("0");
    expect(received).toEqual([["resolve", TITLE, "Severance (2022)", MEDIUM, IDENTITY]]);
  });

  it("carries null where the card named no staged medium, never a guess", () => {
    openFromCard("");
    verbs.get("leave")?.("");
    expect(received).toEqual([["leave", TITLE, null]]);
  });
});

describe("the arbitration opened from a decision, no card (« Corriger »)", () => {
  // The lookup is the module's: emptied, so no case after these reads a decision they posed.
  afterEach(() => installDecisionLookup(new QueryClient()));

  /** Opens the screen as « Corriger » does, over one waiting decision of the folder. */
  function openFromDecision(mediaId: string | null): void {
    const client = new QueryClient();
    client.setQueryData(["/api/v1/decisions/"], { pending: [{ id: "7", folder: TITLE, mediaId, journeyId: "journey-7" }], settled: [] });
    installDecisionLookup(client);
    doors.screens?.resolution(TITLE);
  }

  const exits: [string, string, unknown[]][] = [
    ["a pick", "resolve", ["pick", TITLE, "Severance (2022)", MEDIUM]],
    ["« Laisser tel quel »", "leave", ["leave", TITLE, MEDIUM]],
    ["an identification from the add screen", "add", ["resolve", TITLE, "Severance (2022)", MEDIUM, IDENTITY]],
  ];

  it.each(exits)("answers %s on the decision's staged medium", (_exit, verb, expected) => {
    openFromDecision(MEDIUM);
    verbs.get(verb)?.({ add: "0", leave: TITLE }[verb] ?? "Severance (2022)");
    expect(received).toEqual([expected]);
  });

  it("answers on the medium the door carried when the decision's folder is the staging path (v1)", () => {
    stuckCards.push({ title: TITLE, mediaId: MEDIUM });
    const client = new QueryClient();
    client.setQueryData(["/api/v1/decisions/"], {
      pending: [{ folder: "/Volumes/Staging/001-SHOWS/Severance.S01", mediaId: MEDIUM }],
      settled: [],
    });
    installDecisionLookup(client);
    doors.screens?.resolution(TITLE, false, MEDIUM);
    verbs.get("leave")?.("");
    expect(received).toEqual([["leave", TITLE, MEDIUM]]);
  });

  it("takes no staged medium from a card that merely bears the title", () => {
    stuckCards.push({ title: TITLE, mediaId: MEDIUM });
    installDecisionLookup(new QueryClient());
    doors.screens?.resolution(TITLE);
    verbs.get("leave")?.("");
    expect(received).toEqual([["leave", TITLE, undefined]]);
  });

  it("answers a filed medium's decision by its own id, never by its folder", () => {
    openFromDecision(null);
    verbs.get("leave")?.("");
    expect(received).toEqual([["leave", TITLE, { decisionId: "7", journeyId: "journey-7" }]]);
  });

  it("opens the card of a filed medium in correction on the library folder its decision names", () => {
    const client = new QueryClient();
    const library = "/disk/shows/Severance (2022)";
    client.setQueryData(["/api/v1/decisions/"], {
      pending: [
        { id: "6", folder: "/disk/shows/Severance", mediaId: null, journeyId: "journey-6" },
        { id: "7", folder: library, mediaId: null, journeyId: "journey-7" },
      ],
      settled: [],
    });
    installDecisionLookup(client);

    verbs.get("resolution")?.(TITLE, { dataset: { stagedMedium: "", journeyId: "journey-7" } } as unknown as HTMLElement);
    verbs.get("leave")?.("");

    expect(received).toEqual([["leave", library, { decisionId: "7", journeyId: "journey-7" }]]);
  });
});

describe("the arbitration opened by its address", () => {
  it("leaves the folder its screen names, on the medium the act carries", () => {
    // No door was crossed: the store names no folder, and the act was looked up as « null ».
    verbs.get("leave")?.(TITLE, { dataset: { stagedMedium: MEDIUM } } as unknown as HTMLElement);
    expect(received).toEqual([["leave", TITLE, MEDIUM]]);
  });

  it("picks for the folder its screen names, never the last one a door named", () => {
    state.current = { resolveTarget: "Another folder", resolveMedium: "aaaaaaaaaaaaaaaa" };
    stuckCards.push({ title: TITLE, mediaId: MEDIUM });
    const screen = { dataset: { key: `resolution:${TITLE}` } };
    verbs.get("resolve")?.("Severance (2022)", { dataset: {}, closest: () => screen } as unknown as HTMLElement);
    expect(received).toEqual([["pick", TITLE, "Severance (2022)", undefined]]);
  });
});

describe("the arbitration opened from no card", () => {
  it("leaves the medium unsaid, for the subject's own cards to answer", () => {
    verbs.get("resolution")?.(TITLE, { dataset: {} } as unknown as HTMLElement);
    verbs.get("leave")?.("");
    expect(received).toEqual([["leave", TITLE, undefined]]);
  });
});
