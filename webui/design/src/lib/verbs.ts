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
import { panel, toast } from "./shell-doors";

/** What answers a tap on one verb. */
// AN ACT THAT IS STILL OUT WHEN IT RETURNS hands its promise back: the registry holds the control tapped until
// it settles (`runVerb`). An act that answers at once (a panel opened, a filter applied) returns nothing.
type VerbAction = (value: string, element: HTMLElement) => void | Promise<unknown>;

/**
 * Whether a control leaves the screen with its own tap: its panel closed, or its swipe row came back to rest.
 *
 * @param element The control, read before its act.
 * @returns What tells it, asked once the act ran.
 */
function leavesWithTap(element: HTMLElement): () => boolean {
  const inPanel = element.closest?.("#sheet") != null;
  const inSwipeRow = element.closest?.('[data-part="swipe/action"]') != null;
  return () => inSwipeRow || (inPanel && panel?.isOpen?.() !== true);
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
 */
export function runVerb(act: VerbAction, value: string, element: HTMLElement): void {
  if (element.getAttribute(BUSY) === "true") return;
  const before = toast?.read?.();
  const outcome = sayUnderWay(element.textContent ?? "", () => act(value, element), leavesWithTap(element));
  if (!(outcome instanceof Promise)) return;
  dropOutdated(before);
  const release = holdControl(element);
  void outcome.then(release, release);
}

const actions = new Map<string, VerbAction>();

// The `dataset` key for an attribute name, which is what a DOM element is read
// through: `data-journey-requeue` arrives as `journeyRequeue`. Computed rather
// than declared twice, so the two spellings of one name cannot drift.
function keyForAttribute(name: string): string {
  return name.replace(/-([a-z])/g, (_whole, letter: string) =>
    letter.toUpperCase());
}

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
 */
export function registerVerb(name: string, act: VerbAction): void {
  actions.set(keyForAttribute(name), act);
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
  // THE SEAM A RULE READS THE REGISTRY THROUGH, filled here because this is
  // where the registry starts answering. `registeredVerbNames` said in its own
  // docstring that it was « published for the rule that reads the seam from
  // outside » and it was exported and called by NOBODY — a seam nothing reaches
  // is a seam that does not exist, and the first rule to want it (R171, holding
  // that `data-rescrape` is answered HERE and no longer by the dying engine)
  // found nothing to ask.
  verbNames = registeredVerbNames;
  document.addEventListener("click", (event) => {
    let node = event.target as HTMLElement | null;
    while (node !== null && node !== document.body) {
      for (const key of Object.keys(node.dataset)) {
        const act = actions.get(key);
        if (act === undefined) continue;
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
        runVerb(act, node.dataset[key] ?? "", node);
        return;
      }
      node = node.parentElement;
    }
  }, true);
}

declare global {
  interface Window {
    /** Every verb the registry answers, for a rule reading it from outside. */
    __verbNames?: () => string[];
  }
}

/** The registry's names, once it answers — published by the harness as `window.__verbNames`. */
export let verbNames: Window["__verbNames"];
