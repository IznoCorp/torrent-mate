// What a server event refreshes — composed, never declared here.
//
// THE SHAPE OF THIS FILE IS INVARIANT 10 READ LITERALLY. Which events refresh
// which data is DOMAIN knowledge, so it lives with each domain
// (`features/<domain>/live.ts`). The transport is the application's SHAPE, so
// it lives in `lib/relay.ts`. What is left — naming the features and handing
// their tables to the relay — is the same species as `router-tree.tsx`, which
// is one import per page: the frame naming its pages, which every framework has
// somewhere and which invariant 10 blesses by name.
//
// So the count that matters is what this file names. It names FEATURES. It
// does not name an event, a query key or a domain object, and a table that
// started doing so would be the central map this arrangement exists to refuse
// — production has one, and it carries forty event names and twenty keys in a
// file that belongs to no domain at all.
//
// WHY THE INVALIDATION IS APPLIED HERE AND NOT IN `lib/relay.ts`. A relay that
// knew what a query key was would be a relay coupled to the cache library. It
// hands out events; this decides what they mean.
import { hashKey, type QueryClient } from "@tanstack/react-query";

import { isWithoutEvents } from "../lib/live-exemptions";
import { LIVE_EVERY_MS, type LiveRule } from "../lib/live-rule";
import { subscribeToEvents, subscribeToGaps, type RelayEvent } from "../lib/relay-events";
import { dialog, panel } from "../lib/shell-doors";

// ONE LINE PER FEATURE — the frame naming its features, which is what
// `router-tree.tsx` does with its pages. What each line brings is the feature's
// own; nothing here knows an event name or a query key.
import { accountLiveRules } from "../features/account/live";
import { acquisitionLiveRules } from "../features/acquisition/live";
import { exploreLiveRules } from "../features/explore/live";
import { libraryLiveRules } from "../features/library/live";
import { maintenanceLiveRules } from "../features/maintenance/live";
import { mediaLiveRules } from "../features/media/live";
import { playbackLiveRules } from "../features/playback/live";
import { settingsLiveRules } from "../features/settings/live";
import { systemLiveRules } from "../features/system/live";
import { trackersLiveRules } from "../features/trackers/live";

// HOW LONG A REPLAY MUST BE QUIET BEFORE WHAT IT COLLECTED IS ASKED. The end of
// a replay is the hello's head, but the server may not send that entry (rights
// filter it), so quiet is the backstop: a read is never held longer than this
// after the last replayed event. A frame arrives in well under it.
const REPLAY_QUIET_MS = 250;

// HOW LONG A READ UNDER WAY IS WAITED FOR before an event asks it again over it: past it, the read is taken for lost.
const READ_WAIT_MS = 15_000;

/** How many events arrived and matched no rule. */
let unmatchedTotal = 0;

/**
 * Reads how many unclaimed events have arrived in all.
 *
 * @returns The total since the boot.
 */
export function unmatchedCount(): number {
  return unmatchedTotal;
}

/**
 * Subscribes the whole application's rules to the relay, once, at boot.
 *
 * @param queryClient The cache the rules invalidate into.
 * @returns Nothing. It is installed for the document's lifetime.
 */
export function installLiveUpdates(queryClient: QueryClient): void {
  const rules: LiveRule[] = [
    ...accountLiveRules,
    ...acquisitionLiveRules,
    ...exploreLiveRules,
    ...libraryLiveRules,
    ...maintenanceLiveRules,
    ...mediaLiveRules,
    ...playbackLiveRules,
    ...settingsLiveRules,
    ...systemLiveRules,
    ...trackersLiveRules,
  ];
  // Built once, not per event: a lookup rebuilt on every frame would turn a
  // replay burst into N table constructions.
  const byType = new Map<string, LiveRule[]>();
  for (const rule of rules) {
    for (const type of rule.types) {
      const found = byType.get(type);
      if (found === undefined) byType.set(type, [rule]);
      else found.push(rule);
    }
  }

  /*
   * ONE READ OF A KEY AT A TIME, and one more after it when something moved meanwhile. Asked on every event, a read
   * was cancelled and started again by the next one: while a medium climbed its rungs beside a copy that slows the
   * server, no answer ever landed, and the card stayed up to 18 s behind (dev, 2026-12-28).
   */
  const reading = new Map<string, { since: number; again: number | null }>();
  // WHEN EACH KEY WAS LAST ASKED, and those whose next read waits for its time (`LiveRule.everyMs`).
  const asked = new Map<string, number>();
  const waiting = new Set<string>();
  const tooEarly = (hash: string, everyMs: number): number => {
    const early = (asked.get(hash) ?? -Infinity) + everyMs - Date.now();
    // PAST THE WHOLE TIME, the clock went back: the key would wait for as long as it did.
    return early > 0 && early <= everyMs ? early : 0;
  };
  const ask = (key: readonly unknown[], everyMs: number): void => {
    const hash = hashKey(key);
    const early = tooEarly(hash, everyMs);
    if (early > 0) {
      if (waiting.has(hash)) return;
      waiting.add(hash);
      setTimeout(() => {
        waiting.delete(hash);
        ask(key, 0);
      }, early);
      return;
    }
    const under = reading.get(hash);
    if (under !== undefined && Date.now() - under.since < READ_WAIT_MS) {
      under.again = Math.min(under.again ?? everyMs, everyMs);
      return;
    }
    const mine: { since: number; again: number | null } = { since: Date.now(), again: null };
    reading.set(hash, mine);
    asked.set(hash, mine.since);
    void queryClient.invalidateQueries({ queryKey: key }).catch(() => undefined).then(() => {
      if (reading.get(hash) !== mine) return;
      reading.delete(hash);
      if (mine.again !== null) ask(key, mine.again);
    });
  };

  /*
   * THE READS ONE EVENT MOVES GO TOGETHER, now or when the last of them may be asked again: a journey with no tunnel
   * is read off its card, and asked before the queue it answered the step before, and stayed on it.
   */
  const together = new Map<string, readonly unknown[]>();
  const askTogether = (keys: readonly (readonly unknown[])[]): void => {
    const early = Math.max(0, ...keys.map((key) => tooEarly(hashKey(key), LIVE_EVERY_MS)));
    if (early === 0 && !keys.some((key) => together.has(hashKey(key)))) {
      for (const key of keys) ask(key, 0);
      return;
    }
    if (together.size === 0) {
      setTimeout(() => {
        const due = [...together.values()];
        together.clear();
        for (const key of due) ask(key, 0);
      }, early);
    }
    for (const key of keys) together.set(hashKey(key), key);
  };

  // WHAT A REPLAY HAS ASKED FOR, once per key. Asking the same read again
  // CANCELS the request in flight and starts another, so a reconnect replaying
  // N events used to cost N requests per key (prod, 2026-12-12: ~1,000 in two
  // minutes, until the request budget ran out). A replayed event is idempotent
  // work — what it changed is already on the server — so the burst is answered
  // once, when it is over.
  const replayed = new Map<string, { key: readonly unknown[]; everyMs?: number }>();
  let quiet: ReturnType<typeof setTimeout> | null = null;
  const settleReplay = (): void => {
    if (quiet !== null) clearTimeout(quiet);
    quiet = null;
    const asks = [...replayed.values()];
    replayed.clear();
    for (const { key, everyMs } of asks) if (everyMs !== undefined) ask(key, everyMs);
    askTogether(asks.filter(({ everyMs }) => everyMs === undefined).map(({ key }) => key));
  };

  // EVENTS WERE LOST, and nothing says which reads they moved: all of them are read again, those on screen now and
  // the others when their screen opens, save those nothing refreshes by itself (`READS_WITHOUT_EVENTS`): a deletion's
  // list is never swapped under its confirmation. ONCE FOR SEVERAL GAPS SAID TOGETHER, each process saying its own.
  let gap: ReturnType<typeof setTimeout> | null = null;
  subscribeToGaps(() => {
    gap ??= setTimeout(() => {
      gap = null;
      void queryClient.invalidateQueries({ predicate: ({ queryKey }) => !isWithoutEvents(queryKey) });
    }, REPLAY_QUIET_MS);
  });

  subscribeToEvents((event: RelayEvent) => {
    // A LIVE EVENT ENDS THE REPLAY: what the replay collected is asked first,
    // so the order the server wrote them in is the order of the requests.
    if (event.replay !== true && replayed.size > 0) settleReplay();
    const matched = byType.get(event.type);
    let claimed = false;
    let forgets = false;
    const unspaced = new Map<string, readonly unknown[]>();
    // A KEY TWO RULES NAME IS ASKED ONCE: the sooner of the two says when.
    const spaced = new Map<string, { key: readonly unknown[]; everyMs: number }>();
    for (const rule of matched ?? []) {
      // A RULE MAY BE ABOUT SOME OF ITS TYPE'S EVENTS AND NOT ALL OF THEM.
      if (rule.when !== undefined && !rule.when(event.data)) continue;
      claimed = true;
      if (rule.forgets === true) {
        forgets = true;
        for (const key of rule.keys) queryClient.removeQueries({ queryKey: key, type: "inactive" });
      }
      // WHAT A WITHDRAWN RIGHT HID IS ASKED AGAIN AT ONCE, whatever was read just before.
      const everyMs = rule.forgets === true ? 0 : rule.everyMs;
      for (const key of rule.keys) {
        if (event.replay === true) replayed.set(hashKey(key), { key, everyMs });
        else if (everyMs === undefined) unspaced.set(hashKey(key), key);
        else {
          const hash = hashKey(key);
          spaced.set(hash, { key, everyMs: Math.min(everyMs, spaced.get(hash)?.everyMs ?? everyMs) });
        }
      }
    }
    for (const [hash, { key, everyMs }] of spaced) {
      // What may not wait for the others' turn is asked here, the rest goes with the event's other reads.
      if (everyMs === 0) unspaced.delete(hash);
      if (!unspaced.has(hash)) ask(key, everyMs);
    }
    askTogether([...unspaced.values()]);
    if (forgets) {
      panel?.standAgain();
      dialog?.standAgain?.();
    }
    if (event.replay === true && replayed.size > 0) {
      if (quiet !== null) clearTimeout(quiet);
      quiet = setTimeout(settleReplay, REPLAY_QUIET_MS);
    }
    // AN EVENT EVERY PREDICATE REFUSED IS AS UNCLAIMED AS ONE NO RULE NAMES,
    // and it used to be counted as neither. The count answered for the
    // unknown-TYPE branch alone, so « an unclaimed event is a decision, not a
    // silence » held for half its cases — and the half it missed is the one
    // predicates created.
    if (claimed) return;
    unmatchedTotal += 1;
  });
}
