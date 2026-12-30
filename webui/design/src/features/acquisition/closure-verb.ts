// « Marquer comme vu » — a closed tunnel read, once (Q8, Q9; maquette-blocked §
// 1.5, § 1.6). DECIDED 2: an act of the card's panel, never a « × » on the card.
//
// OPTIMISTIC, AND HONEST ABOUT A REFUSAL (NE-DOIT-PAS-5): the card leaves every
// list at once, the panel closes, and the mark is sent; a layer that refuses
// puts the card back where it stood and the message says it was not marked. A
// held send (offline) has not failed: the card stays gone, the outbox says it
// has not left yet. Seen is the ENGINE's, ONE MARK FOR EVERYBODY (operator, 2026-12-30): the queue
// asked again serves it among its `closed`, for every account, and its journey stays read from there.
import i18next from "i18next";
import { registerVerb } from "../../lib/verbs";
import { panel, toast } from "../../lib/shell-doors";
import { sayWriteHeld } from "../../lib/say-write-failure";
import { HELD, send, sharedQueryClient } from "../../lib/query-client";
import { journeyAddress } from "../../lib/queue";
import { idOn } from "../../lib/act-ids";
import { onEachList } from "../../lib/card-lists";
import type { Schemas } from "../../lib/contract-schemas";

/** The queue's reads, in every world the cache holds one for. */
const QUEUE = ["/api/v1/acquisition/to-handle"];

type Queue = Partial<Record<string, Schemas["QueueCard"][]>>;

/**
 * Moves one closed tunnel's card out of every list of every queue read held, to the settled ones.
 *
 * ONLY THE CLOSED ONE: a medium that came back has a new card under the same
 * key, and that card stays (Q8). ITS JOURNEY MAY BE OPEN UNDER THE TAP: kept among the `closed`, it goes on being read.
 *
 * @param journeyId The closed tunnel's own journey key — the key its act carried.
 * @returns What the cache held before, to put back on a refusal.
 */
function takeOut(journeyId: string): [readonly unknown[], Queue | undefined][] {
  const held = sharedQueryClient?.getQueriesData<Queue>({ queryKey: QUEUE }) ?? [];
  for (const [key, queue] of held) {
    if (queue === undefined) continue;
    const isIt = (card: Schemas["QueueCard"]) => card.closure != null && card.journeyId === journeyId;
    const settled: Schemas["QueueCard"][] = [];
    const left = onEachList<Schemas["QueueCard"], Queue>(queue, (cards) => {
      settled.push(...cards.filter(isIt));
      return cards.filter((card) => !isIt(card));
    });
    // SETTLED, IT IS FOUND AGAIN among the closed ones, once.
    sharedQueryClient?.setQueryData<Queue>(key, { ...left, closed: [...settled.slice(0, 1), ...(left.closed ?? [])] });
  }
  return held;
}

/**
 * Marks one closed tunnel seen, for every account.
 *
 * @param subject The medium's title, for the words said of it — the act's words, never decoded from an id.
 * @param journeyId The closed tunnel's journey key, as the act carried it (K4b-G1): the card's own, so a
 *   fresh tunnel of the same acquisition is never the one marked.
 */
async function markSeen(subject: string, journeyId: string | null): Promise<void> {
  const before = journeyId === null ? [] : takeOut(journeyId);
  panel?.close();
  try {
    if (journeyId === null) throw new Error("no journey answers to that act");
    const outcome = await send("POST", journeyAddress(journeyId, "closure/seen"));
    if (outcome === HELD) return sayWriteHeld();
    // THE MARK IS CONFIRMED ONCE THE SERVER HAS TAKEN IT (row 869, § 8): the card left at once, and a card that
    // vanishes with no word read as lost. A held mark is not said done — the outbox says it has not left.
    await sharedQueryClient?.invalidateQueries({ queryKey: QUEUE });
    toast?.show({ message: i18next.t("verbs.acquisition.closureSeen", { title: subject }) });
  } catch {
    for (const [key, queue] of before) sharedQueryClient?.setQueryData(key, queue);
    toast?.show({
      message: i18next.t("verbs.acquisition.closureSeenRefused", { title: subject }),
    });
  }
}

registerVerb("closure-seen", (subject, element) => markSeen(subject, idOn(element, "journeyId")));
