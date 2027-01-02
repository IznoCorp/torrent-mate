// A read a panel needs is asked only by an account that may make it (dev, 2026-12-31: every page a member opened asked
// `/maintenance/schedulers` and was refused 403).
//
// WHAT MAKES THIS NON-VACUOUS. The host, the cache and the « ⋮ » sheet's own registration are the real ones; the read
// is counted where it leaves.
import { QueryClient } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";

const asked = vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined, history: { state: null } });
  vi.stubGlobal("document", { activeElement: null, addEventListener: () => undefined, querySelectorAll: () => [] });
  return [] as string[];
});
vi.mock("./artwork-arrival", () => ({ installArtworkArrival: () => undefined }));
vi.mock("./layers", () => ({ registerLayer: () => undefined, unwindLayer: () => undefined }));
vi.mock("../lib/query-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/query-client")>();
  return {
    ...actual,
    // A LIVE BINDING, which a spread would freeze before the cache is installed.
    get sharedQueryClient() { return actual.sharedQueryClient; },
    read: async (address: string) => {
      asked.push(address);
      return [];
    },
  };
});

import "../features/acquisition/panel-more";
import "../features/library/panel-folders";
import { ACCOUNT_KEY } from "../lib/query-keys";
import { installSharedQueryClient } from "../lib/query-client";
import { fillBridgeDoor } from "../lib/shell-doors";
import { installPanelHost, refillProducers } from "./panel-host";
import { createStore } from "./store";

const SCHEDULERS = "/api/v1/maintenance/schedulers";
const DUPLICATES = "/api/v1/library/duplicates";
const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
fillBridgeDoor({ pushLayer: () => undefined } as never);
installSharedQueryClient(client);
installPanelHost(createStore(), client);

/** Boots the host over an account holding some rights. */
const booted = async (rights: string[]) => {
  client.setQueryData(ACCOUNT_KEY, { id: "a", forbiddenWrites: [], role: { kind: "ordinary", rights } });
  refillProducers!();
  for (let turn = 0; turn < 20; turn += 1) await Promise.resolve();
};

beforeEach(() => {
  asked.length = 0;
  client.clear();
});

describe("the reads the panels need", () => {
  it("asks no scheduler for an account that may not see the system", async () => {
    await booted(["library.read"]);
    expect(asked).not.toContain(SCHEDULERS);
  });

  it("asks them for an account that may", async () => {
    await booted(["system.view"]);
    expect(asked).toContain(SCHEDULERS);
  });

  it("asks no folders of one identifier for an account that may not delete from the library", async () => {
    await booted(["library.read"]);
    expect(asked).not.toContain(DUPLICATES);
  });

  it("asks them for an account that may", async () => {
    await booted(["library.delete"]);
    expect(asked).toContain(DUPLICATES);
  });
});
