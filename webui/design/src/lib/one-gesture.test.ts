// One gesture is one act, on a control that changes meaning where it stands.
//
// WHAT MAKES THIS NON-VACUOUS. The taps go through the registry's own listener, on a clock the test moves: a second tap
// 60, 200 or 400 ms after the first ran the act again, that is its opposite, whether the answer had come or not.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const listeners: ((event: Event) => void)[] = [];
vi.stubGlobal("document", { body: null, addEventListener: (_name: string, heard: (event: Event) => void) => listeners.push(heard) });

const { SETTLE_MS, TURNS, turnedNow } = await import("./one-gesture");
const { installVerbs, registerVerb } = await import("./verbs");
installVerbs();

/** A control the listener can read: its data attributes, and its attributes. */
function control(dataset: Record<string, string>, attributes: Record<string, string> = {}): HTMLElement {
  const held = new Map(Object.entries(attributes));
  const element = {
    dataset, tagName: "BUTTON", parentElement: null, disabled: false, textContent: "",
    getAttribute: (name: string) => held.get(name) ?? null,
    setAttribute: (name: string, value: string) => void held.set(name, value),
    removeAttribute: (name: string) => void held.delete(name),
    closest: (selector: string) => selector === `[${TURNS}]` && held.has(TURNS) ? element : null,
  } as unknown as HTMLElement;
  return element;
}

/** Taps a control, and says whether the tap went on to what is behind the listener. */
function tap(element: HTMLElement): boolean {
  const stop = vi.fn();
  const event = { target: element, preventDefault: vi.fn(), stopPropagation: vi.fn(), stopImmediatePropagation: stop };
  listeners.forEach((heard) => heard(event as unknown as Event));
  return stop.mock.calls.length === 0;
}

let subject = 0;
beforeEach(() => {
  vi.useFakeTimers();
  subject += 1;
});
afterEach(() => vi.useRealTimers());

describe("a verb whose control turns", () => {
  it.each([60, 200, 400])("runs once for two taps %i ms apart, and again a moment later", async (gap) => {
    const act = vi.fn(async () => undefined);
    registerVerb("turn", act, (value) => value);
    // THE CONTROL IS DRAWN ANEW between the two taps: another element each time.
    tap(control({ turn: `one${subject}` }));
    await vi.advanceTimersByTimeAsync(gap);
    tap(control({ turn: `one${subject}` }));
    expect(act).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(SETTLE_MS);
    tap(control({ turn: `one${subject}` }));
    expect(act).toHaveBeenCalledTimes(2);
  });

  it("does nothing while its act is out, however long, nor just after the answer", async () => {
    let answer = () => undefined as void;
    const act = vi.fn(() => new Promise<void>((resolve) => { answer = resolve; }));
    registerVerb("slow", act, (value) => value);
    tap(control({ slow: `one${subject}` }));
    await vi.advanceTimersByTimeAsync(5_000);
    tap(control({ slow: `one${subject}` }));
    answer();
    await vi.advanceTimersByTimeAsync(100);
    tap(control({ slow: `one${subject}` }));
    expect(act).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(SETTLE_MS);
    tap(control({ slow: `one${subject}` }));
    expect(act).toHaveBeenCalledTimes(2);
  });

  it("gives its place to no other verb of the same subject, and holds no other subject", () => {
    const act = vi.fn();
    registerVerb("begin", act, (value) => value);
    registerVerb("end", act, (value) => value);
    tap(control({ begin: `one${subject}` }));
    tap(control({ end: `one${subject}` }));
    expect(act).toHaveBeenCalledTimes(1);
    tap(control({ end: `other${subject}` }));
    expect(act).toHaveBeenCalledTimes(2);
  });
});

describe("a control that names what it turns, as a switch does", () => {
  const drawn = () => control({}, { [TURNS]: `a/turn|${subject}` });

  it("turns once for a double tap, whatever answers it, and again a moment later", async () => {
    expect(tap(drawn())).toBe(true);
    await vi.advanceTimersByTimeAsync(400);
    expect(tap(drawn())).toBe(false);
    await vi.advanceTimersByTimeAsync(SETTLE_MS);
    expect(tap(drawn())).toBe(true);
  });

  it("does not turn back under a tap that meant its state before", async () => {
    turnedNow(`a/turn|${subject}`);
    expect(tap(drawn())).toBe(false);
    await vi.advanceTimersByTimeAsync(SETTLE_MS);
    expect(tap(drawn())).toBe(true);
  });
});
