// The refusal a setting's panel says, and its leaving.
//
// A REFUSAL IS ABOUT THE TEXT THAT WAS REFUSED. Left on screen over the next value, « Cette valeur ne peut pas être
// inférieure à 1. Rien n'a été retenu. » read above « modifié, pas encore écrit · Nouvelle valeur 80 » (preprod
// reading, 2026-12-26): two sentences that contradict each other. It leaves when the field is typed in again or
// when a value is taken — and only if it is still the message on screen: another one is not this module's.
import { toast } from "../../lib/shell-doors";

let said: string | null = null;

/**
 * Says why a typed text was not kept.
 *
 * @param message The sentence.
 */
export function sayRefusal(message: string): void {
  said = message;
  toast?.show({ message });
}

/** Takes the refusal off the screen, when it is still what the screen says. */
export function dropRefusal(): void {
  if (said === null) return;
  const up = toast?.read?.();
  if (up?.shown === true && up.message?.message === said) toast?.hide();
  said = null;
}
