// A page reloaded while a settings save waits for the network: the row shows the value that waits, and says it waits.
//
// WHAT MAKES THIS NON-VACUOUS. The write is kept by the real `send()` in the outbox of one document, and the page is
// drawn by another one (`vi.resetModules`), whose working state is empty: the row read the file's value until the write left.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Envelope } from "../../app/outbox-store";

const held = vi.hoisted(() => new Map<string, Envelope>());
vi.mock("../../app/outbox-store", () => ({
  keep: async (envelope: Envelope) => {
    held.set(envelope.key, envelope);
    return true;
  },
  waiting: async () => [...held.values()].sort((left, right) => left.order - right.order),
  forget: async (key: string) => void held.delete(key),
  forgetEverything: async () => held.clear(),
}));
vi.mock("../../lib/store-access", () => ({
  store: { touch: vi.fn() },
  useStoreContent: (select: (content: unknown) => unknown) => select({ version: 0, state: { cfgTopic: "disks" } }),
}));

const SPACE = "thresholds:thresholds.min_free_space_staging_gb";
const TOPICS = [{
  id: "disks", digests: { thresholds: "v1" },
  settings: [{ key: "thresholds.min_free_space_staging_gb", file: "thresholds", type: "number", raw: 40, written: true }],
}];

/** One document: its modules, its cache, the catalogue read in it. */
async function document_() {
  vi.resetModules();
  const layer = await import("../../lib/query-client");
  const client = new QueryClient();
  layer.installSharedQueryClient(client);
  const { settingsQuery } = await import("./queries");
  client.setQueryData(settingsQuery.queryKey, TOPICS as never);
  const { default: i18next } = await import("../../i18n");
  await i18next.changeLanguage("fr");
  const { SETTINGS_STATE } = await import("./state");
  const { SettingsPage } = await import("./page");
  const { showWaitingSaves } = await import("./held-save");
  return {
    ...layer, SETTINGS_STATE, showWaitingSaves, i18next,
    row: () => renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(SettingsPage))).replaceAll("&#x27;", "'"),
  };
}

beforeEach(() => {
  held.clear();
  vi.stubGlobal("window", { addEventListener: () => undefined });
  vi.stubGlobal("fetch", async () => {
    throw new TypeError("Failed to fetch");
  });
});
afterEach(() => vi.unstubAllGlobals());

describe("a settings save that waits, after a reload", () => {
  it("is drawn on its setting's row, marked as waiting, and leaves with the write", async () => {
    const before = await document_();
    await before.send("PUT", "/api/v1/config/files/thresholds", { digest: "v1", edits: { "thresholds.min_free_space_staging_gb": 55 } });
    expect(held.size).toBe(1);

    const after = await document_();
    const waits = after.i18next.t("screens.settings.waitingToLeave");
    expect(after.row()).not.toContain(waits);
    await after.showWaitingSaves();

    expect(after.row()).toContain("55");
    expect(after.row()).toContain(waits);
    expect(after.SETTINGS_STATE.digests.get("thresholds")).toBe("v1");

    held.clear();
    await after.showWaitingSaves();
    expect(after.row()).not.toContain(waits);
    expect(after.SETTINGS_STATE.modifs.has(SPACE)).toBe(false);
    expect(after.SETTINGS_STATE.sent.size).toBe(0);
  });

  it("shows nothing of another account's save", async () => {
    held.set("theirs", {
      key: "theirs", method: "PUT", path: "/api/v1/config/files/thresholds", accepted: 1, order: 0, owner: "someone-else",
      body: { digest: "v1", edits: { "thresholds.min_free_space_staging_gb": 99 } },
    });
    const page = await document_();
    await page.showWaitingSaves();
    expect(page.SETTINGS_STATE.modifs.size).toBe(0);
  });
});
