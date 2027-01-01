// A typed `?panel=follow:` reopens by the follow's key, never by a title (served-state P2, DESIGN § 3.2).
//
// WHAT MAKES THIS NON-VACUOUS. The address is read by the boot's own door, `reopenAddressedPanel`, over a
// cache where the title « Chernobyl » is both followed and held by the library — what made a title
// reopen before. `follow:Chernobyl` must still be refused (no compatibility, by ruling), and
// `follow:tvdb:2`, the key the served follow carries, must open that follow's panel.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import { holderFor } from "../ui/panel/contract";
import i18next from "../lib/unit-words";

const client = vi.hoisted(() => ({ value: undefined as unknown }));
const produced = vi.hoisted(() => ({ calls: [] as [string, string][] }));
const shown = vi.hoisted(() => ({ messages: [] as string[] }));

vi.stubGlobal("location", { pathname: "/", search: "" });
vi.mock("../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/query-client")>()),
  get sharedQueryClient() {
    return client.value;
  },
}));
vi.mock("../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  redraw: () => undefined,
  toast: { show: (said: { message: string }) => void shown.messages.push(said.message) },
  followedTitles: () => ["Chernobyl"],
  // THE PANEL DOOR THE HOST PUBLISHES: it asks the feature's own holder over the cache.
  panel: {
    isOpen: () => false,
    produce: (kind: string, subject: string) => void produced.calls.push([kind, subject]),
    openOnCurrentEntry: (open: () => void) => open(),
    holds: (kind: string, subject: string) =>
      holderFor(kind)?.(subject, { held: (key) => (client.value as QueryClient).getQueryData(key as unknown[]) }) ?? false,
  },
}));
vi.mock("../lib/store-access", () => ({
  store: { read: () => ({ state: { scen: "" } }) },
}));
vi.mock("./page-switch", () => ({ walk: () => undefined }));

const { followsQuery } = await import("../features/acquisition/queries");
const { unidentifiedMembershipQuery } = await import("../lib/membership");
const { queueKey, stagingKey } = await import("../lib/queue");
const { incompleteShowsQuery } = await import("../features/acquisition/queries");
await import("../features/acquisition/panel-follow");
await import("../features/trackers/panel-tracker");
const { TRACKERS_KEY } = await import("../lib/query-keys");
const { reopenAddressedPanel } = await import("./addressed-panels");

const flying = {
  title: "Chernobyl", kind: "show", ids: { tvdb: 2 }, poster: null, season: 1, episode: 3,
  journeyId: "tunnel-flying", acquisitionId: "wanted-flying", mediaId: null,
  ladder: [{ rung: "downloading", state: "current", reason: null, at: 1 }],
};
const staged = {
  title: "Staged", kind: "movie", ids: { tmdb: 5 }, poster: null, season: null, episode: null,
  journeyId: "tunnel-staged", acquisitionId: null, mediaId: "0123456789abcdef",
  ladder: [{ rung: "sorted", state: "current", reason: null, at: 1 }],
};

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  const held = new QueryClient();
  held.setQueryData(followsQuery().queryKey, [
    { title: "Chernobyl", kind: "show", status: "pending", year: 2019, ids: { tvdb: 2 }, poster: null },
  ]);
  held.setQueryData(unidentifiedMembershipQuery().queryKey, { inLibrary: true, kind: "show" });
  // A CARD IN FLIGHT (both ids served) AND A STAGED FOLDER (its medium's id): what the card kinds resolve against.
  held.setQueryData(queueKey(""), { takeable: [], inFlight: [flying], blocked: [], arrivals: [] });
  held.setQueryData(stagingKey(""), { stuck: [], moving: [], settled: [staged] });
  held.setQueryData(incompleteShowsQuery.queryKey, []);
  held.setQueryData(unidentifiedMembershipQuery().queryKey, { inLibrary: false, kind: "movie" });
  client.value = held;
  produced.calls = [];
  shown.messages = [];
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
});

describe("a follow named in a typed address", () => {
  it("is refused by its title, though that title is followed and held", () => {
    expect(reopenAddressedPanel("?panel=follow:Chernobyl", true)).toBe(false);
    expect(produced.calls).toEqual([]);
  });

  it("opens by the key its served follow carries", () => {
    expect(reopenAddressedPanel("?panel=follow:tvdb:2", true)).toBe(true);
    expect(produced.calls).toEqual([["follow", "tvdb:2"]]);
  });
});

describe("a card named in a typed address", () => {
  it.each([
    ["journey", "tunnel-flying"],
    ["acquisition", "wanted-flying"],
    ["dossier", "0123456789abcdef"],
  ])("opens `%s:` by the id its card serves", (kind, id) => {
    expect(reopenAddressedPanel(`?panel=${kind}:${id}`, true)).toBe(true);
    expect(produced.calls).toEqual([[kind, id]]);
  });

  it.each([
    ["journey", "tunnel-gone"],
    ["acquisition", "wanted-gone"],
    ["dossier", "fedcba9876543210"],
  ])("refuses `%s:` by an id no card serves", (kind, id) => {
    expect(reopenAddressedPanel(`?panel=${kind}:${id}`, true)).toBe(false);
    expect(produced.calls).toEqual([]);
  });
});

// Preprod reading, 2026-12-27: a reload brought a torrent's panel back, never a tracker's, which had no address.
describe("a tracker named in an address", () => {
  beforeEach(() => void (client.value as QueryClient).setQueryData(TRACKERS_KEY, [{ name: "quietshelf.example" }]));

  it("opens by the name the roster serves", () => {
    expect(reopenAddressedPanel("?panel=tracker:quietshelf.example", true)).toBe(true);
    expect(produced.calls).toEqual([["tracker", "quietshelf.example"]]);
  });

  it("is refused under a name no tracker has", () => {
    expect(reopenAddressedPanel("?panel=tracker:nobody", true)).toBe(false);
    expect(produced.calls).toEqual([]);
  });
});

describe("a medium's address refused cold", () => {
  it.each([
    "?panel=dossier:BoJack Horseman",
    "?panel=media:Chernobyl",
    "?panel=follow:Chernobyl",
  ])("is said on the screen, never a console warning alone: %s", (search) => {
    expect(reopenAddressedPanel(search, true)).toBe(false);
    expect(shown.messages).toEqual([i18next.t("navigation.panelNotReopened")]);
    expect(shown.messages[0]).not.toBe("navigation.panelNotReopened");
  });

  it("says nothing of a panel that is not a medium's", () => {
    expect(reopenAddressedPanel("?panel=torrent:nothing", true)).toBe(false);
    expect(shown.messages).toEqual([]);
  });
});
