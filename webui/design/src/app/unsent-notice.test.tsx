// The notice names the gestures a boot dropped instead of sending, in the words of their own strings.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../i18n";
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
    expect(one).toContain(i18next.t("connection.unsent_one", { count: 1, gesture: fr.screens.media.delete }));
    expect(one).toContain('data-unsent="1"');
    // NOTHING WAITS AND THE LINK IS UP: the one thing to offer is the acknowledgement, which clears the notice.
    expect(one).toContain('data-connection-action="acknowledge"');
    expect(one.replaceAll("&#x27;", "'")).toContain(i18next.t("connection.acknowledge"));

    dropped.push({ key: "k-2", address: "DELETE /api/v1/roles/x", gesture: "screens.accounts.roleDelete.act" });
    const two = renderToStaticMarkup(createElement(ConnectionNotice));
    const gestures = `${fr.screens.media.delete}, ${fr.screens.accounts.roleDelete.act}`;
    expect(two).toContain(i18next.t("connection.unsent_other", { count: 2, gestures }));
  });
});
