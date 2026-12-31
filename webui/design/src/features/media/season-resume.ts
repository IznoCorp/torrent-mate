// « Reprendre » — wait again for the episodes of one season a person stopped waiting for.
//
// « Ne plus attendre cet épisode » leaves a mark the engine reads: the episode is neither detected, searched nor
// taken again. The mark is taken back HERE, on the season's row of the follow's panel, where the season says how
// many of its episodes are set aside. The server's `resumeSeason` deletes the season's marks and primes the follow:
// its detection asks again for what is still missing. Nothing is destroyed, so nothing is confirmed.
//
// THE ACT RETURNS ITS PROMISE: the tap registry's `runVerb` holds the button busy until it settles, so a second
// tap sends nothing.
import type { QueryClient } from "@tanstack/react-query";
import i18next from "i18next";
import { HELD, isRequestFailure, send } from "../../lib/query-client";
import { panel, toast } from "../../lib/shell-doors";
import { followSegment } from "../../lib/follow-key";
import { refusalWords } from "../../lib/refusal";
import { completenessQuery } from "../../lib/season-rows";
import { FOLLOWS_KEY, QUEUE_KEY } from "../../lib/query-keys";

/** The reads the act moves beside the follow's completeness. */
const MOVED = [FOLLOWS_KEY, QUEUE_KEY];

/**
 * Takes back what was set aside in one season, then says it — or says it is held, refused, or failed.
 *
 * @param client The cache the panel reads.
 * @param title The followed show, for the words said of it and for its completeness read.
 * @param season The season's number.
 * @param key The follow's key, null where the follow serves no identity: the act is then refused, and said.
 */
export async function resumeSeason(client: QueryClient, title: string, season: number, key: string | null): Promise<void> {
  const say = (word: string) => i18next.t(`verbs.media.seasonResume.${word}`, { title, season });
  if (key === null) return void toast?.show({ message: say("refused") });
  try {
    const answer = await send("DELETE", `/api/v1/acquisition/followed/${followSegment(key)}/seasons/${season}/set-aside`);
    // HELD: the outbox keeps the act; the episodes stay set aside until it is sent.
    if (answer === HELD) return void toast?.show({ message: say("held") });
  } catch (error) {
    if (isRequestFailure(error)) {
      return void toast?.show({ message: refusalWords(error, "verbs.media.seasonResume.refused") });
    }
    // NO ANSWER: the act may still have reached the server, so the reads are marked stale.
    console.warn("resuming a season failed without an answer", error);
    await client.invalidateQueries({ queryKey: completenessQuery(title).queryKey, refetchType: "none" });
    return void toast?.show({ message: say("failed") });
  }
  await client.invalidateQueries({ queryKey: completenessQuery(title).queryKey });
  for (const queryKey of MOVED) await client.invalidateQueries({ queryKey });
  panel?.redraw();
  toast?.show({ message: say("done") });
}
