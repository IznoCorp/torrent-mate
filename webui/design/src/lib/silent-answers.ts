// The answers that say a service was silent, by what they hold rather than by a failure.
//
// A SERVER THAT ANSWERS FOR A SERVICE THAT DOES NOT says it in a 200: « qBittorrent ne répond pas » is an answer of the
// server, well read and kept for ever. Whoever asks again what an outage refused (`read-recovery.ts`) asks these too.
import type { components } from "../contract/types";

type Schemas = components["schemas"];

/** What each read holds when a service it stands on was silent, by the first part of its key. */
const SILENT: Readonly<Record<string, (answer: never) => boolean>> = {
  // A CLIENT SWITCHED OFF is no outage: nobody asked it to answer.
  "/api/v1/acquisition/downloads": (answer: Schemas["Downloads"]) => !answer.clientAvailable && !answer.clientOff,
  "/api/v1/trackers/ratio-keeper": (answer: Schemas["RatioKeeper"]) => !answer.clientAvailable && !answer.clientOff,
  "/api/v1/trackers": (answer: readonly Schemas["Tracker"][]) =>
    answer.some((tracker) => !tracker.reachable && tracker.unreachableSince !== null),
  "/api/v1/playback/now": (answer: { plex: string }) => answer.plex === "away",
  // THE SHEET AND ITS FILES share the key's first part: the provider silent, a folder on a disk that is away.
  "/api/v1/media": (answer: { providerRefusal?: string; unread?: number }) =>
    answer.providerRefusal === "provider.unavailable" || (answer.unread ?? 0) > 0,
  "/api/v1/maintenance/disks": (answer: readonly { state: string }[]) => answer.some((disk) => disk.state === "offline"),
  "/api/v1/staging/quarantine": (answer: { disksAway?: readonly string[] }) => (answer.disksAway ?? []).length > 0,
};

/**
 * Whether an answer says a service it stands on was silent.
 *
 * @param key The read's key, whose first part is its address.
 * @param answer What the server answered.
 * @returns True when the same question may be answered better in a moment.
 */
export function saysSilent(key: readonly unknown[], answer: unknown): boolean {
  const silent = SILENT[String(key[0])] as ((answer: unknown) => boolean) | undefined;
  return silent !== undefined && typeof answer === "object" && answer !== null && silent(answer);
}
