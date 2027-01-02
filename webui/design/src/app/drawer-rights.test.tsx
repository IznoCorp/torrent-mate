// The menu draws what the account may open, and nothing else: no entry marked « Réservé », no lock.
//
// THE OPERATOR, 2026-12-30: « Quelqu'un qui n'a pas le droit de faire quelque chose doit pas le voir. » Every page
// but Acquisition and Médiathèque stood in everybody's menu, marked: a member read there that Trackers, Système,
// Réglages and Comptes exist.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../i18n";

const account = vi.hoisted(() => ({ known: true, held: [] as string[], remoteOn: false, everReady: false }));
vi.mock("../lib/remote-offered", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/remote-offered")>()),
  remoteEverReady: () => account.everReady,
}));

vi.mock("../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/account")>()),
  useRights: () => ({
    known: account.known, remoteOn: account.remoteOn, forbidden: [],
    holds: (right: string) => account.held.includes(right),
    holdsAny: (rights: readonly string[]) => rights.some((right) => account.held.includes(right)),
  }),
}));
const content = { state: { drawerOpen: true, page: "lib" }, version: 0 };
vi.mock("../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/store-access")>()),
  useStoreContent: (read: (held: typeof content) => unknown) => read(content),
  useUiState: () => content.state,
  store: { read: () => content },
}));
vi.mock("../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/query-client")>()),
  useServerStateVersion: () => 0,
}));
// THE NAVIGATION TABLE LOADS EVERY PAGE, and one of them wires a `resize` listener as it loads.
vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined });
});

/**
 * The menu, as the account sees it.
 *
 * @param held The rights it holds.
 * @param known Whether its rights were read.
 * @returns Its entries, in order, its headings and its whole markup.
 */
async function menu(held: string[], known = true) {
  account.held = held;
  account.known = known;
  const { NavigationDrawer } = await import("./drawer");
  const html = renderToStaticMarkup(createElement(NavigationDrawer));
  // « Système » is an appearance's name too, below the navigation.
  const navigation = html.slice(html.indexOf("<nav"), html.indexOf("</nav>"));
  const said = (key: string) => navigation.includes(`>${i18next.t(`navigation.groups.${key}`)}<`);
  return {
    entries: [...html.matchAll(/data-navgo="([^"]+)"/g)].map((one) => one[1]),
    headings: ["supervision", "system", "configuration"].filter(said),
    html, navigation,
  };
}

const MEMBER = ["library.read", "acquisition.request"];
const EVERY = [...MEMBER, "acquisition.see.others", "trackers.view", "playback.view", "system.view", "configuration.view", "accounts.manage"];

describe("the menu of an account", () => {
  beforeEach(async () => {
    await i18next.changeLanguage("fr");
    account.remoteOn = false;
    account.everReady = true;
  });

  it("draws no « Lecture » for the household while the remote is off, and Trackers stays last", async () => {
    const { entries } = await menu([...MEMBER, "playback.command", "trackers.view"]);
    expect(entries).toEqual(["acq", "lib", "discover", "trackers"]);
  });

  it("draws it once the remote is on", async () => {
    account.remoteOn = true;
    const { entries } = await menu([...MEMBER, "playback.command"]);
    expect(entries).toEqual(["acq", "lib", "play", "discover"]);
  });

  it("draws none for the remote's right alone until a television was ready", async () => {
    account.remoteOn = true;
    account.everReady = false;
    const { entries } = await menu([...MEMBER, "playback.command"]);
    expect(entries).toEqual(["acq", "lib", "discover"]);
  });

  it("draws none for an account with neither right, the remote on", async () => {
    account.remoteOn = true;
    const { entries } = await menu([...MEMBER, "trackers.view"]);
    expect(entries).toEqual(["acq", "lib", "discover", "trackers"]);
  });

  it("holds every page for who may open them all", async () => {
    const { entries, headings } = await menu(EVERY);
    // « LECTURE » TOOK TRACKERS' PLACE, and Trackers stands last (the operator, 2027-01-01).
    expect(entries).toEqual(["acq", "lib", "play", "discover", "trackers", "sys", "maint", "cfg", "accounts"]);
    expect(headings).toEqual(["supervision", "system", "configuration"]);
  });

  it("puts « Lecture » in the bar and leaves Trackers to the menu", async () => {
    const { NAVIGATION } = await import("./navigation");
    expect(NAVIGATION.filter((row) => row.inBar).map((row) => row.id)).toEqual(["acq", "lib", "play", "discover"]);
  });

  it("holds a member's pages alone, with no heading over nothing and no word of the others", async () => {
    const { entries, headings, html, navigation } = await menu(MEMBER);
    expect(entries).toEqual(["acq", "lib", "discover"]);
    // ONE GROUP NEEDS NO NAME (the operator's rulings, 2027-01-02): « SUPERVISION » stood over a guest's one line.
    expect(headings).toEqual([]);
    for (const page of ["trackers", "sys", "maint", "cfg", "accounts"])
      expect(navigation).not.toContain(`>${i18next.t(`navigation.pages.${page}`)}<`);
    expect(html).not.toMatch(/réservé/i); // french-ok: the word the menu no longer says
  });

  it("holds the library alone for a reader", async () => {
    expect((await menu(["library.read"])).entries).toEqual(["lib"]);
  });

  it("says what is deployed to who reads advanced information alone", async () => {
    expect((await menu([...EVERY, "library.details"])).html).toContain('data-part="shell/served-identity"');
    expect((await menu(EVERY)).html).not.toContain("shell/served-identity");
  });

  it("shows nothing before the rights are read: an entry taken away afterwards would have been seen", async () => {
    expect((await menu([], false)).entries).toEqual([]);
  });
});
