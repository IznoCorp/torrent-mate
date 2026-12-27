// WHETHER A FILM FOUND BY THE « + » SCREEN IS ALREADY ASKED FOR, by the card its request stands on.
//
// A request outlives its follow: a film taken leaves the followed list while its download waits, and its card in the
// search wore no mark — the panel offered « Ajouter » beside a sheet that said « téléchargée, non rangée ».
import { sharedQueryClient } from "../../lib/query-client";
import { liveCardOf } from "../../lib/film-request";
import { currentQueueQuery, type AcquisitionQueue } from "../../lib/queue";
import type { QueueCard } from "../../lib/engine-queue";
import type { SearchResult } from "./types";

/**
 * The live card of a film's request.
 *
 * A SERIES HAS NONE HERE: a season asked once does not make the series followed, and following it stays an act.
 *
 * @param result A search result.
 * @returns The card, or null for a series, a film the library holds, and a film nothing asks for.
 */
export function requestedAlready(result: SearchResult): QueueCard | null {
  if (result.kind !== "movie" || result.owned) return null;
  const queue = sharedQueryClient?.getQueryData<AcquisitionQueue>(currentQueueQuery().queryKey);
  return liveCardOf(queue, result.title, result.ids ?? undefined);
}
