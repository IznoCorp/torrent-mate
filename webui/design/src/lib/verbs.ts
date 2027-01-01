// WHO ANSWERS A TAP ON A `data-*` VERB, once the engine no longer does.
//
// THE PROBLEM THIS SOLVES, and it appears the moment a NEW verb is added rather
// than moved. A panel action is `{ text, icone, target }` and `target` is a map
// of DATA ATTRIBUTES — `ui/panel` draws them and attaches no handler of its own,
// by contract. Every one of those attributes was once read by the engine's
// document delegation (`engine/legacy.js@c0a5062ac`), so a verb that had never existed there had
// nobody to answer it, and giving it one would have meant adding a branch to a
// file dying by subtraction (D5).
//
// So the reader moves to this side BEFORE the engine's does. A feature declares
// the attribute it owns and what to do about it; one listener, here, dispatches.
// When the engine's own delegation dies, its branches move onto this same
// registry rather than needing a mechanism invented for them at that moment.
//
// IT NAMES NO DOMAIN. The registry is a map from an attribute name to a
// function; every name in it comes from a feature that registered it, so `lib/`
// carries the SHAPE and never the subject (invariant 10). A verb about a
// journey is spelled in `features/acquisition/`, where a journey is known.
//
// IT DOES NOT FIGHT THE ENGINE. Both listeners sit on the document, and they
// answer disjoint attributes: the engine has no branch for a name it never
// knew, and this registry answers nothing it was not given. A name that ends up
// in both is a defect, not an arbitration — and it is one a rule can read,
// because a verb answered twice acts twice.

import { dropOutdated, sayUnderWay } from "./act-taken";
import { BUSY, holdControl } from "./control-hold";
import { plainClick } from "./plain-click";
import { installHeldControls } from "./held-controls";
import { holdAct, holdGesture, isHeld, takeGesture, TURNS } from "./one-gesture";
import { panel, toast } from "./shell-doors";
import { subjectData } from "./tap-guard";

/** What answers a tap on one verb. */
// AN ACT THAT IS STILL OUT WHEN IT RETURNS hands its promise back: the registry holds the control tapped until
// it settles (`runVerb`). An act that answers at once (a panel opened, a filter applied) returns nothing.
// `reach` SAYS THE SHIFT KEY WAS HELD: the act goes as far as this control, from the last one of its kind.
type VerbAction = (value: string, element: HTMLElement, reach: boolean) => void | Promise<unknown>;

/**
 * Whether a control leaves the screen with its own tap: its panel closed, or its swipe row came back to rest.
 *
 * @param element The control, read before its act.
 * @returns What tells it, asked once the act ran.
 */
function leavesWithTap(element: HTMLElement): () => boolean {
  // BESIDE ITS LIST the panel stays, whatever is tapped in it.
  const inPanel = element.closest?.("#sheet") != null && element.closest("#sheet[data-docked]") == null;
  const inSwipeRow = element.closest?.('[data-part="swipe/action"]') != null;
  return () => inSwipeRow || (inPanel && panel?.isOpen?.() !== true);
}

/**
 * The words of the act a control carries, without the line a panel's button may draw under it.
 *
 * @param element The control.
 * @returns Its words.
 */
function actWords(element: HTMLElement): string {
  const words = element.textContent ?? "";
  const detail = element.querySelector?.('[data-part="action/detail"]')?.textContent ?? "";
  return detail === "" ? words : words.replace(detail, "");
}

/**
 * Runs one verb's act on the control tapped, and holds the control while the act is out.
 *
 * AT THE TAP THE CONTROL CHANGES STATE (the operator: « Clic sur validé rien ne se passe on ne sait pas si ça
 * valide »): busy and disabled until the act lands or fails, so the tap is seen taken; A SECOND TAP WHILE THE
 * FIRST IS OUT SENDS NOTHING; and a failure gives the control back exactly as a success does — what happened
 * is the act's own to say (its toast, its dialog, the list read again).
 *
 * @param act The verb's act.
 * @param value The value its attribute carries.
 * @param element The control tapped.
 * @param reach Whether the Shift key was held.
 * @returns The act while it is out, or nothing for one that answered at once or was not run.
 */
export function runVerb(act: VerbAction, value: string, element: HTMLElement, reach = false): Promise<unknown> | undefined {
  if (element.getAttribute(BUSY) === "true") return undefined;
  const before = toast?.read?.();
  const outcome = sayUnderWay(actWords(element), () => act(value, element, reach), leavesWithTap(element));
  if (!(outcome instanceof Promise)) return undefined;
  dropOutdated(before);
  const release = holdControl(element);
  void outcome.then(release, release);
  return outcome;
}

/**
 * What a verb turns, read off the control that carries it: the same whichever way the verb goes, and shared by the
 * verbs that take each other's place on the screen (`lib/one-gesture.ts`). None when the control does not say.
 */
type Turns = (value: string, element: HTMLElement) => string | null;

const actions = new Map<string, { act: VerbAction; turns?: Turns }>();

/**
 * What a tap on a verb acts on: what it turns, or what its control says.
 *
 * @param verb The verb, as it was registered.
 * @param value The value its attribute carries.
 * @param element The control.
 * @returns Its subject, and whether the control turns under it.
 */
function actedOn(verb: { turns?: Turns }, value: string, element: HTMLElement): { subject: string; turns: boolean } {
  const turned = verb.turns?.(value, element) ?? null;
  return { subject: turned ?? `act:${subjectData(element).join("\n")}`, turns: turned !== null };
}

/** The subject of the verb a control carries, or null when it carries none. */
function subjectOf(element: HTMLElement): string | null {
  for (const [key, value] of Object.entries(element.dataset)) {
    const verb = actions.get(key);
    if (verb !== undefined) return actedOn(verb, value ?? "", element).subject;
  }
  return null;
}

/**
 * Runs the verb tapped, unless the tap belongs to the gesture that has just turned the same thing.
 *
 * AN ACT THAT GOES OUT IS HELD WITHOUT ASKING FOR IT, by what its control says it acts on: drawn anew, or given back by
 * an answer that came in the middle of a double tap, the same control asks nothing more for a moment. An act that ends
 * at the tap (a panel opened, a step of a counter) hands back no promise, and is run at every tap.
 *
 * @param verb The verb, as it was registered.
 * @param value The value its attribute carries.
 * @param element The control tapped.
 * @param reach Whether the Shift key was held.
 */
function answerTap(verb: { act: VerbAction; turns?: Turns }, value: string, element: HTMLElement, reach: boolean): void {
  const { subject, turns } = actedOn(verb, value, element);
  if (turns ? !takeGesture(subject) : isHeld(subject)) return;
  const out = runVerb(verb.act, value, element, reach);
  if (out === undefined) return;
  if (turns) holdGesture(subject, out);
  else holdAct(subject, out);
}

/**
 * Whether a tap lands on a control that has just turned and names what it turns itself: whatever answers it, a verb or
 * the control's own handler, the tap goes no further.
 *
 * @param target What was tapped.
 * @returns True when the tap does nothing.
 */
function turnedAlready(target: HTMLElement | null): boolean {
  const subject = target?.closest?.(`[${TURNS}]`)?.getAttribute(TURNS);
  return subject != null && !takeGesture(subject);
}

// The `dataset` key for an attribute name, which is what a DOM element is read
// through: `data-journey-requeue` arrives as `journeyRequeue`. Computed rather
// than declared twice, so the two spellings of one name cannot drift.
function keyForAttribute(name: string): string {
  return name.replace(/-([a-z])/g, (_whole, letter: string) =>
    letter.toUpperCase());
}

/** The attribute of a `dataset` key, as the markup spells it. */
const attributeOf = (key: string) => `data-${key.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`)}`;

/**
 * Declares what answers a tap on one `data-*` verb.
 *
 * Called at module evaluation by the feature that owns the verb, exactly as
 * `registerBlock` and `registerProducer` are. The shell imports those feature
 * modules at boot, before anything can be tapped.
 *
 * Args:
 *     name: The attribute, without its `data-` prefix and in its markup
 *         spelling — `journey-requeue`, not `journeyRequeue`.
 *     act: What to do, given the attribute's value and the element carrying it.
 *     turns: For a verb whose control changes meaning where it stands, what it turns: one gesture is one act.
 */
export function registerVerb(name: string, act: VerbAction, turns?: Turns): void {
  actions.set(keyForAttribute(name), { act, turns });
}

/**
 * Names every verb a handler has been registered for.
 *
 * Published for the rule that reads the seam from outside, exactly as
 * `registeredProducers` is: a rule that had to import this module to ask would
 * be coupled to how the module is built.
 *
 * Returns:
 *     The dataset keys, sorted, so a reading is comparable with the one before.
 */
export function registeredVerbNames(): string[] {
  return [...actions.keys()].sort();
}

/**
 * Starts answering taps.
 *
 * ONE LISTENER, walking up from what was tapped — the same shape the engine's
 * delegation has, and for the same reason: the elements carrying these
 * attributes are drawn and re-drawn by producers, so a listener bound to a node
 * would be a listener bound to one render of it.
 *
 * IT READS THE ELEMENT'S OWN KEYS rather than asking the registry for each
 * name in turn: a tap is on the hot path of every gesture in the application,
 * and walking the registry per ancestor would make the cost grow with the
 * number of verbs the interface has.
 */
export function installVerbs(): void {
  installHeldControls({ names: () => [...actions.keys()].map(attributeOf), subjectOf });
  document.addEventListener("click", (event) => {
    let node = event.target as HTMLElement | null;
    if (turnedAlready(node)) {
      event.preventDefault();
      event.stopImmediatePropagation();
      return;
    }
    while (node !== null && node !== document.body) {
      for (const key of Object.keys(node.dataset)) {
        const verb = actions.get(key);
        if (verb === undefined) continue;
        // A MODIFIED CLICK ON A LINK IS THE BROWSER'S: a new tab, a new window. The verb answers the plain one.
        if (node.tagName === "A" && node.hasAttribute("href") && !plainClick(event)) return;
        // PROPAGATION STOPS HERE, so no other delegation walks this element
        // looking for a branch of its own. A verb answered twice acts twice,
        // and an undo that ran twice would put back something nobody removed.
        event.stopPropagation();
        // AND A VERB ON A LINK ANSWERS INSTEAD OF THE LINK. « The default is
        // left alone: these are `<button>`s outside a form » was true of every
        // verb this registry had until the frame's arrived — and the drawer's
        // entries are `<a>`s, which is why the engine's own delegation called
        // `preventDefault()` on them. Without it the browser followed the href,
        // the document reloaded, and the destination was replaced by the
        // opening page: measured on five drawer entries at once (`drawer.py`,
        // « page=acq drawer=False »). A `<button>` keeps its default, so focus
        // and the browser's own affordances are untouched.
        if (node.tagName === "A") event.preventDefault();
        answerTap(verb, node.dataset[key] ?? "", node, event.shiftKey === true);
        return;
      }
      // A FENCE: what holds this place does not answer a tap inside it (Découvrir's column, in a card that opens its
      // panel on a tap). The tap goes on to its target: a link still leaves, a button's own handler still runs.
      if (node.dataset.verbFence !== undefined) return;
      node = node.parentElement;
    }
  }, true);
  // SHIFT ON WHAT IS TICKED REACHES A RANGE OF IT, and never selects the words between the two.
  document.addEventListener("mousedown", (event) => {
    if (event.shiftKey && (event.target as Element | null)?.closest?.("[aria-checked], [aria-pressed]")) event.preventDefault();
  });
}
