// A creation left by « Retour » and come back to: what was typed is found again, the password never.
//
// PLAYED ON DEV, 2026-12-26: « Retour » dropped the whole form without a word. The ladder steps off the screen before it
// asks, so the form is drawn anew from its draft; the password is no part of it, and the field says so.
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { accountsQuery } from "../../lib/account";
import { draftSteppedOff, forgetDrafts, keepDraft, sayDrawn } from "../../lib/screen-draft";

const held = vi.hoisted(() => ({ manage: true }));
vi.mock("./queries", () => ({
  useAccount: () => ({ data: { id: "a1", role: "admin" } }),
  useRights: () => ({ forbidden: [], holds: () => held.manage }),
}));
vi.mock("./roster-panels", () => ({ withinReach: () => true }));

const { AccountCreateScreen } = await import("./account-create-screen");
const { RoleCreateScreen } = await import("./role-create-screen");
// THE FORM'S OWN SOURCE: what it may put in the draft is written in one type.
const SOURCE = Object.values(import.meta.glob<string>("./account-create-screen.tsx", { query: "?raw", import: "default", eager: true }))[0];

/** The markup of a creation page. */
function drawn(screen: () => ReactElement): string {
  const client = new QueryClient();
  client.setQueryData(accountsQuery.queryKey, { accounts: [], roles: [{ id: "household", name: "Household", rights: [] }] } as never);
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(screen))).replaceAll("&#x27;", "'");
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  forgetDrafts();
  held.manage = true;
});

describe("a creation half filled, come back to", () => {
  it("finds the account's fields again, without the password, and says it is to be typed again", () => {
    const again = i18next.t("screens.accounts.accountCreate.passwordAgain");
    expect(drawn(AccountCreateScreen)).not.toContain(again);

    keepDraft("/accounts/new", { name: "Nina", email: "nina@example.invalid", role: "household", passwordTyped: true, touched: ["name"] });
    const html = drawn(AccountCreateScreen);

    expect(html).toContain('value="Nina"');
    expect(html).toContain('value="nina@example.invalid"');
    expect(html).toMatch(/type="password"[^>]*value=""|value=""[^>]*type="password"/);
    expect(html).toContain(again);
  });

  it("finds the role's name and rights again", () => {
    keepDraft("/accounts/roles/new", { name: "Amis", touched: true, chosen: ["library.read"] });
    const html = drawn(RoleCreateScreen);
    expect(html).toContain('value="Amis"');
    expect(html.match(/aria-checked="true"/g)).toHaveLength(1);
  });

  it("holds no field for a password in the draft: only that one was typed", () => {
    const type = SOURCE.slice(SOURCE.indexOf("type Draft = {"), SOURCE.indexOf("const EMPTY"));
    expect(type).toContain("passwordTyped: boolean");
    expect(type).not.toMatch(/\bpassword\b/);
  });

  it("draws no form once the account is no longer read: what held the password is unmounted", () => {
    held.manage = false;
    expect(drawn(AccountCreateScreen)).not.toContain("creation/form");
  });

  it("is gone with a sign-out", () => {
    keepDraft("/accounts/new", { name: "Nina" });
    sayDrawn("/accounts/new", { nameKey: "screens.accounts.accountCreate.title", waiting: 1 });
    forgetDrafts();
    expect(draftSteppedOff("/accounts/new", "/accounts")).toBeNull();
    expect(drawn(AccountCreateScreen)).not.toContain("Nina");
  });
});
