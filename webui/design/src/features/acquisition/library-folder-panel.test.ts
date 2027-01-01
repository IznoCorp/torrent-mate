// A library folder's panel, addressed by its title until the contract serves it an id (served-state P2, row 704).
//
// WHAT MAKES THIS NON-VACUOUS. The `dossier` producer is run over a real query cache holding the library listing
// the card was drawn from, the queue and the staging. Four conditions the auditor set (2026-12-23), each its test:
//   1. a staged card resolves by its `mediaId`, though a library folder carries its title;
//   2. two library folders of one title open no folder's panel — the panel says why, and offers nothing;
//   3. the panel offers no act: each would be addressed by the title alone;
//   4. it is not held for a cold reopen: only a staged card's id is.
// Without the title fallback the first folder opens nothing; with a first-match fallback the second opens one;
// with the acts kept the third finds « Re-scraper » and « Supprimer ».
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "../../lib/unit-words";
import type { QueueCard } from "../../lib/engine-queue";
import { holderFor, producerFor, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { queueKey, stagingKey } from "../../lib/queue";
import { membershipByRefQuery, unidentifiedMembershipQuery } from "../../lib/membership";
import { followsQuery, incompleteShowsQuery } from "./queries";

const client = vi.hoisted(() => ({ value: undefined as unknown }));

vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  get sharedQueryClient() {
    return client.value;
  },
}));
vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: { isOpen: () => false, redraw: () => undefined },
  screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }) },
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

await import("./panel-follow");
const { folderSubject } = await import("../../lib/medium-address");

const FOLDER = "BoJack Horseman";
const MEDIA_ID = "0123456789abcdef";

/** A card staged under the folder's title, its staged medium served. */
const staged = {
  title: FOLDER, kind: "show", ids: { tvdb: 7 }, poster: null, season: 1, episode: null,
  journeyId: "tunnel-staged", acquisitionId: null, mediaId: MEDIA_ID,
  ladder: [{ rung: "sorted", state: "current", reason: null, at: 1 }],
} as unknown as QueueCard;

/** The cache: the library listing holding these rows, the staging holding these cards, nothing followed. */
function cacheWith(rows: { title: string; ids: null | Record<string, string> }[], settled: QueueCard[] = []): PanelCache {
  const held = new QueryClient();
  held.setQueryData(queueKey(""), { takeable: [], inFlight: [], blocked: [], arrivals: [] });
  held.setQueryData(stagingKey(""), { stuck: [], moving: [], settled });
  held.setQueryData(followsQuery().queryKey, []);
  held.setQueryData(unidentifiedMembershipQuery().queryKey, { inLibrary: true, kind: "show" });
  held.setQueryData(membershipByRefQuery({ provider: "tvdb", providerId: "7" }).queryKey, { inLibrary: true, kind: "show" });
  held.setQueryData(incompleteShowsQuery.queryKey, []);
  held.setQueryData(["/api/v1/library/items", "", "all", "", false], { pages: [{ items: rows }] });
  client.value = held;
  return { held: (key: readonly unknown[]) => held.getQueryData(key as unknown[]) } as unknown as PanelCache;
}

/** The address of the one folder nothing numbers and nothing dates, and of one that says its kind and year. */
const AT = folderSubject({ title: FOLDER });
const ROW = { title: FOLDER, ids: null, kind: "show", year: 2014 };

/** Every act target a descriptor carries. */
function targets(panel: PanelDescriptor | null | undefined): Record<string, string>[] {
  const found: Record<string, string>[] = [];
  const walk = (node: unknown): void => {
    if (Array.isArray(node)) node.forEach(walk);
    else if (node !== null && typeof node === "object") {
      const target = (node as { target?: Record<string, string> }).target;
      if (target !== undefined) found.push(target);
      Object.values(node).forEach(walk);
    }
  };
  walk(panel);
  return found;
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("a library folder's panel", () => {
  it("opens for the one folder the listing holds under that address", () => {
    expect(producerFor("dossier")?.(AT, cacheWith([{ title: FOLDER, ids: null }]))?.title).toBe(FOLDER);
  });

  it("resolves a staged card by its medium's id, never by a library folder of its title", () => {
    const panel = producerFor("dossier")?.(MEDIA_ID, cacheWith([{ title: FOLDER, ids: null }], [staged]));
    expect(panel?.title).toBe(FOLDER);
    // THE STAGED CARD'S OWN PANEL: its acts are offered, where a library folder's would carry none.
    expect(targets(panel).length).toBeGreaterThan(0);
  });

  it("says the ambiguity and offers nothing where two library folders cannot be told apart", () => {
    const cache = cacheWith([{ title: FOLDER, ids: null }, { title: FOLDER, ids: null }]);
    const panel = producerFor("dossier")?.(AT, cache);
    // SAID ON THE SCREEN, never a silent nothing (auditor, 2026-12-23): transient, no address, no act.
    expect(panel?.address).toBeUndefined();
    expect(targets(panel)).toEqual([]);
    expect(panel?.blocs).toEqual([{ type: "note", text: i18next.t("panels.follow.folderAmbiguous") }]);
  });

  it("offers no primary act where the folder's title is an incomplete show's", () => {
    const cache = cacheWith([{ title: FOLDER, ids: null }]);
    (client.value as QueryClient).setQueryData(incompleteShowsQuery.queryKey, [{ title: FOLDER, owned: 3, aired: 8 }]);
    expect(targets(producerFor("dossier")?.(AT, cache))).toEqual([]);
  });

  it("reads no identity of the folder's title off an identified item that shares it", () => {
    const cache = cacheWith([
      { title: FOLDER, ids: null },
      { title: FOLDER, ids: { tvdb: "9" }, kind: "show", poster: "identified.jpg" } as never,
    ]);
    const panel = producerFor("dossier")?.(AT, cache);
    expect(panel?.title).toBe(FOLDER);
    // NO SHEET STATE: the folder wears its folder, never the identified item's poster, and offers no act.
    expect(panel?.poster?.source ?? null).toBeNull();
    expect(panel?.poster?.folder).toBe(i18next.t("surfaces.card.folder"));
    expect(targets(panel)).toEqual([]);
  });

  it("offers no act, each being addressed by the title alone", () => {
    expect(targets(producerFor("dossier")?.(AT, cacheWith([{ title: FOLDER, ids: null }])))).toEqual([]);
  });

  // THE AUDITOR'S ROUND 2 ON torrent-mate#1416, point 5: the panel shows what its own row serves, never what a
  // follow or an incomplete show of the same title says.
  it("shows no follow status and no fraction where a followed, incomplete show shares the folder's title", () => {
    const cache = cacheWith([ROW as never]);
    const held = client.value as QueryClient;
    held.setQueryData(followsQuery().queryKey,
      [{ title: FOLDER, kind: "show", status: "pending", year: 2020, ids: { tvdb: 9 }, poster: null }]);
    held.setQueryData(incompleteShowsQuery.queryKey, [{ title: FOLDER, owned: 3, aired: 8 }]);
    const panel = producerFor("dossier")?.(folderSubject(ROW), cache);
    expect(panel?.title).toBe(FOLDER);
    expect(panel?.puce ?? null).toBeNull();
    // ITS ROW'S YEAR AND KIND, and nothing after them: no « 3/8 », no follow's year.
    expect(panel?.meta).toBe(`2014 · ${i18next.t("panels.follow.series")}`);
  });

  it("opens with no membership read of its title: the row it was drawn from is what it says", () => {
    const cache = cacheWith([ROW as never]);
    (client.value as QueryClient).removeQueries({ queryKey: unidentifiedMembershipQuery().queryKey });
    expect(producerFor("dossier")?.(folderSubject(ROW), cache)?.title).toBe(FOLDER);
  });

  it("is not held for a cold reopen by its title", () => {
    expect(holderFor("dossier")?.(AT, cacheWith([{ title: FOLDER, ids: null }]))).toBe(false);
  });
});
