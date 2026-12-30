// « À regarder » draws one row for each thing the badge counts, with the words of the row it stands for.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { installSharedQueryClient, sharedQueryClient } from "../../lib/query-client";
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
    // THE TITLES NO ID NAMES are listed by the library, never by the figure that counts them.
    expect(html).toContain('data-page="lib"');
    for (const section of ["services", "disks", "dependencies"]) expect(html).toContain(`data-system-section="${section}"`);
  });

  it("counts what a crash left once it is counted, and nothing while the count runs", () => {
    const locks = FINE["/api/v1/maintenance/locks"];
    const swept = (sweep: object) => ({ ...FINE, "/api/v1/maintenance/locks": { ...locks, sweep } });
    // JUST AFTER A RESTART nobody knows yet: a « 1 » led to a page with nothing to do.
    expect(drawn(swept({ status: "pending", ageS: null, orphans: [] }))).toBe("");
    expect(systemBadge()).toBe(0);
    expect(drawn(swept({ status: "ready", ageS: 1, orphans: [{}] }))).toContain(i18next.t("screens.system.tmpOrphans"));
    expect(systemBadge()).toBe(1);
  });

  it.each(Object.keys(FINE))("counts nothing for %s before it answers, and one once it cannot be read", async (address) => {
    const others = Object.fromEntries(Object.entries(FINE).filter(([one]) => one !== address));
    expect(drawn(others)).toBe("");
    expect(systemBadge()).toBe(0);
    await sharedQueryClient?.fetchQuery({
      queryKey: [address], queryFn: () => Promise.reject(new Error("unread")), retry: false,
    }).catch(() => undefined);
    expect(systemBadge()).toBe(1);
  });

  // EVERY STATE THE CONTRACT GIVES A DISK, and whether somebody has something to do about it.
  it.each([
    ["room", 0], // it takes media
    ["nearly_full", 1], // the engine files nothing more on it: room is to be made
    ["offline", 1], // nothing of it can be read nor filed: it is to be plugged back; mounted again, it leaves
  ] as const)("counts a disk that is %s as %i", (state, count) => {
    const html = drawn({ ...FINE, "/api/v1/maintenance/disks": [{ id: "medias1", state, freeBytes: null, totalBytes: null, floorBytes: 1 }] });
    expect(systemBadge()).toBe(count);
    expect(html.includes('data-system-section="disks"')).toBe(count === 1);
  });

  // EVERY STATE THE CONTRACT GIVES A FIGURE OF THE INDEX, and whether somebody has something to do about it.
  it.each([
    ["last_scan", "succeeded", null, 0],
    ["last_scan", null, null, 0], // it runs, within its hour: a restart's own scan is here
    ["last_scan", "late", null, 1], // past its hour, or cut short: nothing ends it but a look at it, or another scan
    ["last_scan", "failed", null, 1], // the index is what it was before it: its cause is to be read
    ["last_scan", "frozen", null, 1], // the guard waits for a person to check the disk and confirm
    ["nfo", "none", 0, 0],
    ["nfo", "to_clean", 2, 1],
    ["unidentified", "to_clean", 4, 1],
    ["repair_queue", "to_clean", 1, 1], // no scheduled job empties it
    ["outbox", null, 3, 0], // the index's next write propagates them by itself
    ["soft_deleted", null, 5, 0], // a figure: no act takes them out
    ["without_french", null, 5, 0], // a figure, too
    ["items", null, 9, 0],
  ] as const)("counts the index's %s, state %s, as it asks for somebody", (id, state, figure, count) => {
    const html = drawn({ ...FINE, "/api/v1/maintenance/index-health": [{ id, state, count: figure, parts: null, at: null, mode: null }] });
    expect(systemBadge()).toBe(count);
    expect(html.includes(id === "unidentified" ? 'data-page="lib"' : 'data-system-section="index"')).toBe(count === 1);
  });

  it("counts nothing for a component whose state is not known yet", () => {
    drawn({ ...FINE, "/api/v1/system/services": [{ id: "web", state: "unknown", since: null, checkedAt: null }] });
    expect(systemBadge()).toBe(0);
  });
});
