// How a cross-seed write is sent and said: the reads it moves, the words of its
// refusal, and the one path every gesture on a torrent's pairs goes through.
import i18next from "i18next";
import { panel, toast } from "../../lib/shell-doors";
import { HELD, send, sharedQueryClient } from "../../lib/query-client";
import { holdingOf } from "../../lib/write-holding";
import { refusalCode, refusalWords } from "../../lib/refusal";
import { downloadsKey, mediaCrossSeedKey, obligationsKey, trackersKey } from "./queries";
import type { Schemas } from "../../lib/contract-schemas";
import { whileTaken } from "../../lib/act-taken";

/** The settings catalogue's key. */
export const CATALOGUE_KEY = ["/api/v1/config/schema"];

/** Every read a cross-seed write moves: the summary, the entries, their obligations, the sheets, the settings. */
const MOVED = [trackersKey, downloadsKey, obligationsKey, mediaCrossSeedKey, CATALOGUE_KEY];

/**
 * The words of the cross-seed's confirmations, in the interface's language.
 *
 * @param key The sentence.
 * @param values What it names.
 * @returns The sentence.
 */
export function say(key: string, values: Record<string, string> = {}): string {
  return i18next.t(`verbs.crossSeed.${key}`, values);
}

/** Asks every read a cross-seed write moves again, so every reader agrees in one render. */
export async function refresh(): Promise<void> {
  await Promise.all(MOVED.map((queryKey) => sharedQueryClient?.invalidateQueries({ queryKey })));
  panel.redraw();
}

/** The publication's gestures and the draft's deletion, which word some refusals their own way (K7-G9, G16). */
export type RefusalContext = "refusedUpload" | "refusedSettle" | "refusedDiscard";

/**
 * Why a gesture on a torrent's cross-seed was refused, in its code's words
 * (NE-DOIT-PAS-5). THE CLIENT'S TWO REFUSALS HAVE THEIR OWN here: the words
 * `refusals.download` gives them are a removal's. And a code two gestures share
 * — a duplicate, the engine off — says which of the two was refused.
 *
 * @param failure What the server answered.
 * @param context The publication's gesture, when it is one.
 * @returns The sentence.
 */
export function refusedWords(failure: unknown, context?: RefusalContext): string {
  const code = refusalCode(failure);
  const own = [context, "refused"].filter((kind) => kind !== undefined)
    .map((kind) => `verbs.crossSeed.${kind}.${code}`).find((key) => i18next.exists(key));
  return own === undefined ? refusalWords(failure, "refusals.internal") : i18next.t(own);
}

/**
 * Whether a failure is a server's answer, rather than a network that gave none.
 *
 * @param failure What was thrown.
 * @returns True when it carries a status.
 */
export function answeredBy(failure: unknown): boolean {
  return typeof (failure as { status?: unknown } | null)?.status === "number";
}

/**
 * Sends one gesture on a torrent's cross-seed and says what it came to: done,
 * held offline, or refused — never a success the server did not answer. The
 * reads are asked again after an answer, a refusal included: it may say the
 * pair moved. A HELD write has not left, and nothing is asked over it.
 *
 * A PUBLICATION'S GESTURE LEAVES NOW OR NOT AT ALL (K7-G7): the table says so
 * (`lib/write-holding.ts`), and it is never kept to leave later by itself.
 * Offline it is not sent, and said so; sent and left without an answer, its
 * outcome is unknown, and said so (NE-DOIT-PAS-1).
 *
 * @param method The method.
 * @param path The operation's address.
 * @param body What it sends, if anything.
 * @param done What is said of a success, from its answer.
 * @param options The gesture whose words a refusal takes, and the control tapped when it is still on screen.
 */
export async function gesture<Answer>(
  method: "POST" | "PUT" | "DELETE", path: string, body: unknown, done: (answer: Answer | undefined) => string,
  options: { refusals?: RefusalContext; control?: Element | null } = {},
): Promise<void> {
  // TAKEN AT THE TAP (the operator, 2026-12-26): said in progress until the answer is, and the same gesture
  // made again meanwhile asks nothing.
  await whileTaken(`${method} ${path} ${JSON.stringify(body ?? null)}`, say("going"), options.control,
    () => gestureTaken(method, path, body, done, options));
}

/**
 * Sends a gesture already taken, and says what it came to.
 *
 * @param method The method.
 * @param path The operation's address.
 * @param body What it sends, if anything.
 * @param done What is said of a success, from its answer.
 * @param options The gesture whose words a refusal takes.
 */
async function gestureTaken<Answer>(
  method: "POST" | "PUT" | "DELETE", path: string, body: unknown, done: (answer: Answer | undefined) => string,
  options: { refusals?: RefusalContext },
): Promise<void> {
  const { refusals } = options;
  const neverHeld = holdingOf(method, path, body) === "never";
  // READ BEFORE THE SENDING: afterwards, being offline says nothing of what left.
  if (neverHeld && globalThis.navigator?.onLine === false) {
    toast?.show({ message: say("uploadOffline") });
    return;
  }
  let said: string;
  try {
    const answered = await send<Answer>(method, path, body);
    if (answered === HELD) {
      toast?.show({ message: say("held") });
      return;
    }
    said = done(answered);
  } catch (failure) {
    if (neverHeld && !answeredBy(failure)) {
      // It may have reached the server: the row says which.
      toast?.show({ message: say("uploadNoAnswer") });
      await refresh();
      return;
    }
    said = refusedWords(failure, refusals);
  }
  await refresh();
  toast?.show({ message: said });
}

/**
 * An origin entry and its pairs, as held.
 *
 * @param downloads The client's entries.
 * @param infoHash The origin's hash.
 * @returns The origin — on a tracker, or on none of the configured ones — or
 *     undefined when the client no longer holds it.
 */
export function originOf(downloads: Schemas["Downloads"], infoHash: string): Schemas["Download"] | undefined {
  return downloads.downloads.find((entry) => entry.infoHash === infoHash && entry.crossSeed !== null);
}
