// A screen the account does not open answers as an address nobody serves, and names nothing of what it is.
//
// WHAT MAKES THIS NON-VACUOUS. It drew « Comptes — réservé. Ce compte n'a pas le droit de gérer les comptes. Par défaut,
// seul le rôle Admin le détient. »: a member read there what the menu had stopped showing (operator, 2026-12-30).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../i18n";

const account = vi.hoisted(() => ({ held: [] as string[], known: true }));
vi.mock("../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/account")>()),
  useRights: () => ({
    known: account.known, forbidden: [],
    holds: (right: string) => account.held.includes(right),
    holdsAny: (rights: readonly string[]) => rights.some((right) => account.held.includes(right)),
  }),
}));
vi.mock("../lib/store-access", () => ({ useUiState: () => ({ page: "accounts" }), useStoreContent: () => 0 }));
// THE NAVIGATION TABLE LOADS EVERY PAGE, and one of them wires a `resize` listener as it loads.
vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined });
});
vi.stubGlobal("location", { pathname: "/accounts/new" });

const { gatedScreen } = await import("./screen-gate");
const Gated = gatedScreen(() => "accounts", () => createElement("form", { "data-part": "creation/form" }));
const drawn = () => renderToStaticMarkup(createElement(Gated));

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  Object.assign(account, { held: ["library.read"], known: true });
});

describe("a screen the account does not open", () => {
  it("answers as an address nobody serves, with a page to go to", () => {
    const html = drawn();
    expect(html).toContain(i18next.t("screens.notFound.title"));
    expect(html).toContain("<code>/accounts/new</code>");
    expect(html).toContain('data-go="lib"');
    expect(html).not.toMatch(/réservé|Admin|data-right/i); // french-ok: words no longer drawn
    // WHAT HELD A PASSWORD GOES WITH THE RIGHT.
    expect(html).not.toContain("creation/form");
  });

  it("draws nothing before the account is read, and the screen once the right is held", () => {
    account.known = false;
    expect(drawn()).toBe("");
    Object.assign(account, { held: ["accounts.manage"], known: true });
    expect(drawn()).toContain("creation/form");
  });
});
