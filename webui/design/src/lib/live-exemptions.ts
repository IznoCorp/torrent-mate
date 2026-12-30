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
  "/api/v1/library/identity": "it searches the providers, and what it showed is what the correction is checked against",
  "/api/v1/library/deletion-preview": "what it listed is what the deletion is checked against: a changed folder is refused, never swapped under the confirmation",
  "/api/v1/library/off-catalogue/{fileId}/correction": "what it listed is what the correction is checked against",
  "/api/v1/config/restart-web": "the work under way, asked as the restart's question opens",
  "/api/v1/config/files": "no screen reads it: the settings come with their file, and the restart's banner names the files",
  "/api/v1/staging/destinations": "the folders a staged file may go to, a setting, asked as the choice opens",
  "/api/v1/staging/media/{mediaId}/copies": "no screen reads it",
  "/api/v1/library/recent": "no screen reads it: « Récents » is the listing's own order",
  "/api/v1/media/{provider}/{providerId}/poster": "an image, whose address changes with it",
  "/api/v1/torrents/{infoHash}/cross-seed/{tracker}/upload": "what an upload would send, prepared as its panel opens",
  "/api/v1/notifications/web-config": "the push service's public address, read as a device registers",
  "/api/v1/health": "no screen reads it: the page's update check reads `/build.json`",
  "/api/v1/version": "no screen reads it",
};
