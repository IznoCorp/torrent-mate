// A control held while an act is out: busy, and disabled where it can be.
//
// ONE HOLD FOR EVERY ACT THAT HOLDS A CONTROL. The tap registry holds the control tapped while its act's promise
// is out (`lib/verbs.ts`, `runVerb`); an act said taken with its standing words holds the same control
// (`lib/act-taken.ts`). Both go through here, so a control held by the two is drawn busy once and given back
// once, as it was before the first of them, when the last of them ends.
//
// IT NAMES NO DOMAIN, and imports nothing: a test that replaces the registry still holds a real control.

/** The attribute a control wears while its act is out. */
export const BUSY = "aria-busy";

/** The controls held, each with how many acts hold it and how it was drawn before the first. */
const held = new WeakMap<Element, { acts: number; wasDisabled: boolean | undefined }>();

/**
 * Holds a control while an act is out: busy, and disabled where it can be.
 *
 * @param control The control: a button or an input is disabled too, a row or a link is only marked busy.
 * @returns What gives the control back; calling it again does nothing.
 */
export function holdControl(control: Element): () => void {
  const element = control as Element & { disabled?: boolean };
  let hold = held.get(element);
  if (hold === undefined) {
    hold = { acts: 0, wasDisabled: typeof element.disabled === "boolean" ? element.disabled : undefined };
    held.set(element, hold);
    element.setAttribute(BUSY, "true");
    if (hold.wasDisabled === false) element.disabled = true;
  }
  hold.acts += 1;
  const mine = hold;
  let given = false;
  return () => {
    if (given) return;
    given = true;
    mine.acts -= 1;
    if (mine.acts > 0) return;
    held.delete(element);
    element.removeAttribute(BUSY);
    if (mine.wasDisabled === false) element.disabled = false;
  };
}
