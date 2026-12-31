// The staging verbs are addressed by the staged medium the card serves, never by its title (row 106).
//
// WHAT MAKES THIS NON-VACUOUS. On real data a card's `mediaId` is the folder's own opaque id and its
// title names nothing the server knows: a verb that addressed the title answered 404 on every card.
// The cards here carry a `mediaId` that differs from their title, and the address sent is read.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";

const sent: { method: string; address: string }[] = [];

// THE RUNNER'S OWN PROCESS, typed by what is used of it: the app's types carry no Node.
const runner = (globalThis as unknown as {
  process: { on: (event: string, listener: (reason: unknown) => void) => void; off: (event: string, listener: (reason: unknown) => void) => void };
}).process;

vi.mock("./query-client", () => ({
  HELD: Symbol.for("test-held"),
  isRequestFailure: () => false,
  send: async (method: string, address: string) => {
    sent.push({ method, address });
    return { ok: true };
  },
  keepWrite: async (method: string, address: string) => ({
    send: async () => void sent.push({ method, address }), drop: async () => undefined,
  }),
  read: async () => [],
}));
vi.mock("./follow-key", () => ({
  followKeyOfTitle: async () => "tvdb:1",
  followSegment: encodeURIComponent,
}));
vi.mock("./shell-doors", () => ({ toast: { show: () => undefined } }));
vi.mock("./store-access", () => ({ store: { read: () => ({ state: {} }), touch: () => undefined } }));

const { heldMediaIdOf, installQueueActions, queueKey, stagedMediaAddress, stagedMediumOf, stagingKey } = await import("./queue");

const STAGED = { title: "Dune (2021)", mediaId: "0123456789abcdef" };
const UNSTAGED = { title: "Silo", mediaId: null };
// TWO CARDS OF ONE TITLE, each its own folder: two failed episodes of one show.
const FIRST_EPISODE = { title: "Severance", season: 2, episode: 5, mediaId: "aaaaaaaaaaaaaaaa" };
const SECOND_EPISODE = { title: "Severance", season: 2, episode: 6, mediaId: "bbbbbbbbbbbbbbbb" };
// How long a pick waits before its send leaves (the undo window), and a margin past it.
const PAST_THE_UNDO_WINDOW = 7_100;

/**
 * An element a tap reached, as `lib/verbs` hands it: only its dataset is read.
 *
 * @param dataset Its `data-*` attributes, camel-cased.
 * @returns The element.
 */
function tapped(dataset: Record<string, string>): HTMLElement {
  return { dataset } as unknown as HTMLElement;
}

describe("a staging verb's address", () => {
  let client: QueryClient;

  beforeEach(() => {
    sent.length = 0;
    client = new QueryClient();
    client.setQueryData(queueKey(""), { arrivals: [], inFlight: [], blocked: [UNSTAGED], takeable: [] });
    client.setQueryData(stagingKey(""), { stuck: [STAGED], moving: [], settled: [] });
    installQueueActions(client);
  });

  it("is the card's mediaId, read off the card", () => {
    expect(heldMediaIdOf(client, "", "Dune (2021)")).toBe("0123456789abcdef");
    expect(stagedMediaAddress("0123456789abcdef", "continue")).toBe("/api/v1/staging/media/0123456789abcdef/continue");
  });

  it("is none for a card no staged folder backs", () => {
    expect(heldMediaIdOf(client, "", "Silo")).toBeNull();
    expect(heldMediaIdOf(client, "", "Nobody")).toBeNull();
  });

  it("continues the staged medium by its id, never by its title", async () => {
    const actions = (await import("./queue")).queueActions;

    actions?.resolve("Dune (2021)");
    await new Promise((settle) => setTimeout(settle, 20));

    expect(sent).toEqual([{ method: "POST", address: "/api/v1/staging/media/0123456789abcdef/continue" }]);
  });

  // « À TRAITER » DRAWS THE ARRIVALS beside the blocked cards: a folder answered there stayed drawn until the next read.
  it("takes the card out of every list that holds it, and an undo puts it back in each", async () => {
    vi.stubGlobal("window", globalThis);
    vi.useFakeTimers();
    try {
      const other = { title: "Silo", mediaId: "cccccccccccccccc" };
      const queue = { arrivals: [other, STAGED], inFlight: [STAGED], blocked: [], takeable: [], outages: [{ tracker: "c411" }] };
      client.setQueryData(queueKey(""), queue);
      const actions = (await import("./queue")).queueActions;

      const undo = actions?.pick("Dune (2021)", "Dune (2021)", STAGED.mediaId);
      expect(client.getQueryData(queueKey(""))).toEqual({ ...queue, arrivals: [other], inFlight: [] });
      expect(client.getQueryData(stagingKey(""))).toEqual({ stuck: [], moving: [], settled: [] });

      undo?.();
      expect(client.getQueryData(queueKey(""))).toEqual(queue);
      expect(client.getQueryData(stagingKey(""))).toEqual({ stuck: [STAGED], moving: [], settled: [] });
      await vi.advanceTimersByTimeAsync(PAST_THE_UNDO_WINDOW);
      expect(sent).toEqual([]);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }
  });

  it("picks for the medium its card served, read before the pick takes the card out of the cache", async () => {
    // NO CARRIED MEDIUM: the id is read off the cache's card, which the pick's optimistic write then
    // removes. Read after it, no card answers to the title and the title itself would be the address.
    vi.stubGlobal("window", globalThis);
    vi.useFakeTimers();
    try {
      const actions = (await import("./queue")).queueActions;

      actions?.pick("Dune (2021)", "Dune (2021)");
      await vi.advanceTimersByTimeAsync(PAST_THE_UNDO_WINDOW);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }

    expect(sent).toEqual([{ method: "POST", address: "/api/v1/staging/media/0123456789abcdef/continue" }]);
  });

  it("sends nothing for a card no staged folder backs, and puts it back", async () => {
    const actions = (await import("./queue")).queueActions;
    // THE REFUSAL ESCAPES as every refused continue does (`deliver` rethrows): caught here, not asserted.
    const caught = () => undefined;
    runner.on("unhandledRejection", caught);

    actions?.resolve("Silo");
    await new Promise((settle) => setTimeout(settle, 20));
    runner.off("unhandledRejection", caught);

    expect(sent).toEqual([]);
    expect(client.getQueryData<{ blocked: unknown[] }>(queueKey(""))?.blocked).toEqual([UNSTAGED]);
  });
});

describe("two cards of one title (review of torrent-mate#975, finding 1)", () => {
  let client: QueryClient;

  beforeEach(() => {
    sent.length = 0;
    client = new QueryClient();
    client.setQueryData(queueKey(""), { arrivals: [], inFlight: [], blocked: [FIRST_EPISODE], takeable: [] });
    client.setQueryData(stagingKey(""), { stuck: [SECOND_EPISODE], moving: [], settled: [] });
    installQueueActions(client);
  });

  it("names no medium by their shared title: neither card's folder is guessed", () => {
    expect(heldMediaIdOf(client, "", "Severance")).toBeNull();
    expect(heldMediaIdOf(client, "", "Severance|S02E06")).toBe(SECOND_EPISODE.mediaId);
  });

  it("continues the tapped card's own medium, never the first card of its title", async () => {
    const actions = (await import("./queue")).queueActions;

    actions?.resolve("Severance", undefined, SECOND_EPISODE.mediaId);
    await new Promise((settle) => setTimeout(settle, 20));

    expect(sent).toEqual([{ method: "POST", address: `/api/v1/staging/media/${SECOND_EPISODE.mediaId}/continue` }]);
  });

  it("sends nothing when the tapped card named no medium, though another card of its title has one", async () => {
    const actions = (await import("./queue")).queueActions;
    const caught = () => undefined;
    runner.on("unhandledRejection", caught);

    actions?.resolve("Severance", undefined, null);
    await new Promise((settle) => setTimeout(settle, 20));
    runner.off("unhandledRejection", caught);

    expect(sent).toEqual([]);
  });

  it("sends nothing on a title alone that two folders answer to", async () => {
    const actions = (await import("./queue")).queueActions;
    const caught = () => undefined;
    runner.on("unhandledRejection", caught);

    actions?.resolve("Severance");
    await new Promise((settle) => setTimeout(settle, 20));
    runner.off("unhandledRejection", caught);

    expect(sent).toEqual([]);
  });

  it("picks for the tapped card's medium once the undo window closes (finding 5)", async () => {
    // THE HELD SEND WAITS ON THE PAGE'S TIMER: the runner's global stands for the page, its clock faked.
    vi.stubGlobal("window", globalThis);
    vi.useFakeTimers();
    try {
      const actions = (await import("./queue")).queueActions;

      actions?.pick("Severance", "Severance (2022)", SECOND_EPISODE.mediaId);
      expect(sent).toEqual([]);
      await vi.advanceTimersByTimeAsync(PAST_THE_UNDO_WINDOW);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }

    expect(sent).toEqual([{ method: "POST", address: `/api/v1/staging/media/${SECOND_EPISODE.mediaId}/continue` }]);
  });

  it("leaves the tapped card's medium as it is (finding 5)", async () => {
    const actions = (await import("./queue")).queueActions;

    expect(await actions?.leave("Severance", SECOND_EPISODE.mediaId)).toBe("left");
    await new Promise((settle) => setTimeout(settle, 20));

    expect(sent).toEqual([{ method: "POST", address: `/api/v1/staging/media/${SECOND_EPISODE.mediaId}/continue` }]);
  });
});

describe("a door opened from no card", () => {
  // A FOLDER NAME IS NEVER AN ADDRESS (review of torrent-mate#989, finding 3): a decision's folder
  // no card answers to, its medium unread, is refused as a card serving none is — nothing is sent.
  it("sends nothing for a decision's folder no card answers to and no medium names (row 126)", async () => {
    sent.length = 0;
    const client = new QueryClient();
    client.setQueryData(queueKey(""), { arrivals: [], inFlight: [], blocked: [], takeable: [] });
    client.setQueryData(stagingKey(""), { stuck: [STAGED], moving: [], settled: [] });
    installQueueActions(client);
    const actions = (await import("./queue")).queueActions;
    // THE REFUSAL ESCAPES as every refused continue does (`deliver` rethrows): caught here, not asserted.
    const caught = () => undefined;
    runner.on("unhandledRejection", caught);

    actions?.resolve("Furious.S01E01.MULTi.1080p.WEB-DL");
    await new Promise((settle) => setTimeout(settle, 20));
    runner.off("unhandledRejection", caught);

    expect(sent).toEqual([]);
  });
});

describe("the staged medium a tapped act carries", () => {
  it("is the card's id, null where the card served none, undefined where no card drew the act", () => {
    expect(stagedMediumOf(tapped({ stagedMedium: SECOND_EPISODE.mediaId }))).toBe(SECOND_EPISODE.mediaId);
    expect(stagedMediumOf(tapped({ stagedMedium: "" }))).toBeNull();
    expect(stagedMediumOf(tapped({}))).toBeUndefined();
  });
});
