// THE FILES A HELD MEDIUM'S FOLDERS HOLD, measured by the server on its disks.
//
// Two surfaces state a fact about them and features never import each other: the
// library's deletion confirmation says exactly what would be removed, and the
// media sheet says which file a film is filed as. Both used to compose the fact
// (a size as a multiple of a count, a name from the title); the server measures it,
// once, and both read the same answer.
//
// THE KEY IS UNDER THE SHEET'S ADDRESS (`/api/v1/media/<provider>/<id>/…`), like the
// seasons read, so what refreshes a sheet — a dispatch, a deletion, an acquired film —
// refreshes the files of that medium and no other.
import { hashKey } from "@tanstack/react-query";
import { read } from "./query-client";
import type { MediaRef } from "./membership";
import type { Schemas } from "./contract-schemas";
import { SHEETS_KEY } from "./query-keys";

/** What a deletion of one held medium would remove, as the server measured it. */
export type MediaFiles = Schemas["MediaFiles"];

/**
 * The files read for one medium, as a query the cache and a producer share.
 *
 * @param ref The medium's provider identity.
 * @returns The query's key and function.
 */
export function mediaFilesQuery(ref: MediaRef) {
  return {
    queryKey: [...SHEETS_KEY, ref.provider, ref.providerId, "files"] as const,
    queryFn: () =>
      read<MediaFiles>(
        `/api/v1/media/${encodeURIComponent(ref.provider)}/${encodeURIComponent(ref.providerId)}/files`,
      ),
  };
}

/**
 * Whether a files answer measured every folder the medium has, so its figures are totals.
 *
 * @param files The answer, or undefined when nothing was read.
 * @returns True only for an answer that left no folder unread.
 */
export function wholly(files: MediaFiles | undefined): files is MediaFiles {
  return files !== undefined && files.unread === 0;
}

/** The files reads of media whose deletion is under way or done, by hashed key. */
const leaving = new Set<string>();

/**
 * Stops a files read from being asked again, whatever asks: a deletion that is in flight or
 * confirmed leaves the sheet that holds it mounted for a moment, and the server's own
 * `LibraryItemsDeleted` event (or the deletion's invalidation) would refetch the read of a
 * folder that is gone — a 404 `media.not_found` in the console of a healthy deletion (dev audit 2,
 * E6). `enabled` is read at the moment of the invalidation, so a marked read is not active then.
 *
 * @param key The files read's query key.
 */
export function holdFilesRead(key: readonly unknown[]): void {
  leaving.add(hashKey(key));
}

/**
 * Lets a files read be asked again: the deletion kept the medium, or a sheet was opened afresh
 * on an address whose medium may be back.
 *
 * @param key The files read's query key.
 * @returns Whether the read had been held.
 */
export function releaseFilesRead(key: readonly unknown[]): boolean {
  return leaving.delete(hashKey(key));
}

/**
 * The files read of the medium a sheet shows, as the sheet observes it: asked only while the
 * sheet wants it and while no deletion has taken its medium.
 *
 * @param ref The medium's provider identity.
 * @param wanted Whether the sheet needs the read at all.
 * @returns The query, with its `enabled` rule.
 */
export function mediaFilesObserved(ref: MediaRef, wanted: boolean) {
  return {
    ...mediaFilesQuery(ref),
    enabled: (query: { queryKey: readonly unknown[] }) => wanted && !leaving.has(hashKey(query.queryKey)),
  };
}
