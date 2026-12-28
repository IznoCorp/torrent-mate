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

import type { LiveRule } from "../lib/live-rule";
import { subscribeToEvents, type RelayEvent } from "../lib/relay-events";

// ONE LINE PER FEATURE — the frame naming its features, which is what
// `router-tree.tsx` does with its pages. What each line brings is the feature's
// own; nothing here knows an event name or a query key.
import { accountLiveRules } from "../features/account/live";
import { acquisitionLiveRules } from "../features/acquisition/live";
import { libraryLiveRules } from "../features/library/live";
import { maintenanceLiveRules } from "../features/maintenance/live";
import { mediaLiveRules } from "../features/media/live";
import { settingsLiveRules } from "../features/settings/live";
import { systemLiveRules } from "../features/system/live";
import { trackersLiveRules } from "../features/trackers/live";

// HOW MANY UNCLAIMED EVENTS ARE KEPT. The list is a diagnostic — an event
// nobody can COUNT is how a map silently stops covering its subject — and it
// used to grow for the life of the process. The events that feed it are the
// exempted ones, which include the highest-frequency in the system by design:
// `BackfillItemCompleted` fires once per item of a backfill that walks the whole
// library, and this is an installed application nobody reloads for days.
// A diagnostic bounded to nothing is a leak.
const UNMATCHED_KEPT = 200;

// HOW LONG A REPLAY MUST BE QUIET BEFORE WHAT IT COLLECTED IS ASKED. The end of
// a replay is the hello's head, but the server may not send that entry (rights
// filter it), so quiet is the backstop: a read is never held longer than this
// after the last replayed event. A frame arrives in well under it.
const REPLAY_QUIET_MS = 250;

// HOW LONG A READ UNDER WAY IS WAITED FOR before an event asks it again over it: past it, the read is taken for lost.
const READ_WAIT_MS = 15_000;

/** The most recent events that arrived and matched no rule. */
let unmatched: string[] = [];
/** How many have arrived in all, which is the figure a rule reads. */
let unmatchedTotal = 0;

/**
 * Reads the events nothing claimed.
 *
 * @returns Their types, in arrival order, with repeats.
 */
export function unmatchedEvents(): string[] {
  return [...unmatched];
}

/**
 * Reads how many unclaimed events have arrived in all.
 *
 * SEPARATE FROM THE LIST, because the list is capped: a count taken from its
 * length would stop rising at the cap and read as « nothing more arrived ».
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
    ...libraryLiveRules,
    ...maintenanceLiveRules,
    ...mediaLiveRules,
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
  const reading = new Map<string, { since: number; again: boolean }>();
  const ask = (key: readonly unknown[]): void => {
    const hash = hashKey(key);
    const under = reading.get(hash);
    if (under !== undefined && Date.now() - under.since < READ_WAIT_MS) {
      under.again = true;
      return;
    }
    const mine = { since: Date.now(), again: false };
    reading.set(hash, mine);
    void queryClient.invalidateQueries({ queryKey: key }).catch(() => undefined).then(() => {
      if (reading.get(hash) !== mine) return;
      reading.delete(hash);
      if (mine.again) ask(key);
    });
  };

  // WHAT A REPLAY HAS ASKED FOR, once per key. Asking the same read again
  // CANCELS the request in flight and starts another, so a reconnect replaying
  // N events used to cost N requests per key (prod, 2026-12-12: ~1,000 in two
  // minutes, until the request budget ran out). A replayed event is idempotent
  // work — what it changed is already on the server — so the burst is answered
  // once, when it is over.
  const replayed = new Map<string, readonly unknown[]>();
  let quiet: ReturnType<typeof setTimeout> | null = null;
  const settleReplay = (): void => {
    if (quiet !== null) clearTimeout(quiet);
    quiet = null;
    const keys = [...replayed.values()];
    replayed.clear();
    for (const key of keys) ask(key);
  };

  subscribeToEvents((event: RelayEvent) => {
    // A LIVE EVENT ENDS THE REPLAY: what the replay collected is asked first,
    // so the order the server wrote them in is the order of the requests.
    if (event.replay !== true && replayed.size > 0) settleReplay();
    const matched = byType.get(event.type);
    let claimed = false;
    for (const rule of matched ?? []) {
      // A RULE MAY BE ABOUT SOME OF ITS TYPE'S EVENTS AND NOT ALL OF THEM.
      if (rule.when !== undefined && !rule.when(event.data)) continue;
      claimed = true;
      for (const key of rule.keys) {
        if (event.replay === true) replayed.set(hashKey(key), key);
        else ask(key);
      }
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
    unmatched.push(event.type);
    if (unmatched.length > UNMATCHED_KEPT) unmatched.shift();
  });
}

/**
 * Forgets what arrived, so a named state starts from a known count.
 */
export function resetLiveUpdates(): void {
  unmatched = [];
  unmatchedTotal = 0;
}
