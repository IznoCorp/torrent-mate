// An undo is said when it is taken, when it is done and when it is refused, and is offered again after a refusal.
//
// WHAT MAKES THIS NON-VACUOUS. « Annuler » left with its message and nothing was ever said: a refusal took the row away
// again in silence. The messages are read in the order they are shown, over an undo whose answer is held back.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "./unit-words";
import type { UndoEnd } from "./undo";

const shown: { message: string; undo?: () => void }[] = [];
vi.mock("./shell-doors", () => ({
  toast: { show: (message: { message: string }) => void shown.push(message) },
}));
const { undoable } = await import("./undo");

const settled = () => new Promise((done) => setTimeout(done, 0));

describe("an undo", () => {
  let answer: (end: UndoEnd) => void = () => undefined;
  const undo = vi.fn(() => new Promise<UndoEnd>((done) => { answer = done; }));

  beforeEach(() => {
    shown.length = 0;
    undo.mockClear();
    undoable({ said: "paused", undo, undone: "resumed" }).undo?.();
  });

  it("is said at the tap, before the server has answered", () => {
    expect(shown.map((one) => one.message)).toEqual([i18next.t("message.undoUnderWay")]);
  });

  it("is said done once it is, and offers nothing more", async () => {
    answer("done");
    await settled();
    expect(shown.at(-1)).toEqual({ message: "resumed" });
  });

  it("is said refused in the server's words, and offered again", async () => {
    answer({ refused: "no" });
    await settled();
    expect(shown.at(-1)?.message).toBe("no");
    shown.at(-1)?.undo?.();
    expect(undo).toHaveBeenCalledTimes(2);
  });

  it("is said done already without an undo to press", async () => {
    answer({ over: "already" });
    await settled();
    expect(shown.at(-1)).toEqual({ message: "already" });
  });

  it("says nothing more when it waits its turn, which it said itself", async () => {
    answer("queued");
    await settled();
    expect(shown).toHaveLength(1);
  });

  it("is said kept when the outbox holds it", async () => {
    answer("held");
    await settled();
    expect(shown.at(-1)?.message).not.toBe("resumed");
    expect(shown).toHaveLength(2);
  });
});
