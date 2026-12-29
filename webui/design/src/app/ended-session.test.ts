// A session that is over: the gate at the tap, why it ended, and nothing of it left for whoever signs in next.
//
// WHAT MAKES THIS NON-VACUOUS. The banner's « Se reconnecter » is the act the notice really offers, over the entry
// the frame really installs: it used to go to `/login`, an address no route draws anything for, and the page stayed
// as it was. The cache, the reads and the two accounts are the real client's, over a `fetch` that answers what the
// server does.
import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import FR from "../i18n/fr.json";

const landed: string[] = [];
const forgotten = vi.hoisted(() => ({ outbox: 0 }));

vi.mock("./frame-verbs", () => ({ landSignedIn: (page: string) => landed.push(page) }));
vi.mock("./navigation", () => ({
  entryPageFor: () => "acq", rowFor: (id: string) => ({ id }), opensFor: () => true, NAVIGATION: [],
}));
vi.mock("./outbox", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./outbox")>()),
  forgetOutbox: async () => { forgotten.outbox += 1; },
}));

type Fake = { dataset: Record<string, string>; hidden: boolean; textContent: string; [key: string]: unknown };

/** An element the gate can fill and listen on. */
function element(hidden = false): Fake {
  const made: Fake = {
    dataset: {}, hidden, textContent: "", listeners: {} as Record<string, (event: unknown) => void>,
    addEventListener: (type: string, listener: (event: unknown) => void) => {
      (made.listeners as Record<string, unknown>)[type] = listener;
    },
    setAttribute: () => {}, append: () => {}, reset: () => {}, querySelector: () => null,
    insertBefore: (line: Fake) => { parts[`[data-part="${line.dataset.part}"]`] = line; },
  };
  return made;
}

let parts: Record<string, Fake>;
let client: QueryClient;
let asked: string[];
let replaced: string[];
/** What the server answers `/auth/me` with: an account, or the code of a refusal. */
let session: { id: string } | { code: string };

const ACCOUNT = "/api/v1/auth/me";

/** Waits until every promise chained by an act has run. */
async function settle(): Promise<void> {
  for (let turn = 0; turn < 20; turn += 1) await new Promise((done) => setTimeout(done, 0));
}

beforeEach(async () => {
  vi.resetModules();
  landed.length = 0;
  asked = [];
  replaced = [];
  forgotten.outbox = 0;
  parts = { "#login": element(true), "#loginform": element(), '[data-part="login/plex"]': element() };
  vi.stubGlobal("document", { querySelector: (selector: string) => parts[selector] ?? null, createElement: () => element() });
  vi.stubGlobal("window", { addEventListener: () => {}, matchMedia: () => ({ matches: false }), setTimeout: () => 0 });
  vi.stubGlobal("location", { pathname: "/media", search: "?cat=movies", replace: (address: string) => replaced.push(address) });
  // ONE TAB: the entries earlier cases installed would otherwise hear this one sign out.
  vi.stubGlobal("BroadcastChannel", undefined);
  vi.stubGlobal("sessionStorage", { getItem: () => null, setItem: () => {}, removeItem: () => {} });
  vi.stubGlobal("FormData", class { get(): string { return "typed@example.invalid"; } });
  session = { code: "auth.account_deleted" };
  vi.stubGlobal("fetch", async (address: string) => {
    asked.push(address);
    if (address.endsWith("/auth/login")) return new Response("{}", { status: 200 });
    return "code" in session
      ? new Response(JSON.stringify(session), { status: 401 })
      : new Response(JSON.stringify({ forbiddenWrites: [], role: { kind: "admin", rights: [] }, ...session }), { status: 200 });
  });
  const queries = await import("../lib/query-client");
  client = queries.createQueryClient();
  queries.installSharedQueryClient(client);
  client.setQueryData([ACCOUNT], { id: "account-1", name: "Somebody" });
  client.setQueryData(["/api/v1/acquisition/followed"], [{ title: "A followed title" }]);
  const doors = await import("../lib/shell-doors");
  doors.fillPanelDoor({ close: () => {} } as never);
  doors.fillBridgeDoor({ replace: () => {} } as never);
  (await import("./entry")).installEntry();
});

afterEach(() => vi.unstubAllGlobals());

/** Signs in through the gate's password door, the server then answering as one account. */
async function signInAs(id: string): Promise<void> {
  session = { id };
  const listeners = parts["#loginform"].listeners as Record<string, (event: unknown) => void>;
  listeners.submit({ preventDefault: () => {}, currentTarget: parts["#loginform"] });
  await settle();
}

describe("« Se reconnecter » on a session the live connection says is over", () => {
  it("shows the gate at the tap, then says why, and keeps the place", async () => {
    const { whatToOffer } = await import("./connection-notice");

    whatToOffer("refused", true, 0, 0).act();

    expect(parts["#login"].hidden).toBe(false);
    await settle();
    expect(parts['[data-part="login/reason"]'].textContent).toBe(FR.screens.gate.reasonAccountDeleted);
    await signInAs("account-1");
    expect(landed).toEqual(["lib"]);
  });

  it("shows it when the server does not answer either, with no reason made up", async () => {
    vi.stubGlobal("fetch", async () => { throw new TypeError("Failed to fetch"); });
    const { whatToOffer } = await import("./connection-notice");

    whatToOffer("refused", true, 0, 0).act();
    await settle();

    expect(parts["#login"].hidden).toBe(false);
    expect(parts['[data-part="login/reason"]']).toBeUndefined();
  });
});

describe("what an ended session read", () => {
  it("leaves the cache with it, and nothing is read again behind the gate", async () => {
    const { read } = await import("../lib/query-client");
    await read("/api/v1/library").catch(() => undefined);
    await settle();

    expect(client.getQueryData(["/api/v1/acquisition/followed"])).toBeUndefined();
    expect(client.getQueryData([ACCOUNT])).toBeUndefined();
    asked.length = 0;
    await expect(read("/api/v1/acquisition/followed")).rejects.toMatchObject({ status: 401 });
    expect(asked).toEqual([]);
    expect(parts['[data-part="login/reason"]'].textContent).toBe(FR.screens.gate.reasonAccountDeleted);
  });

  it("leaves on a sign-out too", async () => {
    session = { id: "account-1" };
    const { signOut } = await import("./entry");
    await signOut();
    expect(client.getQueryData(["/api/v1/acquisition/followed"])).toBeUndefined();
  });

  it("is read again once the gate is lifted", async () => {
    const { read } = await import("../lib/query-client");
    await read("/api/v1/library").catch(() => undefined);
    session = { id: "account-1" };
    (await import("./entry")).hideSignIn(true);
    await expect(read(ACCOUNT)).resolves.toMatchObject({ id: "account-1" });
  });
});

describe("the next sign-in", () => {
  it("starts another account from a fresh document, with nothing waiting and no place kept", async () => {
    const { read } = await import("../lib/query-client");
    await read("/api/v1/library").catch(() => undefined);

    await signInAs("account-2");

    expect(replaced).toEqual(["/"]);
    expect(landed).toEqual([]);
    expect(forgotten.outbox).toBe(1);
  });

  it("gives the same account its place back, in the same document", async () => {
    const { read } = await import("../lib/query-client");
    await read("/api/v1/library").catch(() => undefined);

    await signInAs("account-1");

    expect(replaced).toEqual([]);
    expect(landed).toEqual(["lib"]);
    expect(forgotten.outbox).toBe(0);
  });

  // The screen's draft was asked about at the first way back of any page: whoever had signed in, over nothing they typed.
  it("keeps the same account's unsaved change on its screen, and asks about it on no other page", async () => {
    const drafts = await import("../lib/screen-draft");
    drafts.sayDrawn("/quality/tvdb:42", { nameKey: "screens.profile.name", waiting: 1, save: async () => true });
    const { read } = await import("../lib/query-client");
    await read("/api/v1/library").catch(() => undefined);
    await signInAs("account-1");

    expect(drafts.draftSteppedOff("/acquisition", "/media")).toBeNull();
    expect(drafts.draftSteppedOff("/quality/tvdb:42", "/media")?.waiting).toBe(1);
  });
});
