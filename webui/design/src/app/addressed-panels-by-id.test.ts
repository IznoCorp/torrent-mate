// A typed `?panel=follow:` reopens by the follow's key, never by a title (served-state P2, DESIGN § 3.2).
//
// WHAT MAKES THIS NON-VACUOUS. The address is read by the boot's own door, `reopenAddressedPanel`, over a
// cache where the title « Chernobyl » is both followed and held by the library — what made a title
// reopen before. `follow:Chernobyl` must still be refused (no compatibility, by ruling), and
// `follow:tvdb:2`, the key the served follow carries, must open that follow's panel.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import { holderFor } from "../ui/panel/contract";

const client = vi.hoisted(() => ({ value: undefined as unknown }));
const produced = vi.hoisted(() => ({ calls: [] as [string, string][] }));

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
const { membershipQuery } = await import("../lib/membership");
await import("../features/acquisition/panel-follow");
const { reopenAddressedPanel } = await import("./addressed-panels");

beforeEach(() => {
  const held = new QueryClient();
  held.setQueryData(followsQuery().queryKey, [
    { title: "Chernobyl", kind: "show", status: "pending", year: 2019, ids: { tvdb: 2 }, poster: null },
  ]);
  held.setQueryData(membershipQuery("Chernobyl").queryKey, { inLibrary: true, kind: "show" });
  client.value = held;
  produced.calls = [];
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
