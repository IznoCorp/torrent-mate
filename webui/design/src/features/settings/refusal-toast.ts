// The refusal of a text typed in a setting's panel: said at its field, said in a toast, and its leaving.
//
// A REFUSAL IS ABOUT THE TEXT THAT WAS REFUSED. Left on screen over the next value, « Cette valeur ne peut pas être
// inférieure à 1. Rien n'a été retenu. » read above « modifié, pas encore écrit · Nouvelle valeur 80 » (preprod
// reading, 2026-12-26): two sentences that contradict each other. It leaves when the field is typed in again, when a
// value is taken or when the panel is left — and the toast only if it is still this one's message.
//
// AND IT STAYS AS LONG AS THAT TEXT DOES. The toast alone said it, and left after six seconds over a field that still
// held the refused text: whoever looked away found a value nothing said anything of.
import { toast } from "../../lib/shell-doors";
import { store } from "../../lib/store-access";

let said: { identifier: string; message: string } | null = null;

/**
 * Says why a typed text was not kept.
 *
 * @param identifier The setting's `<file>:<key>`: the field the sentence is said at.
 * @param message The sentence.
 */
export function sayRefusal(identifier: string, message: string): void {
  said = { identifier, message };
  toast?.show({ message });
  store.touch();
}

/** Takes the refusal off its field, and off the screen when it is still what the toast says. */
export function dropRefusal(): void {
  if (said === null) return;
  const up = toast?.read?.();
  if (up?.shown === true && up.message?.message === said.message) toast?.hide();
  said = null;
  store.touch();
}

/**
 * Why the text a setting's field holds was refused.
 *
 * @param identifier The setting's `<file>:<key>`.
 * @returns The sentence, or null while nothing in it was refused.
 */
export function refusalAt(identifier: string): string | null {
  return said?.identifier === identifier ? said.message : null;
}
