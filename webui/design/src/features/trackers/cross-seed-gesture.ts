// How a cross-seed write is sent and said: the reads it moves, the words of its
// refusal, and the one path every gesture on a torrent's pairs goes through.
import i18next from "i18next";
import { panel, toast } from "../../lib/shell-doors";
import { HELD, send, sharedQueryClient } from "../../lib/query-client";
import { refusalCode, refusalWords } from "../../lib/refusal";
import { downloadsKey, mediaCrossSeedKey, obligationsKey, trackersKey } from "./queries";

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

/**
 * Why a gesture on a torrent's cross-seed was refused, in its code's words
 * (NE-DOIT-PAS-5). THE CLIENT'S TWO REFUSALS HAVE THEIR OWN here: the words
 * `refusals.download` gives them are a removal's.
 *
 * @param failure What the server answered.
 * @returns The sentence.
 */
function refusedWords(failure: unknown): string {
  const own = `verbs.crossSeed.refused.${refusalCode(failure)}`;
  return i18next.exists(own) ? i18next.t(own) : refusalWords(failure, "refusals.internal");
}

/**
 * Sends one gesture on a torrent's cross-seed and says what it came to: done,
 * held offline, or refused — never a success the server did not answer. The
 * reads are asked again after an answer, a refusal included: it may say the
 * pair moved. A HELD write has not left, and nothing is asked over it.
 *
 * @param method The method.
 * @param path The operation's address.
 * @param body What it sends, if anything.
 * @param done What is said of a success, from its answer.
 */
export async function gesture<Answer>(
  method: "POST" | "PUT" | "DELETE", path: string, body: unknown, done: (answer: Answer | undefined) => string,
): Promise<void> {
  let said: string;
  try {
    const answered = await send<Answer>(method, path, body);
    if (answered === HELD) {
      toast?.show({ message: say("held") });
      return;
    }
    said = done(answered);
  } catch (failure) {
    said = refusedWords(failure);
  }
  await refresh();
  toast?.show({ message: said });
}
