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

/** The root's attribute naming the last input kind: `styles/base.css` withholds the ring from a pointer reader. */
export const INPUT_ATTRIBUTE = "data-input";

// A key that only changes what another does: alone, it asks for nothing.
const MODIFIERS: ReadonlySet<string> = new Set(["Shift", "Control", "Alt", "AltGraph", "Meta", "CapsLock"]);

/**
 * Whether a key takes a pointer reader to the keyboard: it moves through the page, or jumps to the search.
 * Escape, Enter or a shortcut after a click move nowhere, and leave the reader with the pointer.
 *
 * @param key The key, as the event names it.
 * @returns True for Tab, an arrow and « / ».
 */
function movesByKeyboard(key: string): boolean {
  return key === "Tab" || key === "/" || key.startsWith("Arrow");
}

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
  const record = (modality: Modality & string) => {
    last = modality;
    document.documentElement.setAttribute(INPUT_ATTRIBUTE, modality);
  };
  document.addEventListener("pointerdown", () => record("pointer"), true);
  document.addEventListener("keydown", (event) => {
    const { key } = event as KeyboardEvent;
    if (MODIFIERS.has(key) || (last === "pointer" && !movesByKeyboard(key))) return;
    record("keyboard");
  }, true);
}
