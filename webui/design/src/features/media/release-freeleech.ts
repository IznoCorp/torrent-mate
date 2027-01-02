// WHETHER THE RELEASE TAKEN FOR A FILM WAS FREELEECH, for its sheet (the film journey).
//
// The download client's entry serves it (`Download.freeleech`: what its tracker stated when the grab that took
// it searched again), and the torrent's card and panel say it; the sheet read no download, so the one screen a
// film is read on said nothing of what its release cost. Read under the downloads' own cache key, so the sheet
// and the Trackers page share one answer; an account that may not read the downloads is told nothing.
import { useQuery } from "@tanstack/react-query";
import { read } from "../../lib/query-client";
import { listedEntries } from "../../lib/client-answer";
import { unreadOf, type Unread } from "../../lib/unread";
import { useRights } from "../../lib/account";
import type { Schemas } from "../../lib/contract-schemas";
import { DOWNLOADS_KEY } from "../../lib/query-keys";

/** The kind a film's entry carries. */
const FILM = "movie";

type Download = Schemas["Download"];

/**
 * What the tracker stated of the release taken for a film, among the client's entries.
 *
 * A cross-seed's copy says nothing (its `freeleech` is null): the origin's entry speaks.
 *
 * @param entries The download client's entries.
 * @param ids The film's provider identity.
 * @returns True when it was taken freeleech, false when counted; null when no entry of the film says.
 */
export function freeleechOfFilm(
  entries: readonly Pick<Download, "kind" | "ids" | "freeleech">[] | undefined,
  ids: Record<string, unknown> | undefined,
): boolean | null {
  if (entries === undefined || ids === undefined) return null;
  const own = entries.find((entry) => entry.kind === FILM && typeof entry.freeleech === "boolean"
    && Object.entries(entry.ids ?? {}).some(([provider, value]) => value != null
      && ids[provider] != null && String(ids[provider]) === String(value)));
  return own?.freeleech ?? null;
}

/** What the downloads say of a film's release, and why they are unread. */
type Release = { stated: boolean | "unread" | null; unread: Unread | null };

/**
 * What the sheet says of its release, where one was taken.
 *
 * @param release What the downloads say.
 * @param taken Whether the film is held, or on its way.
 * @returns What was stated; « unread » while nobody knows; null where no release was taken, or nothing says.
 */
export function saidOfRelease({ stated, unread }: Release, taken: boolean): Release["stated"] {
  // A FILM NEITHER HELD NOR ON ITS WAY has no release to say it of, whoever is silent.
  if (!taken) return stated === "unread" ? null : stated;
  return unread === null ? stated : "unread";
}

/**
 * What the tracker stated of the release taken for the film a sheet is about.
 *
 * @param ids The film's provider identity.
 * @param isFilm Whether the sheet is a film's; a series reads nothing.
 * @returns What it stated: true, false, « unread » while the client does not answer, or null when nothing says (no entry, a series, an account without the read);
 *     and why the downloads are unread when they could not be read, null being then no answer.
 */
export function useReleaseFreeleech(
  ids: Record<string, unknown> | undefined, isFilm: boolean,
): Release {
  const allowed = useRights().holds("trackers.view");
  const downloads = useQuery({
    queryKey: DOWNLOADS_KEY,
    queryFn: async () => read<Schemas["Downloads"]>(DOWNLOADS_KEY[0]),
    enabled: isFilm && allowed,
  });
  if (!isFilm || !allowed) return { stated: null, unread: null };
  const entries = listedEntries(downloads.data);
  // THE CLIENT SILENT, nobody knows: « nothing says » would take the line away. Its own screens say the outage.
  const silent = downloads.data !== undefined && entries === undefined && !downloads.data.clientOff;
  return { stated: silent ? "unread" : freeleechOfFilm(entries, ids), unread: unreadOf(downloads) };
}
