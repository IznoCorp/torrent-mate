// What the download client was able to say, told apart from what it holds.
//
// AN ANSWER WITH NO CLIENT BEHIND IT carries an empty list, which is no list: read as one, it said « 0 », a torrent gone
// that was not, and no cross-seed running where ten were.
import { CancelledError, type QueryClient } from "@tanstack/react-query";
import i18next from "i18next";
import type { Schemas } from "./contract-schemas";
import { DOWNLOADS_KEY } from "./query-keys";
import { toast } from "./shell-doors";

/**
 * The entries the client listed.
 *
 * @param downloads The server's answer, if it came.
 * @returns Them, or undefined while nobody knows them: not read yet, or the client did not answer.
 */
export function listedEntries(downloads: Schemas["Downloads"] | undefined): Schemas["Download"][] | undefined {
  return downloads === undefined || downloads.clientAvailable === false ? undefined : downloads.downloads;
}

/**
 * The client's entries an act stands on: what the cache holds, asked afresh before the act is refused for its silence.
 *
 * @param client The cache.
 * @param ask How the downloads are read.
 * @returns The answer of a client that did answer.
 * @throws CancelledError Silently, once the reason is said: the client is silent still, or switched off.
 */
export async function askListed(
  client: QueryClient, ask: () => Promise<Schemas["Downloads"]>,
): Promise<Schemas["Downloads"]> {
  const query = { queryKey: DOWNLOADS_KEY, queryFn: ask };
  let downloads = await client.ensureQueryData(query);
  // SILENT A MOMENT AGO is not silent now: the client may be back, and the screen not told yet.
  if (listedEntries(downloads) === undefined && !downloads.clientOff) {
    // THE READ ITSELF FAILED: the client is as unknown as it was, and the act is refused for it.
    const silent = downloads;
    downloads = await client.fetchQuery({ ...query, staleTime: 0 }).catch((failure: unknown) => {
      if (failure instanceof CancelledError) throw failure;
      return silent;
    });
  }
  if (listedEntries(downloads) !== undefined) return downloads;
  toast?.show({ message: i18next.t(`screens.torrents.${downloads.clientOff ? "clientOff" : "clientUnavailableAct"}`) });
  throw new CancelledError({ silent: true });
}
