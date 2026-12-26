// « Envoyer maintenant » shows it was taken, and says what came of it.
//
// WHAT MAKES THIS NON-VACUOUS. On dev (2026-12-26) the link, the notice and the page were the same picture 200 ms and
// five seconds after the tap, while the request was out. The outbox is the real one, over a departure the test holds
// open: the notice is drawn WHILE it is out, and the sentence is read after it was answered.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../i18n";
import type { Envelope } from "./outbox-store";

const kept = vi.hoisted(() => new Map<string, Envelope>());
const said = vi.hoisted(() => [] as string[]);

vi.mock("./outbox-store", () => ({
  keep: async (envelope: Envelope) => { kept.set(envelope.key, envelope); return true; },
  waiting: async () => [...kept.values()],
  forget: async (key: string) => { kept.delete(key); },
  forgetEverything: async () => { kept.clear(); },
}));
// THE MESSAGE STANDS ONCE SAID, as it does for its five seconds: what is said next has to replace it.
const up = vi.hoisted(() => ({ message: null as { message: string } | null, shown: false }));
vi.mock("../lib/shell-doors", () => ({
  toast: {
    show: (message: { message: string }) => {
      said.push(message.message);
      Object.assign(up, { message, shown: true });
    },
    hide: () => { up.shown = false; },
    read: () => ({ ...up, edge: "bottom" }),
  },
}));
// SERVER RENDERING HAS NO SNAPSHOT TO SUBSCRIBE TO: the store is read once, as a client's first draw does.
vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useSyncExternalStore: (_subscribe: unknown, read: () => unknown) => read(),
}));

const WRITE: Envelope = {
  key: "k-1", method: "PUT", path: "/api/v1/config/files/tracker", body: {}, accepted: 0, order: 1,
};

/** The notice's button, as drawn now. */
async function button(): Promise<string> {
  const { ConnectionNotice } = await import("./connection-notice");
  return /<button.*<\/button>/s.exec(renderToStaticMarkup(createElement(ConnectionNotice)))?.[0] ?? "";
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  const { forgetOutbox, holdBack } = await import("./outbox");
  await forgetOutbox();
  said.length = 0;
  Object.assign(up, { message: null, shown: false });
  await holdBack(WRITE);
});

describe("« Envoyer maintenant »", () => {
  it("is busy from the tap to the answer, sends once for two taps, and says it is sent", async () => {
    const { setDeparture } = await import("./outbox");
    const { sendNow } = await import("./connection-notice");
    const out: (() => void)[] = [];
    setDeparture(() => new Promise((resolve) => { out.push(resolve); }), () => false);
    expect(await button()).not.toContain("disabled");

    const first = sendNow();
    const second = sendNow();
    await vi.waitFor(() => expect(out).toHaveLength(1));

    expect(await button()).toContain(i18next.t("connection.sending"));
    expect(await button()).toContain('disabled=""');
    expect(await button()).toContain('aria-busy="true"');

    out[0]();
    await Promise.all([first, second]);
    expect(out).toHaveLength(1);
    expect(await button()).toBe("");
    expect(said).toContain(i18next.t("connection.sentNow"));
  });

  it.each([
    ["nobody answers", new TypeError("Failed to fetch"), () => i18next.t("connection.stillWaiting")],
    ["the server answers an error", { status: 502, title: "unreadable", detail: "" },
      () => i18next.t("connection.sendFailed", { reason: i18next.t("refusals.internal") })],
  ])("gives the button back when %s, and says which it is", async (_case, failure, words) => {
    const { setDeparture } = await import("./outbox");
    const { sendNow } = await import("./connection-notice");
    setDeparture(() => Promise.reject(failure), () => false);

    await sendNow();

    expect(said).toEqual([words()]);
    expect(await button()).toContain(i18next.t("connection.send"));
    expect(await button()).not.toContain("disabled");
  });

  it("says it is sent over its own « still waiting », when the second try gets through", async () => {
    const { setDeparture } = await import("./outbox");
    const { sendNow } = await import("./connection-notice");
    setDeparture(() => Promise.reject(new TypeError("Failed to fetch")), () => false);
    await sendNow();
    setDeparture(async () => undefined, () => false);

    await sendNow();

    expect(said).toEqual([i18next.t("connection.stillWaiting"), i18next.t("connection.sentNow")]);
  });

  it("leaves standing what the write said of itself", async () => {
    const { setDeparture } = await import("./outbox");
    const { sendNow } = await import("./connection-notice");
    const { toast } = await import("../lib/shell-doors");
    setDeparture(async () => { toast?.show({ message: "saved" }); }, () => false);

    await sendNow();

    expect(said).toEqual(["saved"]);
  });
});
