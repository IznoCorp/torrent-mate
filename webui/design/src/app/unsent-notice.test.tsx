// The notice names the gestures a boot dropped instead of sending, in the words of their own strings.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import "../i18n";
import fr from "../i18n/fr.json";

const dropped = vi.hoisted(() => [] as { key: string; address: string; gesture?: string }[]);
vi.mock("./outbox", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./outbox")>()),
  unsentDepartures: () => dropped,
}));

// SERVER RENDERING HAS NO SNAPSHOT TO SUBSCRIBE TO: the store is read once, as a client's first draw does.
vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useSyncExternalStore: (_subscribe: unknown, read: () => unknown) => read(),
}));

describe("the notice of the writes a boot did not send", () => {
  it("names the one gesture, and the several", async () => {
    const { ConnectionNotice } = await import("./connection-notice");
    dropped.push({ key: "k-1", address: "DELETE /api/v1/library/items", gesture: "screens.media.delete" });
    const one = renderToStaticMarkup(createElement(ConnectionNotice));
    expect(one).toContain(`${fr.screens.media.delete}. Refaites-la`);
    expect(one).toContain('data-unsent="1"');

    dropped.push({ key: "k-2", address: "DELETE /api/v1/roles/x", gesture: "screens.accounts.roleDelete.act" });
    const two = renderToStaticMarkup(createElement(ConnectionNotice));
    expect(two).toContain(`${fr.screens.media.delete}, ${fr.screens.accounts.roleDelete.act}. Refaites-les`);
    expect(two).toContain("2 actions non envoyées");
  });
});
