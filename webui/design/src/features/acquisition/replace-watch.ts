// What « Chercher une autre version » came to: the search it started, or why none did and when one will.
//
// THE FILES GO FIRST, in the journey's own turn, and the search is asked once they have: the tap's answer cannot name it.
// The journey then says it, beside the block answered, and the search is followed as « Chercher maintenant » 's is.
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";
import type { Schemas } from "../../lib/contract-schemas";
import type { QueueCard } from "../../lib/engine-queue";
import { askedHere, keepAsked, sayAsked, takeAsked, type AskedReplacement } from "../../lib/asked-outcomes";
import { momentOf } from "../../lib/clock";
import { read } from "../../lib/query-client";
import { journeyAddress, servedCardOfJourney } from "../../lib/queue";
import { refusalWords } from "../../lib/refusal";
import { followSearch } from "../../lib/search-outcome";
import { baseTitle } from "../../lib/titles";
import { watchForReblock } from "./journey-reblock";
import { stoppedAgain } from "./relaunch-watch";
import { stoppedAt } from "./todo-order";
import { QUEUE_KEY } from "../../lib/query-keys";

type SearchAsked = Schemas["SearchAsked"];

/** The refusals whose own words say when the search will run: no pass takes the medium before. */
const SAYS_WHEN: readonly string[] = ["follow.paused", "follow.not_released"];

/**
 * What the search of a journey's answer was answered, from the journey itself.
 *
 * @param journeyId The journey's key.
 * @returns It; undefined while none was asked.
 */
async function searchOf(journeyId: string): Promise<SearchAsked | undefined> {
  const ladder = await read<Schemas["JourneyStage"][]>(journeyAddress(journeyId));
  return ladder.flatMap((rung) => rung.blocks ?? []).filter((block) => block.search !== undefined).at(-1)?.search;
}

/**
 * Why the search did not start, and when one will.
 *
 * @param title The medium.
 * @param code The refusal's code.
 * @returns The sentences.
 */
async function notSearched(title: string, code: string): Promise<string> {
  const why = refusalWords({ code }, "refusals.internal");
  const said = i18next.t("verbs.audio.searchNotStarted", { title: baseTitle(title), why });
  if (SAYS_WHEN.includes(code)) return said;
  // THE PASS THAT TAKES IT, the request waiting like any other; unread, nothing is promised.
  const next = await read<{ nextSearch: string | null }>("/api/v1/acquisition/status").catch(() => undefined);
  if (next === undefined) return said;
  return `${said} ${next.nextSearch === null ? i18next.t("verbs.audio.searchUnplanned")
    : i18next.t("verbs.audio.searchNext", { when: momentOf(new Date(next.nextSearch).getTime() / 1000) })}`;
}

/**
 * Says what the search was answered, and follows it where it runs.
 *
 * @param journeyId The journey's key.
 * @param title The medium.
 * @param search What was answered.
 */
async function saySearch(journeyId: string, title: string, search: SearchAsked): Promise<void> {
  const { runUid, refused } = search;
  if (runUid === null) {
    const words = await notSearched(title, refused ?? "internal");
    return sayAsked(journeyId, () => words);
  }
  sayAsked(journeyId, () => i18next.t("verbs.acquisition.searchQueued", { title: baseTitle(title) }));
  // ANOTHER TAB may have taken it up already, and said it.
  if (askedHere(runUid)) return;
  keepAsked(runUid, { kind: "search", title });
  await followSearch(runUid, title);
}

/**
 * Watches one release set aside until its search is asked, and says it.
 *
 * @param client The cache the surfaces read.
 * @param journeyId The journey's key.
 * @param asked The answer.
 * @param arrived Whether the page has just loaded, and the search may have been asked before it.
 */
export function followReplacement(client: QueryClient, journeyId: string, asked: AskedReplacement, arrived: boolean): void {
  let card: QueueCard | undefined;
  let search: SearchAsked | undefined;
  watchForReblock({
    key: journeyId,
    after: asked.after,
    lookNow: arrived,
    // A SEASON PACK GOES ON with its other episodes: its search is asked long before its filing ends.
    alsoAt: ["TunnelProgressed"],
    reread: async () => {
      await client.refetchQueries({ queryKey: QUEUE_KEY });
      card = await servedCardOfJourney(journeyId);
      // AFTER THE CARD: once it is gone, what the journey says is final.
      search = await searchOf(journeyId);
      return search !== undefined || card === undefined || card.closure != null ? null : stoppedAt(card);
    },
    said: () => {
      const now = card;
      if (now !== undefined) sayAsked(journeyId, () => stoppedAgain(asked.was, now));
    },
    underWay: () => search === undefined && card !== undefined && card.closure == null,
    ended: () => {
      if (search === undefined) takeAsked(journeyId);
      else void saySearch(journeyId, asked.title, search);
    },
  });
}
