// While the account is read, the frame stands: the tab bar holds its places, never a page with nothing under its header.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";

vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined });
});
vi.mock("../lib/store-access", () => ({
  store: { read: () => ({ state: {} }), touch: () => undefined, write: () => undefined },
  useUiState: () => ({ page: "acq" }),
  useStoreContent: () => 0,
}));
vi.mock("../lib/query-client", async (original) => ({
  ...(await original<typeof import("../lib/query-client")>()),
  useServerStateVersion: () => 0,
}));

const { TabBar } = await import("./tab-bar");

describe("the tab bar on a slow opening", () => {
  it("stands, busy, before the account has answered", () => {
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(TabBar)));
    expect(html).not.toContain("data-empty");
    expect(html).toContain('aria-busy="true"');
    expect(html).toContain('data-part="shell/tab-opening"');
  });
});
