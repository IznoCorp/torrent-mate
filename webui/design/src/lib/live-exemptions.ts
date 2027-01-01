// The server reads no event refreshes, each with why.
//
// EVERY OTHER READ HAS A LIVE RULE (`features/*/live.ts`): a read added to the contract with neither fails
// `tests/http_v1/test_live_reads.py`, so no screen is left standing on what it said when it was opened.

/** What a person typed asks it. */
const QUESTION = "asked by what the person typed: refreshed under them, it would move the results they are choosing from";

/** The contract's reads that nothing refreshes by itself, by address. */
export const READS_WITHOUT_EVENTS: Readonly<Record<string, string>> = {
  "/api/v1/acquisition/search": QUESTION,
  "/api/v1/acquisition/search/by-id": QUESTION,
  "/api/v1/acquisition/rules/subjects": QUESTION,
  "/api/v1/acquisition/rules/preview": QUESTION,
  "/api/v1/acquisition/followed/estimate": "what the follows asked about would download, said as their confirmation opens: moved under it, it would change what is being confirmed",
  "/api/v1/acquisition/followed/{followedId}/profile": "what an add would join, asked as its form opens: moved under them, it would change the choices being made",
  "/api/v1/library/identity": "it searches the providers, and what it showed is what the correction is checked against",
  "/api/v1/library/deletion-preview": "what it listed is what the deletion is checked against: a changed folder is refused, never swapped under the confirmation",
  "/api/v1/library/off-catalogue/{fileId}/correction": "what it listed is what the correction is checked against",
  "/api/v1/config/restart-web": "the work under way, asked as the restart's question opens",
  "/api/v1/config/files": "no screen reads it: the settings come with their file, and the restart's banner names the files",
  "/api/v1/staging/destinations": "the folders a staged file may go to, a setting, asked as the choice opens",
  "/api/v1/staging/media/{mediaId}/copies": "no screen reads it",
  "/api/v1/library/recent": "no screen reads it: « Récents » is the listing's own order",
  "/api/v1/media/{provider}/{providerId}/poster": "an image, whose address changes with it",
  "/api/v1/playback/viewings/{viewingId}/poster": "an image, of one viewing",
  "/api/v1/media/{provider}/{providerId}/episodes/{season}/{episode}/still": "an image, of one episode",
  "/api/v1/torrents/{infoHash}/cross-seed/{tracker}/upload": "what an upload would send, prepared as its panel opens",
  "/api/v1/notifications/web-config": "the push service's public address, read as a device registers",
  "/api/v1/health": "no screen reads it: the page's update check reads `/build.json`",
  "/api/v1/version": "no screen reads it",
};

/** Each of those addresses as a cached read spells it, its parameters filled. */
const EXEMPTED = new RegExp(`^(?:${
  Object.keys(READS_WITHOUT_EVENTS)
    .map((address) => address.split(/\{\w+\}/).map((part) => part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("[^/]+"))
    .join("|")
})$`);

/**
 * Whether nothing refreshes a cached read by itself, not even when events were lost.
 *
 * @param key Its key, whose first part is its address.
 * @returns Whether the table above holds it.
 */
export function isWithoutEvents(key: readonly unknown[]): boolean {
  return typeof key[0] === "string" && EXEMPTED.test(key[0]);
}
