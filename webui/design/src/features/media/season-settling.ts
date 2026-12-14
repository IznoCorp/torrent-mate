// A SEASON JUST FILED IS NOT « MISSING » WHILE ITS COUNT CATCHES UP (row 478).
//
// THE SHEET COMPOSES TWO READS THAT NEVER MOVE TOGETHER. The tunnels are the acquisition
// queue; the counts (the fraction, « n manquants », the owned numbers) are the library's —
// the follow's completeness for a followed show, the seasons read for the rest — and the
// library only knows a season once the post-dispatch scan has indexed it. The queue read
// answers « no tunnel carries season 2 » the moment `TunnelDone` lands; the counts, read
// before the scan wrote the episodes, still say 0/6. Between the two the row read
// « 0/6 · 6 MANQUANTS » with « Récupérer la saison 2 » offered for a season already on disk
// (Catastrophe, dev, 2026-12-14: 8 to 15 s per season).
//
// THE FIX MAKES THE TWO MOVE TOGETHER BY ONE FACT: the tunnel's end. The event that ends a
// whole-season tunnel does two things in the same tick — it holds the season, and it asks
// the count reads again — and the hold lets go once those reads have answered. The row
// then goes from « on its way » to « filed » without passing through « missing, offer ».
//
// THE HOLD IS KEPT HERE, outside React, because the fact it records is an EVENT, not a
// state anything can read back: once the queue answers without the card, nothing in any
// cache says a tunnel was there a moment ago.
import { useEffect, useSyncExternalStore } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { completenessQuery } from "../../lib/season-rows";
import { subscribeToEvents, type RelayEvent } from "../../lib/relay-events";

// The event that ends a tunnel having filed its medium.
const TUNNEL_DONE = "TunnelDone";

// The sheets' address, whose seasons read (the owned numbers) is one of its children.
const SHEETS_KEY = ["/api/v1/media"];

// The common answer, one object: a row's props do not change when nothing is held.
const NONE: ReadonlySet<number> = new Set();

// Held seasons, `title|season` → how many tunnel ends still wait on a re-read. A Map replaced
// on every change: `useSyncExternalStore` compares snapshots by identity.
let held: ReadonlyMap<string, number> = new Map();
const listeners = new Set<() => void>();

/**
 * Replaces the held map and tells the rows.
 *
 * @param next The new map.
 */
function publish(next: ReadonlyMap<string, number>): void {
  held = next;
  for (const listener of [...listeners]) listener();
}

/**
 * The key a held season is kept under.
 *
 * @param title The medium.
 * @param season The season number.
 * @returns The key.
 */
function keyOf(title: string, season: number): string {
  return `${title}|${season}`;
}

/**
 * Holds a season: its count is being read again after its tunnel filed it.
 *
 * @param title The medium, as the sheet addresses its season act.
 * @param season The season number.
 */
export function holdSeason(title: string, season: number): void {
  const key = keyOf(title, season);
  publish(new Map(held).set(key, (held.get(key) ?? 0) + 1));
}

/**
 * Lets one hold of a season go.
 *
 * @param title The medium.
 * @param season The season number.
 */
export function releaseSeason(title: string, season: number): void {
  const key = keyOf(title, season);
  const left = (held.get(key) ?? 0) - 1;
  const next = new Map(held);
  if (left > 0) next.set(key, left);
  else next.delete(key);
  publish(next);
}

/**
 * The seasons of one medium held right now.
 *
 * @param title The medium.
 * @returns The season numbers; empty when nothing was just filed.
 */
export function settlingSeasons(title: string): ReadonlySet<number> {
  const seasons = new Set<number>();
  for (const key of held.keys()) {
    const cut = key.lastIndexOf("|");
    if (key.slice(0, cut) === title) seasons.add(Number(key.slice(cut + 1)));
  }
  return seasons;
}

/**
 * What the end of a tunnel does to the season it carried.
 *
 * ONLY A WHOLE SEASON'S TUNNEL, ONLY LIVE. An episode's tunnel is not what the season row
 * withholds its take for, and a replayed event is history: nothing has just ended. The event
 * names the season and not the medium's provider identity, so another show's season of the
 * same number holds this row for the length of one re-read — which costs a quarter second
 * and no wrong act, where matching on the key would cost a second derivation of identity.
 *
 * @param client The cache whose count reads are asked again.
 * @param title The medium the sheet addresses its season act to.
 * @param event What arrived.
 * @returns A promise settled once the count reads answered, with the hold let go.
 */
export function holdFiledSeason(client: QueryClient, title: string, event: RelayEvent): Promise<void> {
  const { season, episode } = event.data;
  if (event.type !== TUNNEL_DONE || event.replay === true || typeof season !== "number" || episode != null) {
    return Promise.resolve();
  }
  holdSeason(title, season);
  return Promise.all([
    client.invalidateQueries({ queryKey: SHEETS_KEY }),
    client.invalidateQueries({ queryKey: completenessQuery(title).queryKey }),
  ]).then(
    () => releaseSeason(title, season),
    () => releaseSeason(title, season),
  );
}

/**
 * The seasons of a medium just filed whose count is not yet read again.
 *
 * Also what listens: while a sheet or a panel draws the medium's seasons, the end of a
 * tunnel holds the season it filed.
 *
 * @param title The medium, as the surface addresses its season act.
 * @returns The held season numbers.
 */
export function useSettlingSeasons(title: string): ReadonlySet<number> {
  const client = useQueryClient();
  useEffect(
    () => subscribeToEvents((event) => void holdFiledSeason(client, title, event)),
    [client, title],
  );
  const snapshot = useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => void listeners.delete(listener);
    },
    () => held,
    () => held,
  );
  return snapshot.size === 0 ? NONE : settlingSeasons(title);
}
