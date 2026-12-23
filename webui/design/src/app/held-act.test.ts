// A held act says it is held (row 836, L5): the message after the outbox took an act is worded as held, once.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../i18n";
import { heldWording, noteHeldAct } from "./held-act";

// THE OUTBOX'S DISK, kept: the seam under test is `holdBack` noting the act, not the storage.
vi.mock("./outbox-store", () => ({
  keep: async () => true, forget: async () => undefined, forgetEverything: async () => undefined, waiting: async () => [],
}));
const { holdBack } = await import("./outbox");

await i18next.changeLanguage("fr");

// The done sentence a caller says, and an undo it offers.
const DONE = { message: "An invented act is done.", undo: () => undefined };

describe("the message after an act the outbox took", () => {
  beforeEach(() => {
    // Any note a previous case left is consumed by a message shown long after it.
    heldWording(DONE, Number.MAX_SAFE_INTEGER);
  });

  it("says the held sentence in place of the done one, and keeps the undo", () => {
    noteHeldAct(1000);
    const shown = heldWording(DONE, 1010);
    expect(shown.message).toBe(i18next.t("verbs.heldAct"));
    expect(shown.undo).toBe(DONE.undo);
  });

  it("words one message only: the next is said as it was said", () => {
    noteHeldAct(1000);
    heldWording(DONE, 1010);
    expect(heldWording(DONE, 1020).message).toBe(DONE.message);
  });

  it("keeps a held sentence the caller said itself, its variables filled", () => {
    noteHeldAct(1000);
    const own = { message: i18next.t("verbs.media.seasonHeld", { season: 2, title: "An Invented Show" }) };
    expect(heldWording(own, 1010)).toBe(own);
  });

  it("leaves a message alone when no act was held", () => {
    expect(heldWording(DONE, 1000)).toBe(DONE);
  });

  it("leaves a message shown long after the hold alone", () => {
    noteHeldAct(1000);
    expect(heldWording(DONE, 60_000).message).toBe(DONE.message);
  });
});

describe("the outbox's seam", () => {
  it("notes the act it takes, so its caller's next message says it is held", async () => {
    heldWording(DONE, Number.MAX_SAFE_INTEGER);
    await holdBack({ key: "k", method: "PATCH", path: "/api/v1/invented", body: {}, accepted: 0, order: 1 });
    expect(heldWording(DONE).message).toBe(i18next.t("verbs.heldAct"));
  });
});
