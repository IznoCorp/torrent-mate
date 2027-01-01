// A follow joined or left is drawn so from the tap, on whatever screen the person is: the row stays what it was.
//
// WHAT MAKES THIS NON-VACUOUS. The server never answers here: what is read is the cache the tap wrote. A join replaced
// the whole row by a bare new follow, its counts and its followers gone, and leaving took the row away from an account
// that still reads it.
import { QueryClient } from "@tanstack/react-query";
import { beforeAll, describe, expect, it, vi } from "vitest";
import { rightsOf } from "../../lib/rights";
import type { Schemas } from "../../lib/contract-schemas";

const who = vi.hoisted(() => ({ rights: undefined as unknown, send: (): Promise<unknown> => new Promise(() => undefined) }));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()), send: () => who.send(),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()), heldRights: () => who.rights,
}));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state: { scen: "" } }), touch: () => undefined } }));

const { accountQuery } = await import("../../lib/account");
const { HELD } = await import("../../lib/query-client");
const queries = await import("./queries");
const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
const KEY = queries.followsQuery().queryKey;
const ME = { id: "a", name: "Camille" };
const LEA = { id: "b", name: "Léa" };
const FOLLOW = { title: "The Invented Kitchen", kind: "show", status: "acquiring", ids: { tvdb: 9001 }, owned: 10, aired: 46 };

/** Signs in an account holding these rights. */
function signIn(rights: string[]): void {
  const account = { ...ME, role: { id: "r", kind: "ordinary", rights }, forbiddenWrites: [] } as unknown as Schemas["Account"];
  who.rights = rightsOf(account);
  client.setQueryData(accountQuery.queryKey, account);
}

const drawn = () => client.getQueryData<Record<string, unknown>[]>(KEY) ?? [];

describe("a follow others hold", () => {
  beforeAll(() => queries.installFollowActions(client));

  it("keeps its row when it is joined, with one follower more", () => {
    signIn(["acquisition.see.others"]);
    client.setQueryData(KEY, [{ ...FOLLOW, requesters: [LEA] }]);
    void queries.followActions?.add({ title: FOLLOW.title, kind: "show", status: "unverified", ids: { tvdb: 9001 } } as never);
    expect(drawn()).toEqual([{ ...FOLLOW, requesters: [LEA, ME] }]);
  });

  it("keeps its row when it is left by who still reads it, and leaves the list of who does not", () => {
    signIn(["acquisition.see.others"]);
    client.setQueryData(KEY, [{ ...FOLLOW, requesters: [LEA, ME] }]);
    void queries.followActions?.remove("tvdb:9001");
    expect(drawn()).toMatchObject([{ requesters: [LEA] }]);

    signIn([]);
    client.setQueryData(KEY, [{ ...FOLLOW, requesters: [LEA, ME] }]);
    void queries.followActions?.remove("tvdb:9001");
    expect(drawn()).toEqual([]);
  });
});

// THE SERVER VERIFIES A NEW FOLLOW AT ONCE: drawn « Non vérifié » until it answered, the sheet offered « Récupérer la // french-ok: the UI's words
// saison » while « Suivis » elsewhere already said « Vérification en cours ». // french-ok: the UI's words
describe("a follow made from nothing", () => {
  const add = () => queries.followActions?.add({ title: FOLLOW.title, kind: "show", status: "unverified", ids: { tvdb: 9001 } } as never);

  it("is drawn as being verified from the tap, and as it was where the device keeps the act", async () => {
    signIn([]);
    client.setQueryData(KEY, []);
    void add();
    expect(drawn()).toMatchObject([{ status: "verifying" }]);

    who.send = () => Promise.resolve(HELD);
    client.setQueryData(KEY, []);
    await add();
    expect(drawn()).toMatchObject([{ status: "unverified" }]);

    // BESIDE ANOTHER FOLLOW, whose row the cache shares with the new list: the object drawn is then a copy.
    client.setQueryData(KEY, [{ ...FOLLOW, title: "Another Kitchen", ids: { tvdb: 9002 } }]);
    await add();
    expect(drawn()).toMatchObject([{ status: "unverified", ids: { tvdb: 9001 } }, { ids: { tvdb: 9002 } }]);
  });
});
