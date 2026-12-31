// One gesture is one act, on a control that changes meaning where it stands.
//
// WHAT MAKES THIS NON-VACUOUS. The taps go through the registry's own listener, on a clock the test moves: a second tap
// 60, 200 or 400 ms after the first ran the act again, that is its opposite, whether the answer had come or not.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const listeners: ((event: Event) => void)[] = [];
vi.stubGlobal("document", { body: null, addEventListener: (_name: string, heard: (event: Event) => void) => listeners.push(heard) });

const { DOUBLE_TAP_MS, SEEN_MS, SETTLE_MS, TURNS, onceAGesture, turnedNow } = await import("./one-gesture");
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
  it.each([60, 200, 400, 800])("runs once for two taps %i ms apart, and again a moment later", async (gap) => {
    const act = vi.fn(async () => undefined);
    registerVerb("turn", act, (value) => value);
    // THE CONTROL IS DRAWN ANEW between the two taps: another element each time.
    tap(control({ turn: `one${subject}` }));
    await vi.advanceTimersByTimeAsync(gap);
    tap(control({ turn: `one${subject}` }));
    expect(act).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(DOUBLE_TAP_MS);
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

describe("an act that keeps its meaning", () => {
  it.each([60, 200, 400, 800])("is asked once for two taps %i ms apart, its answer come between them", async (gap) => {
    const act = vi.fn(async () => undefined);
    registerVerb("ask", act);
    // A FAST ANSWER GIVES THE CONTROL BACK in the middle of the gesture, or draws another in its place.
    tap(control({ ask: `one${subject}` }));
    await vi.advanceTimersByTimeAsync(gap);
    tap(control({ ask: `one${subject}` }));
    expect(act).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(DOUBLE_TAP_MS);
    tap(control({ ask: `one${subject}` }));
    expect(act).toHaveBeenCalledTimes(2);
  });

  it("goes out again for a second act meant one second after the first, its answer seen", async () => {
    const act = vi.fn(() => new Promise<void>((resolve) => { setTimeout(resolve, 600); }));
    registerVerb("ask", act);
    tap(control({ ask: `one${subject}` }));
    await vi.advanceTimersByTimeAsync(1_000);
    tap(control({ ask: `one${subject}` }));
    expect(act).toHaveBeenCalledTimes(2);
  });

  it("is not asked by a tap that lands with a slow answer, meant before it was seen", async () => {
    const act = vi.fn(() => new Promise<void>((resolve) => { setTimeout(resolve, 3_000); }));
    registerVerb("ask", act);
    tap(control({ ask: `one${subject}` }));
    await vi.advanceTimersByTimeAsync(3_000 + SEEN_MS - 50);
    tap(control({ ask: `one${subject}` }));
    expect(act).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(50);
    tap(control({ ask: `one${subject}` }));
    expect(act).toHaveBeenCalledTimes(2);
  });

  it("holds no other subject, whether its value or another of its data tells them apart", () => {
    const act = vi.fn(async () => undefined);
    registerVerb("ask", act);
    tap(control({ ask: `one${subject}`, id: "1" }));
    tap(control({ ask: `other${subject}`, id: "1" }));
    tap(control({ ask: `one${subject}`, id: "2" }));
    expect(act).toHaveBeenCalledTimes(3);
  });

  it("is asked again a moment after a refusal", async () => {
    const act = vi.fn(async () => { throw new Error("refused"); });
    const asked = () => onceAGesture(`refused${subject}`, act)?.catch(() => undefined);
    await asked();
    expect(asked()).toBeUndefined();
    await vi.advanceTimersByTimeAsync(DOUBLE_TAP_MS);
    await asked();
    expect(act).toHaveBeenCalledTimes(2);
  });

  it("runs an act that ends at the tap as many times as it is tapped: a step, a page", () => {
    const step = vi.fn();
    registerVerb("step", step);
    for (let taps = 0; taps < 3; taps += 1) tap(control({ step: `one${subject}` }));
    expect(step).toHaveBeenCalledTimes(3);
  });
});
