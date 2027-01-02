// « Votre session » says how long it lasts to everybody, and where it lives and how it travels to who reads advanced
// information: « Transport : chiffré » told nobody of the home anything.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { rightsOf } from "../../lib/rights";

const account = vi.hoisted(() => ({ rights: [] as string[] }));

vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useAccount: () => ({ data: { name: "Someone", email: "someone@example.invalid", role: "member", signInKind: "plex" } }),
  useRights: () => ({ ...rightsOf(undefined), known: true, holds: (right: string) => account.rights.includes(right) }),
}));
for (const section of ["notifications-section", "install-section", "language-section", "sessions-section"]) vi.doMock(`./${section}`, () => ({
  NotificationsSection: () => null, InstallSection: () => null, LanguageSection: () => null, SessionsSection: () => null,
  useSessionsRead: () => true,
}));
vi.mock("../../lib/acts-in-flight", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/acts-in-flight")>()), useFlights: () => new Set(),
}));

const { AccountPage } = await import("./page");

/** The labels of the page's session this account reads, of the three. */
function said(rights: string[]): string[] {
  account.rights = rights;
  void i18next.changeLanguage("fr");
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(AccountPage)));
  return ["duration", "transport", "where"].filter((key) => html.includes(`>${i18next.t(`screens.accountPage.${key}`)}<`));
}

describe("the session of a profile", () => {
  it("says its duration alone to who reads no advanced information", () => {
    expect(said(["library.read"])).toEqual(["duration"]);
  });

  it("says the three lines to who does", () => {
    expect(said(["library.read", "library.details"])).toEqual(["duration", "transport", "where"]);
  });
});
