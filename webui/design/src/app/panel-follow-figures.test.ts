// The follow's panel says the server's present figures by every way back to it, and while it stays open.
//
// THE OPERATOR, preprod, 2026-12-30: five seasons were being filed, the panel said « 10 sur 46 », and closing it, opening
// it again and refreshing changed nothing. The completeness it draws is asked by its producer, not declared among its
// needs, so an event only marked it and nothing asked for it again. The cache, the panel host, the live rules and the
// follow's own reads are the real ones; only the server's answer moves.
import type { QueryClient } from "@tanstack/react-query";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined, history: { state: null } });
  vi.stubGlobal("document", { activeElement: null, addEventListener: () => undefined, querySelectorAll: () => [] });
});
vi.mock("./artwork-arrival", () => ({ installArtworkArrival: () => undefined }));
vi.mock("./layers", () => ({ registerLayer: () => undefined, unwindLayer: () => undefined }));

import { installForegroundRefresh } from "../lib/foreground-refresh";
import { createQueryClient } from "../lib/query-client";
import { announce } from "../lib/relay-events";
import { completenessQuery } from "../lib/season-rows";
import { fillBridgeDoor, panel } from "../lib/shell-doors";
import { installStore } from "../lib/store-access";
import { furtherReadsOf, registerProducer } from "../ui/panel/contract";
import { installLiveUpdates } from "./live-updates";
import { installPanelHost } from "./panel-host";
import { createStore } from "./store";

const server = { held: 10, reads: 0, open: undefined as undefined | (() => void), slow: false };
const { queryKey } = completenessQuery("tvdb:9001");
const completeness = {
  queryKey, staleTime: () => Infinity,
  queryFn: async () => {
    server.reads += 1;
    const answered = server.held;
    if (server.slow) await new Promise<void>((land) => { server.open = land; });
    return answered;
  },
};
// WHAT THE FOLLOW'S PANEL DOES: it draws a read that is not among its declared needs.
registerProducer("figures", {
  followsEvents: true,
  needs: () => [],
  alsoReads: () => [completeness],
  produce: (_subject, cache) => ({ title: String(cache.held(queryKey)), blocs: [] }) as never,
});

const store = createStore();
const client: QueryClient = createQueryClient();
const shown = () => (store.read().state.panelDescriptor as { title: string }).title;
let sequence = 0;
const event = (type: string, replay = false) =>
  announce({ id: `${sequence += 1}-0`, type, data: {}, ...(replay ? { replay: true } : {}) } as never);

/** The page as the foreground refresh reads it. */
const page = { visibilityState: "visible", listener: () => undefined as void,
  addEventListener(_: string, listener: () => void) { this.listener = listener; }, removeEventListener: () => undefined };
let clock = 0;

beforeAll(() => {
  fillBridgeDoor({ pushLayer: () => undefined } as never);
  installStore(store);
  installPanelHost(store, client);
  installLiveUpdates(client);
  installForegroundRefresh(client, page as never, () => clock);
});

beforeEach(async () => {
  panel.close();
  client.clear();
  Object.assign(server, { held: 10, reads: 0, open: undefined, slow: false });
  await client.fetchQuery(completeness);
  // The rule's spacing of the case before: each case stands on its own.
  await new Promise((done) => setTimeout(done, 5));
});

describe("the follow's panel, the server holding 36 where it said 10", () => {
  const closed: [string, () => void][] = [
    ["closed and opened again", () => event("LibraryScanCompleted")],
    ["opened after a stream cut short, its missed events replayed", () => event("LibraryScanCompleted", true)],
    ["opened on the way back into the application", () => {
      page.visibilityState = "hidden"; page.listener(); clock += 120_000;
      page.visibilityState = "visible"; page.listener();
    }],
  ];
  it.each(closed)("%s, it says 36", async (_, moved) => {
    panel.produce("figures", "");
    expect(shown()).toBe("10");
    panel.close();
    server.held = 36;
    await vi.waitFor(() => {
      if (client.getQueryState(queryKey)?.isInvalidated !== true) { moved(); throw new Error("not told yet"); }
    }, { timeout: 5_000, interval: 300 });
    panel.produce("figures", "");

    await vi.waitFor(() => expect(shown()).toBe("36"));
  });

  it.each(closed)("left open (%s), it says 36 by itself", async (_, moved) => {
    panel.produce("figures", "");
    server.held = 36;

    await vi.waitFor(() => { moved(); expect(shown()).toBe("36"); }, { timeout: 5_000, interval: 300 });
  });

  it("reads it again when the event lands while the read before it is still out", async () => {
    server.slow = true;
    void client.invalidateQueries({ queryKey });
    panel.produce("figures", "");
    await vi.waitFor(() => expect(server.open).toBeDefined());
    server.held = 36;
    await client.invalidateQueries({ queryKey });
    server.slow = false;
    server.open?.();

    await vi.waitFor(() => expect(shown()).toBe("36"));
  });

  it("leaves a read that fails alone when the panel is drawn again, and says what it held", async () => {
    panel.produce("figures", "");
    const failing = vi.spyOn(completeness, "queryFn").mockRejectedValue(new Error("down"));
    await client.invalidateQueries({ queryKey });
    await vi.waitFor(() => expect(client.getQueryState(queryKey)?.status).toBe("error"));
    const asked = failing.mock.calls.length;
    for (let drawn = 0; drawn < 5; drawn += 1) await panel.redraw();
    await new Promise((done) => setTimeout(done, 20));

    expect(failing.mock.calls.length).toBe(asked);
    expect(shown()).toBe("10");
    failing.mockRestore();
  });
});

describe("the reads each panel of a medium draws beyond its needs", () => {
  it.each(["follow", "media", "acquisition"])("%s declares its seasons and its follow's completeness", async (kind) => {
    await import("../features/acquisition/panels");
    const follow = { title: "Kestrel", kind: "show", ids: { tvdb: 9001 }, status: "acquiring" };
    const card = { title: "Kestrel", kind: "show", ids: { tvdb: 9001 }, acquisitionId: "7", season: 3, episode: null };
    const held = (key: readonly unknown[]) => {
      const address = String(key[0]);
      if (address.endsWith("/followed") && key.length <= 2) return [follow];
      if (address.endsWith("/to-handle")) return { takeable: [], blocked: [], inFlight: [card], arrivals: [] };
      // The sheet of the medium a `media:` address names by its ids.
      if (address === "/api/v1/media") return { title: "Kestrel", ids: { tvdb: 9001 } };
      return undefined;
    };
    const subject = { follow: "tvdb:9001", media: "show:tvdb:9001", acquisition: "7" }[kind]!;
    const reads = furtherReadsOf(kind, subject, { held: held as never }).map((one) => String(one.queryKey[0]));

    expect(reads).toEqual(expect.arrayContaining([expect.stringContaining("/api/v1/media"), expect.stringContaining("/followed")]));
  });
});
