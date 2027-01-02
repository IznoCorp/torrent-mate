// What the download client was able to say, told apart from what it holds.
//
// AN ANSWER WITH NO CLIENT BEHIND IT carries an empty list, which is no list: read as one, it said « 0 », a torrent gone
// that was not, and no cross-seed running where ten were.
import { CancelledError } from "@tanstack/react-query";
import i18next from "i18next";
import type { Schemas } from "./contract-schemas";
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
 * Lets an act go on only over a list the client gave; else says why it cannot, and ends it there.
 *
 * @param downloads The server's answer.
 * @returns It, when the client answered.
 * @throws CancelledError Silently, once the reason is said.
 */
export function needsListed(downloads: Schemas["Downloads"]): Schemas["Downloads"] {
  if (listedEntries(downloads) !== undefined) return downloads;
  toast?.show({ message: i18next.t(`screens.torrents.${downloads.clientOff ? "clientOff" : "clientUnavailableAct"}`) });
  throw new CancelledError({ silent: true });
}
