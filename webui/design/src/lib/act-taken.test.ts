// An act that writes is said taken at the tap, cannot be fired twice, and gives its control back when it ends.
//
// WHAT MAKES THIS NON-VACUOUS. The operator's words (preprod, 2026-12-26): « Clic sur validé rien ne se passe on
// ne sait pas si ça valide ». The toast door is a recorder holding what is on screen, the control a stand-in
// carrying `disabled` and its attributes: before `takeAct` existed nothing was said until the answer, the control
// stayed pressable, and a second tap sent the write again.
import { beforeEach, describe, expect, it } from "vitest";

import { fillToastDoor } from "./shell-doors";
import { actIsTaken, takeAct, whileTaken } from "./act-taken";

type Said = { message: string; standing?: boolean };

const screen = { shown: null as Said | null, hidden: 0 };
fillToastDoor({
  show: (said: Said) => void (screen.shown = said),
  hide: () => {
    screen.shown = null;
    screen.hidden += 1;
  },
  read: () => ({ message: screen.shown, shown: screen.shown !== null, edge: "bottom" }),
} as never);

/** A control as the tap registry hands it: it can be disabled, and carries attributes. */
function control(disabled = false): Element & { disabled: boolean; attributes_: Map<string, string> } {
  const attributes_ = new Map<string, string>();
  return {
    disabled,
    attributes_,
    setAttribute: (name: string, value: string) => void attributes_.set(name, value),
    removeAttribute: (name: string) => void attributes_.delete(name),
  } as never;
}

beforeEach(() => {
  screen.shown = null;
  screen.hidden = 0;
});

describe("an act taken at the tap", () => {
  it("says it is in progress in a standing message, and turns its control busy", () => {
    const button = control();

    const end = takeAct("act-one", "in progress", button);

    expect(screen.shown).toEqual({ message: "in progress", standing: true });
    expect(button.disabled).toBe(true);
    expect(button.attributes_.get("aria-busy")).toBe("true");
    expect(button.attributes_.has("data-act-taken")).toBe(true);
    expect(actIsTaken("act-one")).toBe(true);
    end?.();
  });

  it("refuses the same act a second time while the first is out, and takes it again once it ended", () => {
    const end = takeAct("act-two", "in progress");

    expect(takeAct("act-two", "in progress")).toBeNull();

    end?.();
    expect(actIsTaken("act-two")).toBe(false);
    const again = takeAct("act-two", "in progress");
    expect(again).not.toBeNull();
    again?.();
  });

  it("gives the control back as it was and takes its standing message off when the act ends", () => {
    const button = control();
    const end = takeAct("act-three", "in progress", button);

    end?.();

    expect(button.disabled).toBe(false);
    expect(button.attributes_.size).toBe(0);
    expect(screen.shown).toBeNull();
  });

  it("leaves a control that was disabled before the act disabled after it", () => {
    const button = control(true);

    takeAct("act-four", "in progress", button)?.();

    expect(button.disabled).toBe(true);
  });

  it("leaves the outcome's own sentence on screen when the act ends", () => {
    const end = takeAct("act-five", "in progress");
    screen.shown = { message: "done" };

    end?.();

    expect(screen.shown).toEqual({ message: "done" });
    expect(screen.hidden).toBe(0);
  });

  it("ends the act when it throws, so a failure restores the control", async () => {
    const button = control();

    await expect(whileTaken("act-six", "in progress", button, async () => {
      throw new Error("refused");
    })).rejects.toThrow("refused");

    expect(button.disabled).toBe(false);
    expect(actIsTaken("act-six")).toBe(false);
  });

  it("runs the act once for two taps", async () => {
    let ran = 0;
    let release: () => void = () => undefined;
    const pending = new Promise<void>((resolve) => (release = resolve));
    const act = async () => {
      ran += 1;
      await pending;
    };

    const first = whileTaken("act-seven", "in progress", null, act);
    const second = whileTaken("act-seven", "in progress", null, act);
    release();
    await Promise.all([first, second]);

    expect(ran).toBe(1);
  });
});
