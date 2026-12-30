// A CONTROL WHOSE TAP WOULD DO NOTHING NEVER LOOKS READY.
//
// ONE GESTURE IS ONE ACT (`one-gesture.ts`), and what holds a gesture held it in silence: a control drawn anew while its
// act was still out, or given back by a fast answer, looked active and dropped every tap for up to a second
// (« Relancer », whose card came back within its own double tap, 2026-12-30). The hold protects a double tap, so it stays; what it holds is drawn held for as long
// as it is, and not an instant longer.
//
// WHAT IS HELD IS A SUBJECT, so every control of it is found on the page, drawn anew or not: by the verb it carries, by
// what it says it turns, and, for an act a component asks with a handler of its own, by the control tapped.
//
// THE PAGE IS WATCHED ONLY WHILE SOMETHING IS HELD. The control is dimmed, not disabled: it keeps the focus.
import { followHolds, isHeld, nextRelease, TURNS } from "./one-gesture";
import { pressedIn, subjectData, type Refusing } from "./tap-guard";

/** The attribute a control wears while a tap on it would do nothing: dimmed by `styles/base.css`. */
export const GESTURE_HELD = "data-gesture-held";

/** What a tap lands on, when it is not a verb's carrier. */
const PRESSED = 'button, a, input, [role="button"]';

/** What the registry says of the controls that carry its verbs. */
export type VerbCarriers = {
  /** The attributes the verbs are read from, as the markup spells them. */
  readonly names: () => readonly string[];
  /** What a tap on a control would act on, or null when it carries no verb. */
  readonly subjectOf: (element: HTMLElement) => string | null;
};

/** What the tap guard would refuse now (`tap-guard.ts`), and what draws the holds again. */
let refusing: () => Refusing | null = () => null;
let redraw = (): void => undefined;

/**
 * Draws as held, beside the acts held here, what the tap guard would refuse.
 *
 * @param read Reads the controls that would refuse a tap now.
 * @returns What draws them again, once the reading may have changed.
 */
export function drawRefusing(read: () => Refusing | null): () => void {
  refusing = read;
  return () => redraw();
}

/**
 * Draws as held, from now on, every control whose tap would do nothing.
 *
 * @param verbs The controls that carry a verb.
 */
export function installHeldControls(verbs: VerbCarriers): void {
  // A PAGE THAT CANNOT BE WATCHED (a unit test's stand-in) draws nothing.
  if (typeof MutationObserver === "undefined") return;
  /** The control under the tap being answered. */
  let tapped: HTMLElement | null = null;
  /** The controls that asked an act, by its subject, with what they said they act on. */
  const asked = new Map<string, { control: HTMLElement; says: string }>();
  let drawn = new Set<HTMLElement>();
  let again = 0;
  const watch = new MutationObserver(draw);

  /** What a control says it acts on, on one line. */
  const saidBy = (control: HTMLElement) => subjectData(control).join("\n");

  /** Every control on the page whose subject is held. */
  function heldNow(names: readonly string[]): Set<HTMLElement> {
    const held = new Set<HTMLElement>();
    for (const element of document.querySelectorAll<HTMLElement>(names.map((name) => `[${name}]`).join(","))) {
      const turned = element.getAttribute(TURNS);
      const subject = verbs.subjectOf(element);
      if ((turned !== null && isHeld(turned)) || (subject !== null && isHeld(subject))) held.add(element);
    }
    for (const [subject, { control, says }] of asked) {
      if (!isHeld(subject)) asked.delete(subject);
      else if (control.isConnected && saidBy(control) === says) held.add(control);
      else if (says !== "")
        for (const twin of document.querySelectorAll<HTMLElement>(control.tagName)) if (saidBy(twin) === says) held.add(twin);
    }
    return held;
  }

  /** Draws what is held, and looks again when the page changes or when the next hold ends. */
  function draw(): void {
    clearTimeout(again);
    const release = nextRelease();
    const refused = refusing();
    const next = release === null && refused === null ? null : Math.min(release ?? Infinity, refused?.milliseconds ?? Infinity);
    const names = [TURNS, ...verbs.names()];
    const held = release === null ? new Set<HTMLElement>() : heldNow(names);
    for (const control of refused?.controls ?? []) held.add(control);
    // A CONTROL IS DIMMED, NEVER WHAT HOLDS CONTROLS: a card or a page at half strength reads as a page that blinks.
    for (const control of held) if (pressedIn(control) !== control) held.delete(control);
    for (const control of drawn) if (!held.has(control)) control.removeAttribute(GESTURE_HELD);
    for (const control of held) if (!control.hasAttribute(GESTURE_HELD)) control.setAttribute(GESTURE_HELD, "");
    drawn = held;
    if (next === null) return watch.disconnect();
    watch.observe(document.documentElement, { subtree: true, childList: true, attributes: true, attributeFilter: names });
    if (next !== Infinity) again = window.setTimeout(draw, Math.ceil(next));
  }

  window.addEventListener("click", (event) => {
    tapped = (event.target as Element | null)?.closest?.<HTMLElement>(PRESSED) ?? null;
    setTimeout(() => { tapped = null; }, 0);
  }, { capture: true });
  redraw = draw;
  followHolds((subject) => {
    if (subject !== undefined && tapped !== null) asked.set(subject, { control: tapped, says: saidBy(tapped) });
    draw();
  });
}
