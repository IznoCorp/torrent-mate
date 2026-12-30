// The acts a tap began and the server has not answered yet.
//
// « Clic sur validé rien ne se passe on ne sait pas si ça valide » (the operator, preprod, 2026-12-26): a control
// that writes kept its idle face while its write was out, so the press read as one not taken, and a second press
// sent the write twice. An act is IN FLIGHT from its tap to its answer: its control reads it (busy, with words),
// a second tap of it is refused here, and it leaves the flight whatever the answer — a failure gives the control
// back. The second tap of one gesture may land just after a fast answer: the same variant is refused a moment longer
// (`one-gesture.ts`).
//
// ONE STORE FOR EVERY SURFACE. A panel's producer reads `flightOf` (it is no component), a component reads
// `useFlights`; both see the same acts, so a lever and the sheet that repeats it cannot disagree.
import { useSyncExternalStore } from "react";

import { forgetGestures, isHeld, onceAGesture } from "./one-gesture";

/** What `fly` answers for a tap whose act is already out: nothing was asked. */
export const IN_FLIGHT: unique symbol = Symbol("act already in flight");

let flights: ReadonlyMap<string, string> = new Map();
const listeners = new Set<() => void>();

/**
 * Replaces the flights and tells whoever draws them.
 *
 * @param next The acts in flight from now on.
 */
function settle(next: ReadonlyMap<string, string>): void {
  flights = next;
  for (const listener of listeners) listener();
}

/**
 * Which of an act's variants is in flight.
 *
 * @param act The act's name: one name for the controls that must not be pressed together.
 * @returns The variant asked (which lever, which role), or undefined when the act is at rest.
 */
export function flightOf(act: string): string | undefined {
  return flights.get(act);
}

/** Whether any act is in flight. */
export function anyFlight(): boolean {
  return flights.size > 0;
}

/**
 * Follows the flights from outside a component.
 *
 * @param listener Called each time an act takes off or lands.
 * @returns What stops the following.
 */
export function watchFlights(listener: () => void): () => void {
  listeners.add(listener);
  return () => void listeners.delete(listener);
}

/**
 * The acts in flight, for a component: it is drawn again when one takes off or lands.
 *
 * @returns Each act in flight and its variant.
 */
export function useFlights(): ReadonlyMap<string, string> {
  return useSyncExternalStore(watchFlights, () => flights, () => flights);
}

/**
 * Runs one act, in flight from now until it settles; a tap while it is out, or that ends the same gesture, asks nothing.
 *
 * @param act The act's name.
 * @param variant Which of its variants this tap asks.
 * @param run The act itself.
 * @returns What the act answered, or `IN_FLIGHT` when it was already out, or just answered, and nothing was run.
 * @throws What the act raised, once it has left the flight.
 */
export async function fly<Answer>(act: string, variant: string, run: () => Promise<Answer>): Promise<Answer | typeof IN_FLIGHT> {
  const gesture = `flight:${act}|${variant}`;
  if (flights.has(act) || isHeld(gesture)) return IN_FLIGHT;
  settle(new Map(flights).set(act, variant));
  try {
    return await onceAGesture(gesture, run) as Answer;
  } finally {
    const rest = new Map(flights);
    rest.delete(act);
    settle(rest);
  }
}

/** Forgets every flight: a test starts from rest. */
export function forgetFlights(): void {
  forgetGestures();
  settle(new Map());
}
