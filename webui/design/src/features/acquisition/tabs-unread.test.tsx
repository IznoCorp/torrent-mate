// A tab whose read has not answered draws its loading face, never the sentence of an empty answer.
//
// WHAT MAKES THIS NON-VACUOUS. The phase is « ready » from arrival, so each tab went straight to its body with a
// read still out: the to-handle tab said nothing was blocked and counted 0, whatever was blocked (journeys of
// 2026-12-25, a cold address). Every read below is pending; the empty sentences are read from the catalogue.
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

/** A read still out, as the query hooks report it. */
const pending = { isError: false, isPending: true, isFetching: true, isPlaceholderData: false, data: undefined, error: null, refetch: vi.fn() };

vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useQuery: () => pending,
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  useServerStateVersion: () => 0,
}));
vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined });
});
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
}));

/** The markup of an element. */
function drawn(element: ReactElement): string {
  void i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, element));
}

describe("an Acquisition tab whose read has not answered", () => {
  it.each([
    ["TodoTab", () => import("./todo-tab").then((m) => m.TodoTab), "screens.acquisition.todoEmptyTitle"],
    ["NowTab", () => import("./now-tab").then((m) => m.NowTab), "screens.acquisition.nowEmpty"],
    ["FollowsTab", () => import("./follows-tab").then((m) => m.FollowsTab), "screens.acquisition.emptyNoFollows"],
  ])("%s draws no empty state", async (_name, load, emptyKey) => {
    const html = drawn(createElement(await load()));
    expect(html).not.toContain('data-part="empty-state"');
    expect(html.replaceAll("&#x27;", "'")).not.toContain(i18next.t(emptyKey));
  });
});
