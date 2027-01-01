// A read is asked only by an account that may make it (dev: an Invité's every page asked `/acquisition/suggestions` and
// every sheet `/decisions/`, each refused 403).
//
// WHAT MAKES THIS NON-VACUOUS. The host, the cache, the deck's install and the decisions' hooks are the real ones; the
// read is counted where it leaves.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const asked = vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined, history: { state: null } });
  vi.stubGlobal("document", { activeElement: null, addEventListener: () => undefined, querySelectorAll: () => [] });
  return [] as string[];
});
vi.mock("../../app/artwork-arrival", () => ({ installArtworkArrival: () => undefined }));
vi.mock("../../app/layers", () => ({ registerLayer: () => undefined, unwindLayer: () => undefined }));
vi.mock("../../lib/query-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../lib/query-client")>();
  return {
    ...actual,
    // A LIVE BINDING, which a spread would freeze before the cache is installed.
    get sharedQueryClient() { return actual.sharedQueryClient; },
    read: async (address: string) => {
      asked.push(address);
      return { suggestions: [], nextCursor: null, pending: [], settled: [] };
    },
  };
});

import "./panel-suggestion";
import { installSuggestionsLookup } from "./queries";
import { DECISIONS_QUERY, useDecisions, useDecisionsAwaited } from "./decision-queries";
import { installPanelHost, refillProducers } from "../../app/panel-host";
import { createStore } from "../../app/store";
import { heldRights } from "../../lib/account";
import { mayRead } from "../../lib/rights";
import { ACCOUNT_KEY } from "../../lib/query-keys";
import { installSharedQueryClient } from "../../lib/query-client";
import { fillBridgeDoor } from "../../lib/shell-doors";

const SUGGESTIONS = "/api/v1/acquisition/suggestions";
const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
fillBridgeDoor({ pushLayer: () => undefined } as never);
installSharedQueryClient(client);
installPanelHost(createStore(), client);

/** Lets what was started run. */
const turns = async () => {
  for (let turn = 0; turn < 20; turn += 1) await Promise.resolve();
};

/** Signs an account holding some rights in. */
const signedIn = async (rights: string[]) => {
  client.setQueryData(ACCOUNT_KEY, { id: "a", forbiddenWrites: [], role: { kind: "ordinary", rights } });
  await turns();
};

/** What the decisions' hooks answer for the signed-in account. */
const decisions = () => renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(() =>
  createElement("p", null, `${useDecisions().fetchStatus} ${String(useDecisionsAwaited())}`))));

beforeEach(() => {
  asked.length = 0;
  client.clear();
});

describe("the suggestions", () => {
  it("are not asked by an Invité, at the boot or by the panels", async () => {
    installSuggestionsLookup(client);
    await signedIn(["library.read"]);
    refillProducers!();
    await turns();
    expect(asked).not.toContain(SUGGESTIONS);
  });

  it("are asked once the right is gained", async () => {
    installSuggestionsLookup(client);
    await signedIn(["library.read"]);
    await signedIn(["library.read", "acquisition.request"]);
    expect(asked.filter((one) => one === SUGGESTIONS)).toHaveLength(1);
  });

  it("are asked at the boot of an account that may", async () => {
    await signedIn(["acquisition.request"]);
    installSuggestionsLookup(client);
    await turns();
    expect(asked).toContain(SUGGESTIONS);
  });
});

describe("the decisions", () => {
  it("are neither asked nor awaited for an Invité", async () => {
    await signedIn(["library.read"]);
    expect(decisions()).toBe("<p>idle false</p>");
    expect(mayRead(DECISIONS_QUERY, heldRights)).toBe(false);
  });

  it.each([["acquisition.request"], ["acquisition.see.others"]])("are asked with %s", async (right) => {
    await signedIn(["library.read", right]);
    expect(decisions()).toBe("<p>fetching true</p>");
    expect(mayRead(DECISIONS_QUERY, heldRights)).toBe(true);
  });
});
