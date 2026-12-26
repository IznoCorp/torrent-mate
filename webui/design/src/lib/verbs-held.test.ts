// A control whose act is out says so at the tap, fires once, and comes back when the act lands or fails
// (the operator: « Clic sur validé rien ne se passe on ne sait pas si ça valide »).
//
// WHAT MAKES THIS NON-VACUOUS. The act is a promise the test holds open: before the hold, the control stayed as
// it was drawn and a second tap sent the act a second time; a rejection must give the control back as a success
// does. A synchronous act (a panel opened, a filter applied) is never held.
import { describe, expect, it } from "vitest";
import { takeAct } from "./act-taken";
import { runVerb } from "./verbs";

/**
 * A button, as the registry reads it.
 *
 * @returns The element and what it carries.
 */
function button(): HTMLElement & { disabled: boolean } {
  const attributes = new Map<string, string>();
  return {
    disabled: false,
    getAttribute: (name: string) => attributes.get(name) ?? null,
    setAttribute: (name: string, value: string) => void attributes.set(name, value),
    removeAttribute: (name: string) => void attributes.delete(name),
  } as unknown as HTMLElement & { disabled: boolean };
}

/** A promise the test settles by hand. */
function open(): { promise: Promise<void>; land: () => void; fail: () => void } {
  let land = () => undefined as void;
  let fail = () => undefined as void;
  const promise = new Promise<void>((resolve, reject) => {
    land = resolve;
    fail = () => reject(new Error("refused"));
  });
  return { promise, land, fail };
}

const settled = () => new Promise((done) => setTimeout(done, 0));

describe("a control whose act is out", () => {
  it("is busy and disabled at the tap, and comes back when the act lands", async () => {
    const control = button();
    const act = open();

    runVerb(() => act.promise, "value", control);

    expect([control.getAttribute("aria-busy"), control.disabled]).toEqual(["true", true]);
    act.land();
    await settled();
    expect([control.getAttribute("aria-busy"), control.disabled]).toEqual([null, false]);
  });

  it("fires once: a second tap while the first is out sends nothing", async () => {
    const control = button();
    const act = open();
    let sent = 0;
    const send = () => {
      sent += 1;
      return act.promise;
    };

    runVerb(send, "value", control);
    runVerb(send, "value", control);

    expect(sent).toBe(1);
    act.land();
    await settled();
    runVerb(send, "value", control);
    expect(sent).toBe(2);
  });

  it("is given back when the act fails", async () => {
    const control = button();
    const act = open();

    runVerb(() => act.promise, "value", control);
    act.fail();
    await settled();

    expect([control.getAttribute("aria-busy"), control.disabled]).toEqual([null, false]);
  });

  it("is held once by an act said taken inside its verb, and given back when the last of the two ends", async () => {
    const control = button();
    const act = open();
    let endTaken: (() => void) | null = null;

    // THE VERB TAKES ITS ACT ON THE CONTROL (`lib/act-taken.ts`) AND HANDS ITS PROMISE BACK: two holds, one control.
    runVerb(() => {
      endTaken = takeAct("verbs-held-both", null, control);
      return act.promise;
    }, "value", control);

    expect([control.getAttribute("aria-busy"), control.disabled]).toEqual(["true", true]);
    act.land();
    await settled();
    // The registry's hold has ended, the taken act has not: the control is still held, not given back disabled-less.
    expect([control.getAttribute("aria-busy"), control.disabled]).toEqual(["true", true]);
    (endTaken as (() => void) | null)?.();
    expect([control.getAttribute("aria-busy"), control.disabled, control.getAttribute("data-act-taken")])
      .toEqual([null, false, null]);
  });

  it("is never held by an act that answers at once", () => {
    const control = button();

    runVerb(() => undefined, "value", control);

    expect([control.getAttribute("aria-busy"), control.disabled]).toEqual([null, false]);
  });
});
