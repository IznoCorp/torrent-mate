// A panel's own address reopens it: what its descriptor writes in the query is what a reload reads back.
//
// WHAT MAKES THIS NON-VACUOUS. Each panel is produced as a TAP produces it, over reads the layer answers; the
// address it writes is taken off the store and handed, over a COLD cache, to the boot's own door. The real panel
// host is installed and no producer is stubbed, so a kind the addressed table does not carry, or a subject made
// of a title, opens nothing — which is what `reassign:` and a library card's `media:` did (2026-12-26).
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { QueryClient } from "@tanstack/react-query";
import i18next from "../lib/unit-words";

const client = vi.hoisted(() => ({ value: undefined as unknown }));
const shown = vi.hoisted(() => ({ messages: [] as string[] }));
const rights = vi.hoisted(() => ({ reassign: true }));

vi.stubGlobal("location", { pathname: "/acquisition", search: "" });
vi.stubGlobal("window", {
  location: { pathname: "/acquisition", search: "" },
  history: { state: null, length: 1, pushState: () => undefined, replaceState: () => undefined },
});
vi.mock("../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/query-client")>()),
  get sharedQueryClient() {
    return client.value;
  },
}));
vi.mock("../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "", page: "acquisition" } }), write: () => undefined },
}));
vi.mock("../lib/account", async (importOriginal) => {
  const holds = (right: string) => right !== "acquisition.reassign" || rights.reassign;
  return {
    ...(await importOriginal<typeof import("../lib/account")>()),
    heldRights: () => ({ known: true, id: "a", forbidden: [], holds, holdsAny: (asked: readonly string[]) => asked.some(holds) }),
  };
});
vi.mock("./artwork-arrival", () => ({ installArtworkArrival: () => undefined }));
vi.mock("./layers", () => ({ registerLayer: () => undefined, unwindLayer: () => undefined }));
vi.mock("./page-switch", () => ({ walk: { driven: false } }));

const ADMIN = { id: "admin", name: "Admin", kind: "admin", rights: [], bypassesRights: true };
const ASKER = { id: "a", name: "Asker", role: ADMIN, signInAllowed: true };
const RECEIVER = { id: "b", name: "Receiver", role: ADMIN, signInAllowed: true };
const FOLLOW = { title: "Silo", kind: "show", status: "pending", year: 2023, ids: { tvdb: 1 }, poster: null, requesters: [ASKER] };
/** Asked for once, by nobody's follow: its card alone serves it. */
const CARD = { title: "Asked once", kind: "movie", ids: { tmdb: 3 }, poster: null, season: null, episode: null,
  journeyId: null, acquisitionId: "wanted-3", mediaId: null, requesters: [ASKER],
  ladder: [{ rung: "wanted", state: "current", reason: null, at: 1 }] };
/** Held by the library, followed by nobody. */
const HELD = { title: "Held", kind: "movie", category: "movies", ids: { tmdb: 5 }, poster: null, year: 2001 };

/** The served answers, in the contract's shapes. */
function served(address: string): unknown {
  if (address.includes("/acquisition/to-handle")) return { takeable: [CARD], inFlight: [], blocked: [], arrivals: [], outages: [] };
  if (address.includes("/staging/media")) return { stuck: [], moving: [], settled: [] };
  if (address.includes("/decisions")) return { pending: [], settled: [] };
  if (address.includes("/acquisition/followed")) return [FOLLOW];
  if (address.includes("/api/v1/accounts")) return { accounts: [ASKER, RECEIVER], roles: [ADMIN] };
  if (address.includes("/library/items")) return { total: 1, matching: 1, loaded: 1, items: [HELD] };
  if (address.includes("/library/membership")) return { inLibrary: true, rows: 1, incomplete: false, ids: HELD.ids, kind: "movie" };
  if (address.includes("/media/tmdb/5")) return { title: HELD.title, kind: "movie", ids: HELD.ids, seasons: [] };
  if (address.includes("/api/v1/media/")) return null;
  return [];
}
vi.stubGlobal("fetch", async (address: string) => ({ ok: true, status: 200, json: async () => served(address) }));

const { createQueryClient } = await import("../lib/query-client");
const doors = await import("../lib/shell-doors");
const { installPanelHost } = await import("./panel-host");
await import("../features/acquisition/panel-follow");
await import("../features/acquisition/panel-journeys");
await import("../features/acquisition/reassign");
const { reopenAddressedPanel } = await import("./addressed-panels");

const state: Record<string, unknown> = { scen: "", page: "acquisition", panelOpen: false };
const store = {
  read: () => ({ state }),
  write: (written: Record<string, unknown>) => void Object.assign(state, written),
  store: { subscribe: () => () => undefined },
};

/** Lets every read the host asked for answer, and the open that waited on them run. */
async function settle(): Promise<void> {
  for (let turn = 0; turn < 20; turn += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

/** What a reload leaves: no panel open, nothing read. */
function reload(): void {
  const cold = createQueryClient();
  client.value = cold;
  installPanelHost(store as never, cold as QueryClient);
  doors.fillToastDoor({ show: (said: { message: string }) => void shown.messages.push(said.message) } as never);
  shown.messages = [];
  state.panelOpen = false;
  state.panelDescriptor = undefined;
}

/** The open panel's descriptor. */
const drawn = () => state.panelDescriptor as { address?: string; title: string } | undefined;

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  rights.reassign = true;
  reload();
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
});

describe("a panel opened by a tap, then reloaded", () => {
  it.each([
    ["a follow's reassignment", "reassign", "follow:show:tvdb:1", "Silo"],
    ["a card's reassignment", "reassign", "card:movie:tmdb:3", "Asked once"],
    ["a show's journeys", "journeys", "show:tvdb:1", "Silo"],
    ["a library medium nobody follows", "media", "movie:tmdb:5", "Held"],
  ])("reopens %s from the address it wrote", async (_, kind, subject, title) => {
    // THE LIST THE CARD WAS DRAWN FROM is held at the tap, and only then.
    (client.value as QueryClient).setQueryData(["/api/v1/library/items", "drawn"], { pages: [{ items: [HELD] }] });
    doors.panel?.produce(kind, subject);
    await settle();
    const tapped = drawn();
    expect(tapped?.title).toContain(title);

    reload();
    expect(reopenAddressedPanel("?panel=" + encodeURIComponent(tapped?.address ?? ""), false)).toBe(true);
    await settle();
    expect(state.panelOpen).toBe(true);
    expect(drawn()).toEqual(tapped);
    expect(shown.messages).toEqual([]);
  });
});

describe("a medium's address made of its title", () => {
  it("opens nothing at once and says so, held or not: a title is no id", () => {
    (client.value as QueryClient).setQueryData(["/api/v1/library/items", "drawn"], { pages: [{ items: [HELD] }] });
    // A CALLER THAT CAN WAIT is refused too: no read to come can make an id of a title.
    expect(reopenAddressedPanel("?panel=media:Held", false, true)).toBe(false);
    expect(state.panelOpen).toBe(false);
    expect(shown.messages).toEqual([i18next.t("navigation.panelNotReopened")]);
  });
});

describe("a reassignment's address that leads to nothing", () => {
  it("is said where no served acquisition carries its key", async () => {
    reopenAddressedPanel("?panel=reassign:follow:tvdb:9", false);
    await settle();
    expect(state.panelOpen).toBe(false);
    expect(shown.messages).toEqual([i18next.t("navigation.panelNotReopened")]);
  });

  it("opens nothing for an account that may move no request", async () => {
    rights.reassign = false;
    reopenAddressedPanel("?panel=reassign:follow:tvdb:1", false);
    await settle();
    expect(state.panelOpen).toBe(false);
  });
});
