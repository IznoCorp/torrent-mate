// Every deletion control acts, and acts the same way (row 718): the panel's act and the row's swipe reach the one
// `del` verb, which opens the one confirmation with the library's served reference — never the title.
//
// WHAT MAKES THIS NON-VACUOUS. The panel is the real `media` producer run over a query cache holding the membership
// the library serves; the row is the real row markup. Each control's attributes are turned into the dataset a
// browser builds from them, and handed to the verb the tap registry holds, as a tap would. Before row 718 the
// panel's act carried the title alone and the verb returned on it in silence: the first case finds no reference,
// and the third finds the dialog never opened. A row without an identity drew a swipe that did the same.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "../../lib/unit-words";
import { producerFor, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { queueKey, stagingKey } from "../../lib/queue";
import { membershipQuery, type Membership } from "../../lib/membership";
import { followsQuery, incompleteShowsQuery } from "../acquisition/queries";
import type { LibraryRow } from "./types";

const world = vi.hoisted(() => ({
  client: undefined as unknown,
  verbs: new Map<string, (subject: string, element: HTMLElement) => void>(),
  opened: [] as unknown[][],
  said: [] as string[],
}));

vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  get sharedQueryClient() {
    return world.client;
  },
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, act: (subject: string, element: HTMLElement) => void) => world.verbs.set(name, act),
}));
vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: { isOpen: () => false, redraw: () => undefined, close: () => undefined },
  toast: { show: ({ message }: { message: string }) => world.said.push(message) },
  screens: undefined, redraw: () => undefined, replaceAddress: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "", selMode: false } }), write: () => undefined },
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));
// THE ONE CONFIRMATION, observed: what the verb hands it is what the dialog measures, names and sends.
vi.mock("./delete-dialog", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./delete-dialog")>()),
  openDeleteDialog: async (doomed: unknown[]) => {
    world.opened.push(doomed);
  },
}));

await import("../acquisition/panel-follow");
await import("./verbs");
const { libraryRowMarkup } = await import("./library-rows");

const TITLE = "Invented Film (2031)";
const SERVED = { provider: "tmdb", providerId: "9101" };

/** The cache the panel reads: nothing followed, nothing queued, the library serving this membership of the title. */
function cacheHolding(membership: Membership): PanelCache {
  const held = new QueryClient();
  held.setQueryData(queueKey(""), { takeable: [], inFlight: [], blocked: [], arrivals: [] });
  held.setQueryData(stagingKey(""), { stuck: [], moving: [], settled: [] });
  held.setQueryData(followsQuery().queryKey, []);
  held.setQueryData(membershipQuery(TITLE).queryKey, membership);
  held.setQueryData(incompleteShowsQuery.queryKey, []);
  world.client = held;
  return { held: (key: readonly unknown[]) => held.getQueryData(key as unknown[]) } as unknown as PanelCache;
}

/** The membership the library serves of a film it holds once — with this identity, or with none. */
function held(ids: Record<string, string> | null): Membership {
  return { inLibrary: true, rows: 1, incomplete: false, ids, kind: "movie" } as Membership;
}

/** The deletion act a panel descriptor offers, or undefined. */
function deletionOf(panel: PanelDescriptor | null | undefined): Record<string, string> | undefined {
  let found: Record<string, string> | undefined;
  const walk = (node: unknown): void => {
    if (Array.isArray(node)) node.forEach(walk);
    else if (node !== null && typeof node === "object") {
      const target = (node as { target?: Record<string, string> }).target;
      if (target?.del !== undefined) found = target;
      Object.values(node).forEach(walk);
    }
  };
  walk(panel);
  return found;
}

/** The element a browser draws from `data-*` attributes, by the dataset it builds of them (`del-ref` → `delRef`). */
function drawn(attributes: Record<string, string>): HTMLElement {
  const dataset = Object.fromEntries(
    Object.entries(attributes).map(([name, value]) => [name.replace(/-([a-z])/g, (_, letter: string) => letter.toUpperCase()), value]),
  );
  return { dataset } as unknown as HTMLElement;
}

/** The `data-*` attributes of the row's swipe button, read off its markup. */
function swipeOf(markup: string): Record<string, string> | null {
  const button = /<button[^>]*data-swipeact="del"[^>]*>/.exec(markup)?.[0];
  if (button === undefined) return null;
  return Object.fromEntries([...button.matchAll(/data-([a-z-]+)="([^"]*)"/g)].map(([, name, value]) => [name, value]));
}

/** Taps a control: its own attributes, handed to the verb the registry holds for `del`. */
function tap(attributes: Record<string, string>): void {
  world.verbs.get("del")?.(attributes.del, drawn(attributes));
}

beforeEach(async () => {
  world.opened.length = 0;
  world.said.length = 0;
  await i18next.changeLanguage("fr");
});

describe("« Supprimer de la médiathèque », on the follow and library panel", () => {
  it("carries the reference and the kind the library serves, never the title alone", () => {
    const act = deletionOf(producerFor("media")?.(TITLE, cacheHolding(held({ tmdb: "9101", imdb: "tt0000001" }))));
    expect(act).toEqual({ del: TITLE, "del-ref": "tmdb:9101", "del-kind": "movie" });
  });

  it("is not offered where the library serves no identity: absent, never inert", () => {
    const panel = producerFor("media")?.(TITLE, cacheHolding(held(null)));
    expect(panel?.title).toBe(TITLE);
    expect(deletionOf(panel)).toBeUndefined();
  });

  it("opens the confirmation, naming the medium and handing it the served reference", () => {
    const act = deletionOf(producerFor("media")?.(TITLE, cacheHolding(held({ tmdb: "9101" }))));
    tap(act ?? {});
    expect(world.opened).toEqual([[{ title: TITLE, ref: SERVED, kind: "movie" }]]);
  });
});

describe("the row's swipe", () => {
  const REFERENCE = { icons: { trash: "", check: "" } };
  const row = (ids: Record<string, string> | null) => ({ title: TITLE, kind: "movie", ids }) as unknown as LibraryRow;

  it("opens the same confirmation with the same reference as the panel", () => {
    const swipe = swipeOf(libraryRowMarkup(REFERENCE, row({ tmdb: "9101" }), 0, ""));
    expect(swipe).not.toBeNull();
    tap(swipe ?? {});
    expect(world.opened).toEqual([[{ title: TITLE, ref: SERVED, kind: "movie" }]]);
  });

  it("is not drawn on a row the library serves no identity for", () => {
    expect(swipeOf(libraryRowMarkup(REFERENCE, row(null), 0, ""))).toBeNull();
  });
});

describe("the verb, handed no reference", () => {
  it("says why nothing opens, never silent", () => {
    tap({ del: TITLE });
    expect(world.opened).toEqual([]);
    expect(world.said).toEqual([i18next.t("verbs.library.deleteUnidentified", { title: TITLE })]);
  });
});
