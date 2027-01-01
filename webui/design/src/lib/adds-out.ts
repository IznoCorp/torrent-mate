// THE ADDS THAT ARE OUT: asked and not answered yet, or kept by the outbox until the network is back.
//
// WHEREVER THE ADD WAS MADE. The follows held list an add from the tap, before the server has answered it. Only the
// « + » screen's own adds were told apart: one made from a suggestion or from a sheet, then looked for there, read
// « already followed » while the server could still refuse it. The act itself (`follow-verbs.ts`) records them, once.
import { differentMedia } from "./held-identity";
import { baseTitle } from "./titles";

/** What names a medium, wherever it is offered. */
export type NamedMedium = {
  title: string; kind?: string | null; ids?: Record<string, number | string> | null; year?: number | string | null;
};

const asked = new Set<NamedMedium>();
const kept = new Set<NamedMedium>();

/**
 * Whether two sets of provider identifiers name one medium.
 *
 * @param one The first set.
 * @param other The second set.
 * @returns True or false where a provider names both; null where none does, and nothing can be said.
 */
function sameIdentity(one: NamedMedium["ids"], other: NamedMedium["ids"]): boolean | null {
  if (!one || !other) return null;
  const shared = Object.keys(one).filter((provider) => one[provider] != null && other[provider] != null);
  if (shared.length === 0) return null;
  return shared.some((provider) => String(one[provider]) === String(other[provider]));
}

/**
 * Whether two names are one medium's.
 *
 * THE KIND FIRST: a provider numbers its films and its series apart, so one number names two media. Then the identity,
 * where both sides name a common provider; the title, under any spelling of it, only where neither can say — and
 * where their years do not tell them apart.
 *
 * @param held The one held.
 * @param offered The one offered; one that says no kind is compared without it.
 * @returns True when they are one.
 */
export function isSameMedium(held: NamedMedium, offered: NamedMedium): boolean {
  if (offered.kind && (held.kind === "movie") !== (offered.kind === "movie")) return false;
  return sameIdentity(held.ids, offered.ids)
    ?? (baseTitle(held.title) === baseTitle(offered.title) && !differentMedia(held, offered));
}

/**
 * Records an add from its tap.
 *
 * @param medium The medium asked for.
 * @returns What says that it was answered, whatever the answer.
 */
export function addLeft(medium: NamedMedium): () => void {
  asked.add(medium);
  return () => void asked.delete(medium);
}

/**
 * Records an add the outbox keeps.
 *
 * @param medium The medium asked for.
 * @returns What says that it was sent.
 */
export function addKept(medium: NamedMedium): () => void {
  kept.add(medium);
  return () => void kept.delete(medium);
}

/**
 * Whether a medium's add was asked and nothing has answered it.
 *
 * @param medium The medium.
 * @returns True from the tap to the server's answer.
 */
export function isAddOut(medium: NamedMedium): boolean {
  return [...asked].some((one) => isSameMedium(one, medium));
}

/**
 * Whether a medium's add is kept by the outbox, to leave when the network is back.
 *
 * @param medium The medium.
 * @returns True until it is sent.
 */
export function isAddKept(medium: NamedMedium): boolean {
  return [...kept].some((one) => isSameMedium(one, medium));
}
