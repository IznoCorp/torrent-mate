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
import { read } from "./query-client";
import type { MediaRef } from "./membership";
import type { Schemas } from "./contract-schemas";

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
    queryKey: ["/api/v1/media", ref.provider, ref.providerId, "files"] as const,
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
