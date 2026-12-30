// « À regarder » draws one row for each thing the badge counts, with the words of the row it stands for.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { installSharedQueryClient } from "../../lib/query-client";
import { AttentionBlock } from "./attention";
import { systemBadge } from "./badge";

vi.mock("../../lib/query-client", async (importOriginal) => {
  const real = await importOriginal<typeof import("../../lib/query-client")>();
  // THE CACHE IS A LIVE BINDING: a spread would keep what it held at import, nothing.
  return { ...real, get sharedQueryClient() { return real.sharedQueryClient; }, useServerStateVersion: () => 0 };
});
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({}), useStoreContent: () => 0, store: { read: () => ({ state: {} }) },
}));

const FINE = {
  "/api/v1/maintenance/locks": { pipelineLock: { held: false, stale: false }, sentinels: {}, sweep: { status: "ready", ageS: 1, orphans: [] } },
  "/api/v1/system/services": [{ id: "web", state: "reachable", since: 0, checkedAt: 0 }],
  "/api/v1/maintenance/disks": [{ id: "medias1", state: "room", freeBytes: 9, totalBytes: 10, floorBytes: 1 }],
  "/api/v1/maintenance/index-health": [{ id: "nfo", count: 0, state: "none", parts: null, at: null, mode: null }],
  "/api/v1/system/dependencies": [{ id: "plex", state: "reachable", since: 0, checkedAt: 0, withoutSection: [] }],
};
const WRONG = {
  "/api/v1/maintenance/locks": { pipelineLock: { held: true, stale: true }, sentinels: {}, sweep: { status: "ready", ageS: 1, orphans: [{}, {}] } },
  "/api/v1/system/services": [{ id: "autodeploy", state: "offline", since: 0, checkedAt: 0 }],
  "/api/v1/maintenance/disks": [{ id: "medias1", state: "nearly_full", freeBytes: 1, totalBytes: 10, floorBytes: 2 }],
  "/api/v1/maintenance/index-health": [{ id: "unidentified", count: 3, state: "to_clean", parts: null, at: null, mode: null }],
  "/api/v1/system/dependencies": [{ id: "plex", state: "offline", since: 0, checkedAt: 0, withoutSection: [{ category: "anime", folder: "/x" }] }],
};

/** The block drawn over these answers. */
function drawn(answers: Record<string, unknown>): string {
  const client = new QueryClient();
  installSharedQueryClient(client);
  for (const [address, answer] of Object.entries(answers)) client.setQueryData([address], answer);
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(AttentionBlock)));
}

beforeEach(async () => { await i18next.changeLanguage("fr"); });

describe("the first block of Système", () => {
  it("is not drawn where nothing is wrong", () => {
    expect(drawn(FINE)).toBe("");
    expect(systemBadge()).toBe(0);
  });

  it("holds as many rows as the badge counts, each leading to its place", () => {
    const html = drawn(WRONG);
    expect(systemBadge()).toBe(7);
    expect(html.match(/<li/g)).toHaveLength(7);
    expect(html).toContain(i18next.t("screens.system.attention"));
    expect(html.match(/data-page="maint"/g)).toHaveLength(2);
    for (const section of ["services", "disks", "index", "dependencies"]) expect(html).toContain(`data-system-section="${section}"`);
  });

  it("says a count still running as such, never « none »", () => {
    const pending = { ...FINE, "/api/v1/maintenance/locks": { ...FINE["/api/v1/maintenance/locks"], sweep: { status: "pending", ageS: null, orphans: [] } } };
    const html = drawn(pending);
    expect(systemBadge()).toBe(1);
    expect(html).toContain(i18next.t("screens.system.orphansCounting"));
    expect(html).not.toContain(i18next.t("screens.system.orphansNone"));
  });
});
