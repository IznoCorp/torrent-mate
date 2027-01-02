// What a panel needs is asked once who is asking is known, never dropped because the account had not landed.
//
// WHAT MAKES THIS NON-VACUOUS. A panel opened by its address at the start of the application filtered its reads on an
// account nobody had read yet: those under a right were left out for good, and the panel offered fewer acts than the
// same one opened by a tap (« Voir le parcours », read as each account, 2027-01-02). // french-ok: rendered copy quoted
import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";

import { installSharedQueryClient } from "../lib/query-client";
import type { PanelNeed } from "../ui/panel/contract";
import { askNeeds } from "./ask-needs";

const signedIn = vi.hoisted(() => ({ rights: null as string[] | null }));
vi.mock("../lib/query-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/query-client")>();
  return {
    ...actual,
    // A LIVE BINDING, which a spread would freeze before the cache is installed.
    get sharedQueryClient() { return actual.sharedQueryClient; },
    read: async () => {
      if (signedIn.rights === null) throw new Error("nobody");
      return { id: "me", forbiddenWrites: [], role: { kind: "custom", rights: signedIn.rights } };
    },
  };
});

/** Two needs, one under a right, which say when they are read. */
function needsOf(read: string[]): PanelNeed[] {
  const need = (name: string, right?: "acquisition.request") => ({
    queryKey: [name], queryFn: async () => { read.push(name); return name; }, ...(right ? { right } : {}),
  });
  return [need("open"), need("closed", "acquisition.request")] as PanelNeed[];
}

/** A client whose account lands with these rights when it is asked. */
function clientOf(rights: string[] | null): QueryClient {
  signedIn.rights = rights;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  installSharedQueryClient(client);
  return client;
}

describe("a panel's needs", () => {
  it("are all read by an account that may, though it lands after the panel was asked for", async () => {
    const read: string[] = [];
    await askNeeds(clientOf(["acquisition.request"]), needsOf(read));
    expect(read.sort()).toEqual(["closed", "open"]);
  });

  it("leave out what the account may not read", async () => {
    const read: string[] = [];
    await askNeeds(clientOf(["library.read"]), needsOf(read));
    expect(read).toEqual(["open"]);
  });

  it("still read what asks no right when nobody is signed in", async () => {
    const read: string[] = [];
    await askNeeds(clientOf(null), needsOf(read));
    expect(read).toEqual(["open"]);
  });
});
