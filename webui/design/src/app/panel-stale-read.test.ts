// An open panel says the new fact when an event makes its read stale (« Dernière vérification », dev, 2026-12-26).
//
// WHAT MAKES THIS NON-VACUOUS. A producer is called, not mounted, so its read has no observer and an invalidation only
// marks it: the panel said the old hour, open or opened again, until the page was reloaded. The cache and the panel
// host are the real ones; the server's answer moves between two reads.
import { QueryClient } from "@tanstack/react-query";
import { beforeAll, beforeEach, expect, it, vi } from "vitest";

vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined, history: { state: null } });
  vi.stubGlobal("document", { activeElement: null, addEventListener: () => undefined, querySelectorAll: () => [] });
});
vi.mock("./artwork-arrival", () => ({ installArtworkArrival: () => undefined }));
vi.mock("./layers", () => ({ registerLayer: () => undefined, unwindLayer: () => undefined }));

import { fillBridgeDoor, panel } from "../lib/shell-doors";
import { registerProducer } from "../ui/panel/contract";
import { installPanelHost } from "./panel-host";
import { createStore } from "./store";

const server = { at: "09:00", reads: 0 };
const read = { queryKey: ["checks"], queryFn: async () => { server.reads += 1; return server.at; }, staleTime: () => Infinity };
const FOLLOWS = { followsEvents: true } as const;
const STANDS = { followsEvents: false, because: "a test's own" } as const;
for (const [kind, follows] of [["facts", FOLLOWS], ["form", STANDS]] as const) {
  registerProducer(kind, {
    needs: [read], ...follows,
    produce: (_subject, cache) => ({ title: String(cache.held(read.queryKey)), blocs: [] }) as never,
  });
}

const store = createStore();
const client = new QueryClient();
const shown = () => (store.read().state.panelDescriptor as { title: string }).title;

beforeAll(() => {
  fillBridgeDoor({ pushLayer: () => undefined } as never);
  installPanelHost(store, client);
});

beforeEach(async () => {
  panel.close();
  client.clear();
  server.at = "09:00";
  await client.fetchQuery(read);
});

it("is put back on the new fact while it is open", async () => {
  panel.produce("facts", "");
  expect(shown()).toBe("09:00");
  server.at = "10:00";
  await client.invalidateQueries({ queryKey: read.queryKey });
  await vi.waitFor(() => expect(shown()).toBe("10:00"));
});

// A ROLE'S PANEL puts the focus in the field of its name as it opens: it never followed a change made in another tab
// (played on the built client, 2026-12-29).
it.each([["the field it opened on, untouched", "Guests", "10:00"], ["a field being typed in", "Gues", "09:00"]])(
  "with the focus in %s, the panel says what keeps the reader's typing",
  async (_, value, expected) => {
    panel.produce("facts", "");
    const field = { value, defaultValue: "Guests", closest: () => ({}), matches: (asked: string) => asked.includes("input") };
    vi.stubGlobal("document", { ...document, activeElement: field });
    server.at = "10:00";
    await client.invalidateQueries({ queryKey: read.queryKey });
    await new Promise((done) => setTimeout(done, 20));
    vi.stubGlobal("document", { ...document, activeElement: null });

    expect(shown()).toBe(expected);
  },
);

it("opened after the event, says the held fact then the new one", async () => {
  server.at = "10:00";
  await client.invalidateQueries({ queryKey: read.queryKey });
  panel.produce("form", "");
  await vi.waitFor(() => expect(shown()).toBe("10:00"));
});

it("leaves a panel that did not ask to follow events as it is", async () => {
  panel.produce("form", "");
  const reads = server.reads;
  await client.invalidateQueries({ queryKey: read.queryKey });
  await new Promise((done) => setTimeout(done, 20));
  expect(server.reads).toBe(reads);
});

// « Corriger l'année », while journeys were running (dev, twice on 2026-12-28): the first tap did nothing, the second
// worked. The tap asked for a panel whose read was not held yet; a journey's event redrew the panel under it meanwhile,
// and that redraw counted as a newer ask, which dropped the reader's.
const gate = { open: () => undefined as void };
const slow = {
  queryKey: ["slow"], staleTime: () => Infinity,
  queryFn: () => new Promise<string>((land) => { gate.open = () => land("landed"); }),
};
registerProducer("door", {
  ...STANDS,
  needs: () => [slow],
  produce: (_subject, cache) => {
    const landed = cache.held(slow.queryKey);
    return landed === undefined ? null : { title: String(landed), blocs: [] } as never;
  },
});

it("opens the panel a tap asked for, though an event redraws the one it was tapped in meanwhile", async () => {
  panel.produce("facts", "");
  const opens = panel.produce("door", "x");
  server.at = "10:00";
  await client.invalidateQueries({ queryKey: read.queryKey });
  await vi.waitFor(() => expect(shown()).toBe("10:00"));

  gate.open();
  await opens;

  expect(shown()).toBe("landed");
});

it("keeps the panel a tap opened when the redraw of the one before lands after it", async () => {
  panel.produce("facts", "");
  client.removeQueries({ queryKey: read.queryKey });
  const redrawn = panel.redraw();
  client.setQueryData(slow.queryKey, "landed");
  panel.produce("door", "x");
  await redrawn;
  await new Promise((done) => setTimeout(done, 5));

  expect(shown()).toBe("landed");
});

it("holds what was tapped until its panel opens, and nothing for one that opens at once", async () => {
  const opens = panel.produce("door", "x");
  let landed = false;
  void opens?.then(() => { landed = true; });
  await new Promise((done) => setTimeout(done, 5));
  expect(landed).toBe(false);
  gate.open();
  await opens;

  expect(shown()).toBe("landed");
  expect(panel.produce("door", "x")).toBeUndefined();
});

// A SHOW'S PANEL OPENED FOR THE FIRST TIME after its search ended: its membership was not held, so it opened once that
// was read, and the seasons' figures the event had marked stayed « 6 asked » while it was open (a copy, 2026-12-31).
it("opened once its need is read, reads again what an event marked beyond its needs", async () => {
  const need = { queryKey: ["membership"], queryFn: async () => "held", staleTime: () => Infinity };
  registerProducer("figures", {
    ...FOLLOWS,
    needs: () => [need],
    alsoReads: () => [read],
    produce: (_subject, cache) =>
      cache.held(need.queryKey) === undefined ? null : { title: String(cache.held(read.queryKey)), blocs: [] } as never,
  });
  server.at = "10:00";
  await client.invalidateQueries({ queryKey: read.queryKey });
  await panel.produce("figures", "x");
  await vi.waitFor(() => expect(shown()).toBe("10:00"));
});
