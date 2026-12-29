// THE ADDS THE DEVICE KEEPS, read from the device itself: what a page asked and could not send is known to the page
// loaded after it, and to the tabs beside it.
//
// The mark « waiting to be sent » lived in the page that made the add. Loaded again, the sheet of a show asked for
// offline said « inactive » and offered « Follow » once more, while its first ask was leaving (dev, 2026-12-29).
import { addKept, type NamedMedium } from "../../lib/adds-out";
import { accountQuery } from "../../lib/account";
import { keptWrites, onKeptChange, type Replayed } from "../../lib/query-client";
import { store } from "../../lib/store-access";
import type { QueryClient } from "@tanstack/react-query";
import type { Follow } from "./types";

/** Where a medium is followed. */
export const FOLLOWED = "/api/v1/acquisition/followed";

/** What an add sends, as `queries.ts` writes it. */
export type AddBody = { title: string; kind: string; provider?: string; providerId?: number };

/** What says that a kept add is over, by the write's key. */
const marks = new Map<string, () => void>();

/** The adds answered whose follow is not read yet: their mark stands until it is, or the sheet would offer them again. */
const landing = new Set<string>();

/**
 * The medium an add names.
 *
 * @param body What the add sends.
 * @returns It.
 */
export function mediumOf(body: AddBody): NamedMedium {
  const { title, kind, provider, providerId } = body;
  return { title, kind, ids: provider === undefined || providerId === undefined ? null : { [provider]: providerId } };
}

/** Marks the adds the device keeps now, and takes the mark off the ones it keeps no more. */
async function follow(): Promise<void> {
  const kept = new Map((await keptWrites<AddBody>("POST", FOLLOWED)).map(({ key, body }) => [key, body]));
  let moved = false;
  for (const [key, body] of kept) {
    if (marks.has(key)) continue;
    marks.set(key, addKept(mediumOf(body)));
    moved = true;
  }
  for (const [key, over] of marks) {
    if (kept.has(key) || landing.has(key)) continue;
    marks.delete(key);
    over();
    moved = true;
  }
  if (moved) store.touch();
}

/**
 * Follows what the device keeps, from the start of the page.
 *
 * @param client The cache, which says whose acts they are.
 */
export function followKeptAdds(client: QueryClient): void {
  onKeptChange(() => void follow());
  // WHOSE THEY ARE IS ASKED FIRST: another account's, left on this device, are nobody's here.
  void client.ensureQueryData(accountQuery).then(follow, () => undefined);
}

/**
 * Holds an add's mark until its follow is held by the cache, once the server has taken it.
 *
 * @param replayed The write, answered.
 * @param adopt Reads the follows again, and puts the one answered among them where the read does not carry it.
 */
export function landKeptAdd({ key, body, answer }: Replayed, adopt: (follow: Follow) => Promise<void>): void {
  const asked = body as AddBody;
  landing.add(key);
  const served = { ...mediumOf(asked), status: "verifying", ...(answer as object | undefined) } as Follow;
  void adopt(served).catch(() => undefined).then(() => {
    landing.delete(key);
    return follow();
  });
}
