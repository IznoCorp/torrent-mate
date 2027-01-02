// Système is an index, like a phone's settings: one line a section, each with what the badge counts there, and a
// section's own page at its own address.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { addressOf, destinationOf } from "../../lib/addresses";
import { installSharedQueryClient } from "../../lib/query-client";
import { systemBadge } from "./badge";
import { SystemPage } from "./page";

const seen = vi.hoisted(() => ({ section: "", held: new Set<string>() }));
vi.mock("../../lib/query-client", async (importOriginal) => {
  const real = await importOriginal<typeof import("../../lib/query-client")>();
  return { ...real, get sharedQueryClient() { return real.sharedQueryClient; }, useServerStateVersion: () => 0 };
});
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", sysSection: seen.section }), useStoreContent: () => 0,
  store: { read: () => ({ state: {} }) },
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: (right: string) => seen.held.has(right), holdsAny: () => true }),
}));

const ANSWERS = {
  "/api/v1/maintenance/locks": { pipelineLock: { held: true, stale: true }, sentinels: {}, sweep: { status: "ready", ageS: 1, orphans: [] } },
  "/api/v1/system/services": [{ id: "autodeploy", state: "offline", since: 0, checkedAt: 0 }],
  "/api/v1/maintenance/disks": [{ id: "medias1", state: "nearly_full", freeBytes: 1, totalBytes: 10, floorBytes: 2 }],
  "/api/v1/maintenance/index-health": [{ id: "unidentified", count: 3, state: "to_clean", parts: null, at: null, mode: null }],
  "/api/v1/system/dependencies": [],
};

/** The page drawn over the answers above, save those still on their way. */
function drawn(awaited: readonly string[] = []): string {
  const client = new QueryClient();
  installSharedQueryClient(client);
  for (const [address, answer] of Object.entries(ANSWERS))
    if (!awaited.some((one) => address.endsWith(one))) client.setQueryData([address], answer);
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(SystemPage)));
}

/** One index line's markup, by the attribute its tap carries. */
const line = (html: string, target: string): string =>
  (html.match(/<button[^>]*data-part="topic"[\s\S]*?<\/button>/g) ?? []).find((one) => one.includes(target)) ?? "";

const badgeOf = (html: string): number => Number(/data-part="topic\/badge">(?:<[^>]*>)*(\d+)</.exec(html)?.[1] ?? 0);

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  seen.section = "";
  seen.held = new Set(["system.view", "configuration.view"]);
});

const SECTIONS = ["services", "schedulers", "pipeline", "runs", "disks", "index", "dependencies", "errors"];

describe("the index of Système", () => {
  it("holds one line a section, Maintenance and Réglages among them, and no section's content", () => {
    const html = drawn();
    for (const section of SECTIONS) expect(line(html, `data-system-section="${section}"`), section).not.toBe("");
    expect(line(html, 'data-page="maint"')).not.toBe("");
    expect(line(html, 'data-page="cfg"')).not.toBe("");
    expect(html).not.toContain('data-section="disks"');
    expect(html).not.toContain('data-part="runs"');
  });

  it("badges each line with what the menu's badge counts there, the lines adding up to it", () => {
    const html = drawn();
    const badges = [...SECTIONS.map((section) => `data-system-section="${section}"`), 'data-page="maint"']
      .map((target) => badgeOf(line(html, target)));
    expect(badges.reduce((sum, one) => sum + one, 0)).toBe(systemBadge());
    expect(badgeOf(line(html, 'data-system-section="disks"'))).toBe(1);
    expect(badgeOf(line(html, 'data-system-section="index"'))).toBe(1);
    expect(badgeOf(line(html, 'data-page="maint"'))).toBe(1);
  });

  it("leaves out the line of a page the account may not open", () => {
    seen.held = new Set(["system.view"]);
    expect(line(drawn(), 'data-page="cfg"')).toBe("");
  });

  // « À regarder » stands over the index: landing after it, it pushed every line down under the thumb.
  it.each(["locks", "services", "disks", "index-health", "dependencies"])("is not drawn before the block over it is known (%s)", (read) => {
    const html = drawn([read]);
    expect(html).toContain('data-part="surface/reading"');
    expect(html).not.toContain("data-system-section");
    expect(html).not.toContain('data-section="attention"');
  });

  it("draws the section asked for alone, with its way back", () => {
    seen.section = "disks";
    const html = drawn();
    expect(html).toContain('data-section="disks"');
    expect(html).not.toContain('data-section="services"');
    expect(html).not.toContain('data-part="runs"');
    expect(html).toContain("data-system-index");
  });

  it("gives each section an address that opens it", () => {
    for (const section of SECTIONS) {
      const address = addressOf("sys", { sysSection: section });
      expect(address).toBe(`/system?section=${section}`);
      expect(destinationOf("/system", `?section=${section}`).dials.sysSection).toBe(section);
    }
    expect(addressOf("sys", { sysSection: "" })).toBe("/system");
  });
});
