// What the layer holds of the trackers: the roster, the download client's
// entries and the obligations they owe — mutable, so a gesture can move them.
//
// HELD BESIDE THE LAYER'S STATE, AND RENEWED WITH IT. It is keyed on the object
// `mockState()` answers, which `reset()` replaces: a reset therefore starts this
// subject again from its seeds without a line of its own in the reset.
import DOWNLOADS from "./seeds/downloads.json";
import OBLIGATIONS from "./seeds/obligations.json";
import TRACKERS from "./seeds/trackers.json";
import { mockState } from "./state";
import { forgetLadder } from "./handlers/ladder";
import { scenario } from "./scenario";
import { CROSS_SEED_OBLIGATIONS, nowSeconds } from "./cross-seed-state";
import type { components } from "../contract/types";

type Schemas = components["schemas"];

// WHAT THE LAYER HOLDS, before the cross-seed's projections are folded in at the
// read: the cross-seed's own subject answers those fields (`cross-seed-state.ts`).
// THE REASON A RATIO IS UNKNOWN is derived at the read too, as the server derives it (`trackers/roster.py`).
type HeldTracker = Omit<Schemas["Tracker"], "crossSeed" | "ratioUnknownReason">;
// THE HELD-BACK REPLACEMENT the seeds do not carry is served null by the read, unless a named state poses it (row 954).
type HeldDownload = Omit<Schemas["Download"], "crossSeed">;
type HeldObligation = Omit<Schemas["Obligation"], "crossSeedOf">;

/** The trackers' subject, as the layer holds it. */
export type TrackersHeld = {
  trackers: HeldTracker[];
  downloads: HeldDownload[];
  obligations: HeldObligation[];
  /** Every removal asked for, in order: what a rule reads the request by. */
  removals: { infoHash: string; deleteFiles: boolean }[];
  /** Whether the download client answers: `false` serves no entry and says so. */
  clientAvailable: boolean;
  /** Whether the client is switched off rather than in outage: `clientAvailable` is then false too. */
  clientOff: boolean;
  /** The reasons a removal that keeps files answers, when a state poses them; else the library guard's. */
  keptBecause: KeptBecause[] | null;
  /** The reason a state POSED for a tracker's unknown ratio, by tracker; the read derives the others. */
  ratioReasons: Record<string, NonNullable<Schemas["Tracker"]["ratioUnknownReason"]>>;
};

/** Why a removal kept the files deletion asked for (the contract's `filesKeptBecause`). */
export type KeptBecause = "library" | "shared" | "outsideSandbox";

// WHAT A FIRST MEASURE STARTS FROM for an account the layer held UNKNOWN: no volume read yet.
const NO_FIGURES: NonNullable<Schemas["Tracker"]["figures"]> = {
  ratio: null, ratioInfinite: false, downloadedBytes: 0, uploadedBytes: 0, observedAt: 0,
};

const held = new WeakMap<object, TrackersHeld>();

/**
 * The trackers' subject for the layer's current state, seeded on first read.
 *
 * @returns What the layer holds.
 */
export function trackersState(): TrackersHeld {
  const owner = mockState();
  let subject = held.get(owner);
  if (subject === undefined) {
    subject = {
      trackers: structuredClone(TRACKERS) as unknown as HeldTracker[],
      downloads: structuredClone(DOWNLOADS) as unknown as HeldDownload[],
      // THE OBLIGATIONS A CROSS-SEED CREATED, invented (L17 § 2.3), beside the real ones.
      obligations: structuredClone([...OBLIGATIONS, ...CROSS_SEED_OBLIGATIONS]) as HeldObligation[],
      removals: [],
      clientAvailable: true,
      clientOff: false,
      keptBecause: null,
      ratioReasons: {},
    };
    held.set(owner, subject);
  }
  return subject;
}

/** The dials a named state turns to reach a trackers' state no verb produces. */
export type TrackerDials = {
  setTrackersEmpty: (empty: boolean) => void;
  setDownloadsEmpty: (empty: boolean) => void;
  setClientUnavailable: (unavailable: boolean) => void;
  setClientOff: (off: boolean) => void;
  poseKeptBecause: (reasons: KeptBecause[]) => void;
  setTrackerIdle: (tracker: string) => void;
  setObligationSatisfied: (infoHash: string) => void;
  poseObligationMetByRatio: (infoHash: string) => void;
  poseRemovedHere: (infoHash: string, metBefore: boolean) => void;
  poseArrived: (title: string) => void;
  poseExternalRemoval: (infoHash: string) => void;
  poseAlertThreshold: (tracker: string, threshold: number) => void;
  poseIdentifierRefused: (tracker: string) => void;
  poseSwitchedOffByEngine: (tracker: string) => void;
  poseRecovered: (tracker: string) => void;
  poseNoClient: (tracker: string) => void;
  poseSwitchedOff: (tracker: string) => void;
  poseOneTracker: (tracker: string) => void;
  setObligationBreached: (infoHash: string) => void;
  poseBrokenObligation: (infoHash: string) => void;
  poseTrackerRatio: (tracker: string, ratio: number) => void;
  poseRatioUnknown: (tracker: string, reason: NonNullable<Schemas["Tracker"]["ratioUnknownReason"]>) => void;
  poseEntry: (infoHash: string, fields: Partial<Schemas["Download"]>) => void;
  poseObligation: (fields: Partial<HeldObligation> & Pick<HeldObligation, "infoHash" | "sourceTracker">) => void;
  poseOneEntry: (infoHash: string) => void;
  trackerRemovals: () => TrackersHeld["removals"];
};

// WHERE A TRACKER'S ALERT THRESHOLD IS SET: its own key in the tracker's
// economy block, beside the floor and the target, written through the same
// settings write as they are.
const SETTING_PREFIX = "tracker.providers.";
const ALERT_THRESHOLD_SUFFIX = ".economy.alert_threshold";
const ENABLED_SUFFIX = ".enabled";

/**
 * The settings key of one tracker's alert threshold.
 *
 * @param tracker The tracker's configured name.
 * @returns The key.
 */
export function alertThresholdKey(tracker: string): string {
  return SETTING_PREFIX + tracker + ALERT_THRESHOLD_SUFFIX;
}

/**
 * The settings key of one tracker's activation — the one the roster's switch
 * and Réglages both write.
 *
 * @param tracker The tracker's configured name.
 * @returns The key.
 */
export function enabledKey(tracker: string): string {
  return SETTING_PREFIX + tracker + ENABLED_SUFFIX;
}

/**
 * Turns one tracker's activation setting on or off, where the settings write puts it.
 *
 * @param tracker The tracker's configured name.
 * @param enabled Whether it is on.
 */
function setEnabled(tracker: string, enabled: boolean): void {
  const key = enabledKey(tracker);
  for (const setting of mockState().settings.flatMap((topic) => topic.settings)) {
    if (setting.key !== key) continue;
    setting.raw = enabled;
  }
}

// The milliseconds in a second: the layer dates in Unix-epoch seconds.
const MILLISECONDS_PER_SECOND = 1000;
// A day in seconds: a ratio met a day after the grab.
const DAY_SECONDS = 86400;

// A download complete: its files are all there, and the client seeds it.
const DOWNLOAD_DONE = "seeding";
const COMPLETE = 1;

/**
 * Marks one tracker's identifier refused since the layer's frozen now.
 *
 * @param tracker The tracker's configured name.
 */
function refuseIdentifier(tracker: string): void {
  const since = Math.floor(Date.parse(scenario().now) / MILLISECONDS_PER_SECOND);
  for (const held of trackersState().trackers) {
    if (held.name !== tracker) continue;
    held.disabled = { by: "failure", reason: "identifierRefused", since };
  }
}

/** Those dials, over the trackers' subject. */
export const trackerDials: TrackerDials = {
  setTrackersEmpty: (empty: boolean) => {
    // NO TRACKER CONFIGURED, which a configuration can hold: a real answer, empty.
    trackersState().trackers = empty ? [] : (structuredClone(TRACKERS) as unknown as HeldTracker[]);
  },
  setDownloadsEmpty: (empty: boolean) => {
    // NOTHING ACTIVE ANYWHERE, the client reachable: a real answer, empty.
    trackersState().downloads = empty ? [] : (structuredClone(DOWNLOADS) as unknown as HeldDownload[]);
  },
  setClientUnavailable: (unavailable: boolean) => {
    // THE DOWNLOAD CLIENT DOES NOT ANSWER: the server says so, and serves no entry.
    trackersState().clientAvailable = !unavailable;
    trackersState().clientOff = false;
  },
  setClientOff: (off: boolean) => {
    // THE DOWNLOAD CLIENT IS SWITCHED OFF, NOT IN OUTAGE: no entry either, and the server says it is off.
    trackersState().clientAvailable = !off;
    trackersState().clientOff = off;
  },
  poseKeptBecause: (reasons: KeptBecause[]) => {
    // A DERIVATION, SHOWN AS ONE: the reasons the next removal keeping files answers — a shared entry
    // and a sandbox's bounds are the server's to judge, from what the layer does not hold.
    trackersState().keptBecause = reasons;
  },
  setTrackerIdle: (tracker: string) => {
    // ONE TRACKER WITH NOTHING ACTIVE, the others unchanged.
    const held = trackersState();
    held.downloads = held.downloads.filter((entry) => entry.tracker !== tracker);
  },
  // NOT A DIAL — a reading: the removals the layer was asked for, and whether
  // each took its files with it.
  trackerRemovals: () => structuredClone(trackersState().removals),
  poseArrived: (title: string) => {
    // A DERIVATION, SHOWN AS ONE: the medium a direct add is still downloading
    // ARRIVES — its download completes, so the staging area serves its card; the
    // card loses the chip that said the download's progress. No seed holds an
    // arrived direct add of a series nobody follows.
    for (const entry of trackersState().downloads) {
      if (entry.title === title) Object.assign(entry, { state: DOWNLOAD_DONE, progress: COMPLETE, etaSeconds: null });
    }
    const state = mockState();
    state.moving = state.moving.map((card) => {
      if (card.title !== title) return card;
      const { chip, ...arrived } = card;
      void chip;
      return arrived;
    });
    forgetLadder(title);
  },
  poseExternalRemoval: (infoHash: string) => {
    // A DERIVATION, SHOWN AS ONE: the entry is removed BY HAND in the download
    // client, and the engine releases its obligation cleanly on its next read —
    // no removal asked by the interface. No real obligation has been released.
    const subject = trackersState();
    subject.downloads = subject.downloads.filter((entry) => entry.infoHash !== infoHash);
    for (const obligation of subject.obligations) {
      if (obligation.infoHash === infoHash) Object.assign(obligation, { releasedAt: releasedAt(obligation), releasedBy: "goneFromClient" });
    }
  },
  poseRemovedHere: (infoHash: string, metBefore: boolean) => {
    // A DERIVATION, SHOWN AS ONE: « Retirer de qBittorrent » confirmed in the
    // application, the entry gone and its obligation released by that gesture —
    // after it was met at its seed time, or owing still. No real obligation has
    // been released.
    const subject = trackersState();
    subject.downloads = subject.downloads.filter((entry) => entry.infoHash !== infoHash);
    for (const obligation of subject.obligations) {
      if (obligation.infoHash !== infoHash) continue;
      if (metBefore) {
        Object.assign(obligation, {
          satisfiedAt: obligation.addedAt + obligation.minimumSeedTimeSeconds, satisfiedBy: "seedTime",
        });
      }
      Object.assign(obligation, { releasedAt: releasedAt(obligation), releasedBy: "removedHere" });
    }
  },
  poseAlertThreshold: (tracker: string, threshold: number) => {
    // THE OPERATOR'S OWN SETTING, posed where the settings write puts it: the
    // summary reads it there, never from a copy.
    const key = alertThresholdKey(tracker);
    for (const setting of mockState().settings.flatMap((topic) => topic.settings)) {
      if (setting.key !== key) continue;
      setting.raw = threshold;
    }
  },
  poseIdentifierRefused: (tracker: string) => {
    // A DERIVATION, SHOWN AS ONE: the tracker refuses the configured identifier
    // since the layer's frozen now, and the engine switches it off for it — its
    // setting turned off where the settings write puts it. No real tracker refuses it.
    refuseIdentifier(tracker);
    setEnabled(tracker, false);
  },
  poseSwitchedOffByEngine: (tracker: string) => {
    // THE SAME REFUSAL AS v1 ANSWERS IT: the engine holds the tracker off and
    // leaves its setting as the operator wrote it, on.
    refuseIdentifier(tracker);
  },
  poseOneTracker: (tracker: string) => {
    // ONE TRACKER LEFT IN THE CONFIGURATION, a seeded one: the roster at its smallest.
    const held = trackersState();
    held.trackers = held.trackers.filter((one) => one.name === tracker);
  },
  poseSwitchedOff: (tracker: string) => {
    // A DERIVATION, SHOWN AS ONE: the operator's own switch-off, written where the
    // switch writes it; no seeded tracker is off by his hand.
    setEnabled(tracker, false);
  },
  poseRecovered: (tracker: string) => {
    // A DERIVATION, SHOWN AS ONE: the failure that switched the tracker off is
    // over — it answers again — so switching it back on is accepted. Its setting
    // stays off until the operator turns it on.
    for (const held of trackersState().trackers) {
      if (held.name === tracker) held.disabled = null;
    }
  },
  poseNoClient: (tracker: string) => {
    // A DERIVATION, SHOWN AS ONE: a block the configuration holds for a tracker the engine has no client for
    // (a decommissioned tracker's): the switch is on, the roster serves it off and says why (`by: noClient`).
    for (const held of trackersState().trackers) {
      if (held.name === tracker) Object.assign(held, { enabled: true, disabled: { by: "noClient", reason: null, since: null } });
    }
  },
  setObligationBreached: (infoHash: string) => {
    // A DERIVATION, SHOWN AS ONE: an obligation BROKEN at its own deadline, its
    // torrent still active. No real obligation has been broken.
    for (const obligation of trackersState().obligations) {
      if (obligation.infoHash === infoHash) {
        obligation.breachedAt = obligation.addedAt + obligation.minimumSeedTimeSeconds;
      }
    }
    closeDeadline(infoHash, "breached");
  },
  poseBrokenObligation: (infoHash: string) => {
    // A DERIVATION, SHOWN AS ONE: the engine BROKE the obligation at its own
    // deadline, then its torrent left the client — kept on its tracker, unseen.
    // No real obligation has been broken.
    const subject = trackersState();
    for (const obligation of subject.obligations) {
      if (obligation.infoHash !== infoHash) continue;
      const brokenAt = obligation.addedAt + obligation.minimumSeedTimeSeconds;
      obligation.breachedAt = brokenAt;
      const tracker = subject.trackers.find((one) => one.name === obligation.sourceTracker);
      tracker?.brokenObligations.push({ infoHash, title: obligation.title ?? "", brokenAt, seen: false });
    }
    subject.downloads = subject.downloads.filter((entry) => entry.infoHash !== infoHash);
  },
  poseTrackerRatio: (tracker: string, ratio: number) => {
    // THE RATIO MEASURED ANEW on the server, before the event announcing it: a
    // rule then delivers `RatioMeasured` and reads what the page makes of it.
    for (const held of trackersState().trackers) {
      if (held.name !== tracker) continue;
      // A TRACKER THE ENGINE COULD NOT READ is UNKNOWN until a measure lands: the measure gives it figures (K5-G6).
      held.figures = { ...(held.figures ?? NO_FIGURES), ratio, ratioInfinite: false, observedAt: nowSeconds() };
      delete trackersState().ratioReasons[tracker];
    }
  },
  poseRatioUnknown: (tracker: string, reason: NonNullable<Schemas["Tracker"]["ratioUnknownReason"]>) => {
    // A DERIVATION, SHOWN AS ONE: the account was never read, and the engine says why — a key without the
    // profile scope, a tracker with no statistics endpoint. The dev tracker's real refusals, which the seeds
    // (taken from a healthy account) do not hold.
    const subject = trackersState();
    for (const held of subject.trackers) {
      if (held.name !== tracker) continue;
      held.figures = null;
      held.trend = null;
    }
    subject.ratioReasons[tracker] = reason;
  },
  poseEntry: (infoHash: string, fields: Partial<Schemas["Download"]>) => {
    // A DERIVATION, SHOWN AS ONE: a real entry given what no seed holds — the
    // client's figures (its one read was never taken), another engine state, a
    // long real name, no medium. The named state that calls it says what it poses.
    for (const entry of trackersState().downloads) {
      if (entry.infoHash === infoHash) Object.assign(entry, fields);
    }
  },
  poseObligation: (fields) => {
    // A DERIVATION, SHOWN AS ONE: a running obligation on an entry no seed owes, its figures the named
    // state's own (an invented entry's), written over a seed row's shape.
    const held = trackersState();
    const [shape] = held.obligations;
    held.obligations = [
      ...held.obligations.filter((row) => row.infoHash !== fields.infoHash || row.sourceTracker !== fields.sourceTracker),
      {
        ...structuredClone(shape), title: null, dispatchedPath: null, satisfiedAt: null,
        satisfiedBy: null, breachedAt: null, releasedAt: null, releasedBy: null, ...fields,
      },
    ];
  },
  poseOneEntry: (infoHash: string) => {
    // ONE ENTRY LEFT IN THE CLIENT, a real one: the list at its smallest.
    const held = trackersState();
    held.downloads = held.downloads.filter((entry) => entry.infoHash === infoHash).slice(0, 1);
  },
  setObligationSatisfied: (infoHash: string) => {
    // A DERIVATION, SHOWN AS ONE: an obligation MET at its seed time, the
    // torrent still seeding. No real obligation is met — `acquire.db`'s
    // `seed_obligation` holds no satisfied row; the backend reads `satisfied_at`.
    for (const obligation of trackersState().obligations) {
      if (obligation.infoHash === infoHash) {
        Object.assign(obligation, {
          satisfiedAt: obligation.addedAt + obligation.minimumSeedTimeSeconds, satisfiedBy: "seedTime",
        });
      }
    }
    closeDeadline(infoHash, "met");
  },
  poseObligationMetByRatio: (infoHash: string) => {
    // A DERIVATION, SHOWN AS ONE: an obligation MET by its ratio arm (O4) — the
    // torrent's ratio reached the floor plus the margin — before its seed time,
    // the torrent still seeding. No real obligation is met.
    for (const obligation of trackersState().obligations) {
      if (obligation.infoHash === infoHash) {
        Object.assign(obligation, { satisfiedAt: obligation.addedAt + DAY_SECONDS, satisfiedBy: "ratio" });
      }
    }
    closeDeadline(infoHash, "met");
  },
};

/**
 * Closes an entry's deadline as the server does once its obligation is met or broken: no date,
 * the state that says why.
 *
 * @param infoHash The entry's hash.
 * @param state The closed state.
 */
function closeDeadline(infoHash: string, state: "met" | "breached"): void {
  for (const entry of trackersState().downloads) {
    if (entry.infoHash === infoHash) Object.assign(entry, { deadline: null, deadlineState: state, rulesTracker: null });
  }
}

/**
 * When a posed release happened: a day after the obligation was met, or a day
 * after its grab when it left owing — dated off the obligation itself, so a
 * release never reads earlier than what it ends.
 *
 * @param obligation The obligation released.
 * @returns The moment, Unix-epoch seconds.
 */
function releasedAt(obligation: HeldObligation): number {
  return (obligation.satisfiedAt ?? obligation.addedAt) + DAY_SECONDS;
}
