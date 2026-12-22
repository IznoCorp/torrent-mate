// design/src/app/input-modality.ts
// HOW THE READER LAST ASKED FOR SOMETHING: with a pointer, or with the keyboard.
//
// A layer that opens takes focus (`focus.ts`), and a script's `focus()` is drawn with the
// focus ring whenever nothing was focused before — which is the case after a tap on a card
// that is not a focus target. So « Retour » of a sheet opened by a tap wore the orange ring
// of a keyboard reader (dev pass 2026-12-22, N4). The ring is the keyboard reader's way of
// seeing where they are; a pointer reader did not ask for it. What decides is the last input.

/** The last kind of input the reader gave, or null before any. */
export type Modality = "pointer" | "keyboard" | null;

let last: Modality = null;

/** The attribute a control wears while it holds focus given on arrival to a pointer reader. */
export const POINTER_ARRIVAL = "data-pointer-arrival";

/**
 * Whether focus given by script, on a layer's arrival, is drawn with the ring.
 *
 * ONLY AFTER THE KEYBOARD: the ring answers « where is the focus? » for a reader who types.
 * After a pointer nobody asked it, and neither before any input (a page loaded cold, on a phone
 * above all, D-10 of the preprod reading, which reverses N4's « before any input it stays »):
 * no key was pressed, so no ring is owed. The focus still MOVES (a screen reader follows it);
 * the first key brings the ring back on the next control.
 *
 * @param modality The last input kind.
 * @returns True when the ring is drawn.
 */
export function arrivalFocusRings(modality: Modality): boolean {
  return modality === "keyboard";
}

/**
 * The last input kind seen.
 *
 * @returns The modality.
 */
export function lastModality(): Modality {
  return last;
}

let listening = false;

/**
 * Listens to the reader's inputs, in the capture phase so no handler can swallow one.
 * Idempotent per document: a second call adds nothing.
 */
export function installModality(): void {
  if (listening) return;
  listening = true;
  document.addEventListener("pointerdown", () => { last = "pointer"; }, true);
  document.addEventListener("keydown", () => { last = "keyboard"; }, true);
}
