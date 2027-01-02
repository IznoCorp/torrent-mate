// What a cross-seed asked for by hand came to, searched or published: said once the engine has dealt with its pairs.
//
// THE ASK IS ANSWERED « EN FILE », and its end showed on the torrent's own panel alone, for whoever had it open. The
// server names no run: the pairs asked about say themselves that they wait, then what they came to.
import i18next from "i18next";
import { askedOutcomes, keepAsked, neverRead, sayAsked, takeAsked, type AskedCrossSeed } from "../../lib/asked-outcomes";
import { listedEntries } from "../../lib/client-answer";
import type { Schemas } from "../../lib/contract-schemas";
import { looks } from "../../lib/ended-run";
import { read, sharedQueryClient } from "../../lib/query-client";
import { say } from "./cross-seed-gesture";
import { isDraft, isUnanswered, refusalSaid, stateWord, type CrossSeedPair } from "./cross-seed-state";
import { DOWNLOADS_KEY } from "../../lib/query-keys";

/**
 * What one pair came to, its cause where it failed.
 *
 * @param pair The pair, no longer waiting.
 * @returns The words, its tracker named.
 */
function pairWords(pair: CrossSeedPair): string {
  const { tracker, reason } = pair;
  if (isDraft(pair)) return say("endDraft", { tracker });
  if (pair.state === "error" && reason !== null) {
    const { sentence } = refusalSaid({ ...pair, reason });
    return isUnanswered(pair) ? sentence : say("endFailed", { tracker, reason: sentence });
  }
  return say("endPair", { tracker, state: stateWord(pair.state).toLocaleLowerCase(i18next.language) });
}

/**
 * Follows a cross-seed just asked for, and says what it came to: now, or on the next arrival of the page.
 *
 * @param infoHash The origin's hash.
 * @param trackers The trackers asked about.
 */
export function watchCrossSeed(infoHash: string, trackers: string[]): void {
  if (trackers.length === 0) return;
  const held = sharedQueryClient?.getQueryData<Schemas["Downloads"]>(DOWNLOADS_KEY);
  const title = held?.downloads.find((entry) => entry.infoHash === infoHash)?.title ?? "";
  const key = `cross-seed:${infoHash}:${[...trackers].sort().join(",")}`;
  const asked: AskedCrossSeed = { kind: "cross-seed", title, infoHash, trackers };
  keepAsked(key, asked);
  void follow(key, asked);
}

/** Takes up again, on arrival, every cross-seed asked for on this device whose end was not said. */
export function resumeAskedCrossSeeds(): void {
  for (const [key, asked] of Object.entries(askedOutcomes()))
    if (asked.kind === "cross-seed") void follow(key, asked);
}

/**
 * Reads the torrents until none of the pairs asked about waits any more, then says what each came to.
 *
 * @param key What it is kept under.
 * @param asked The cross-seed.
 */
async function follow(key: string, { infoHash, trackers, title }: AskedCrossSeed): Promise<void> {
  for await (const _ of looks()) {
    // SAID ALREADY, by another tab or by a second following of the same ask.
    if (askedOutcomes()[key] === undefined) return;
    try {
      const answer = await read<Schemas["Downloads"]>(DOWNLOADS_KEY[0]);
      // A SILENT CLIENT'S EMPTY LIST is no torrent gone: it is asked again, like a read with no answer.
      if (listedEntries(answer) === undefined && !answer.clientOff) continue;
      const { downloads } = answer;
      const origin = downloads.find((entry) => entry.infoHash === infoHash);
      const pairs = origin?.crossSeed?.pairs.filter((pair) => trackers.includes(pair.tracker)) ?? [];
      // THE TORRENT LEFT THE CLIENT: nothing is left to say of its cross-seed.
      if (pairs.length === 0) return void takeAsked(key);
      if (pairs.some((pair) => pair.searching || pair.uploading)) continue;
      void sharedQueryClient?.invalidateQueries({ queryKey: DOWNLOADS_KEY });
      return sayAsked(key, () => say("end", { title: origin?.title ?? title, pairs: pairs.map(pairWords).join(" ") }));
    } catch (failure) {
      if (neverRead(failure)) return void takeAsked(key);
      // NO ANSWER says nothing of the pairs: they are asked about again.
    }
  }
}
