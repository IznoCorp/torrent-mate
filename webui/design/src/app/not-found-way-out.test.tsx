// The not-found page names the address that was asked and leads to a page the account opens.
//
// WHAT MAKES THIS NON-VACUOUS. A page absent for an account is drawn as not found with no address recorded: the
// page printed the placeholder « /inconnu » for `/acquisition`, and its one button led to Acquisition — the page
// just refused (journeys of 2026-12-25, an account without the acquisition rights).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import i18next from "../i18n";

const account = vi.hoisted(() => ({ held: ["library.read"] as string[], notFound: "", page: "404" }));
vi.mock("../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/account")>()),
  useRights: () => ({
    known: true, forbidden: [],
    holds: (right: string) => account.held.includes(right),
    holdsAny: (rights: readonly string[]) => rights.some((right) => account.held.includes(right)),
  }),
}));
vi.mock("../lib/store-access", () => ({ useUiState: () => ({ notFound: account.notFound, page: account.page }), useStoreContent: () => 0 }));
// THE NAVIGATION TABLE LOADS EVERY PAGE, and one of them wires a `resize` listener as it loads.
vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined });
});

/** The page's markup. */
async function page(): Promise<string> {
  await i18next.changeLanguage("fr");
  const { NotFoundPage } = await import("./not-found");
  return renderToStaticMarkup(createElement(NotFoundPage));
}

afterEach(() => {
  vi.stubGlobal("location", undefined);
  account.held = ["library.read"];
  account.notFound = "";
  account.page = "404";
});

describe("the not-found page drawn for a page the account does not have", () => {
  it("prints the address in the bar, not the placeholder", async () => {
    vi.stubGlobal("location", { pathname: "/acquisition" });
    const html = await page();
    expect(html).toContain("<code>/acquisition</code>");
    expect(html).not.toContain(i18next.t("screens.notFound.bodyFallback"));
  });

  it("prints the address recorded at arrival when there is one", async () => {
    vi.stubGlobal("location", { pathname: "/" });
    account.notFound = "/nowhere?x=1";
    expect(await page()).toContain("<code>/nowhere?x=1</code>");
  });

  it("prints the address in the bar over one an earlier dead link recorded", async () => {
    vi.stubGlobal("location", { pathname: "/trackers" });
    Object.assign(account, { notFound: "/nowhere", page: "trackers" });
    expect(await page()).toContain("<code>/trackers</code>");
  });

  it("leads to the library for an account that only reads it, never to Acquisition", async () => {
    vi.stubGlobal("location", { pathname: "/acquisition" });
    const html = await page();
    expect(html).toContain('data-go="lib"');
    expect(html).not.toContain('data-go="acq"');
  });

  it("leads to Acquisition for an account that opens it", async () => {
    vi.stubGlobal("location", { pathname: "/nowhere" });
    account.held = ["acquisition.request", "library.read"];
    expect(await page()).toContain('data-go="acq"');
  });
});
