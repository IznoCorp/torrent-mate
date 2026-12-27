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
for (const [kind, followsEvents] of [["facts", true], ["form", false]] as const) {
  registerProducer(kind, {
    needs: [read], followsEvents,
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
