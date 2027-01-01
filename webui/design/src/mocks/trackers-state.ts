// What the layer holds of the trackers: the roster, the download client's
// entries and the obligations they owe — mutable, so a gesture can move them.
//
// HELD BESIDE THE LAYER'S STATE, AND RENEWED WITH IT. It is keyed on the object
// `mockState()` answers, which `reset()` replaces: a reset therefore starts this
// subject again from its seeds without a line of its own in the reset.
import DOWNLOADS from "./seeds/downloads.json";
import OBLIGATIONS from "./seeds/obligations.json";
import TRACKERS from "./seeds/trackers.json";
import RATIO_PASS from "./seeds/ratio-pass.json";
import { mockState } from "./state";
import { CROSS_SEED_OBLIGATIONS, nowSeconds } from "./cross-seed-state";
import type { components } from "../contract/types";

type Schemas = components["schemas"];

// WHAT THE LAYER HOLDS, before the cross-seed's projections are folded in at the
// read: the cross-seed's own subject answers those fields (`cross-seed-state.ts`).
// THE REASON A RATIO IS UNKNOWN is derived at the read too, as the server derives it (`trackers/roster.py`).
type HeldTracker = Omit<Schemas["Tracker"], "crossSeed" | "ratioUnknownReason">;
// THE HELD-BACK REPLACEMENT the seeds do not carry is served null by the read, unless a test poses it (row 954).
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
  /** The reason a state POSED for a tracker's unknown ratio, by tracker; the read derives the others. */
  ratioReasons: Record<string, NonNullable<Schemas["Tracker"]["ratioUnknownReason"]>>;
  /** RWK's last pass, `null` before the first one. */
  ratioPass: Schemas["RatioPass"] | null;
};

// WHAT A FIRST MEASURE STARTS FROM for an account the layer held UNKNOWN: no volume read yet.
const NO_FIGURES: NonNullable<Schemas["Tracker"]["figures"]> = {
  ratio: null, ratioInfinite: false, downloadedBytes: 0, uploadedBytes: 0, observedAt: 0, points: null,
};

// TWO TORRENTS WHOSE FILES LEFT THE DISK while their seeding was owed, invented over the real entries so that « À
// traiter » holds one of each: the files still absent, and the files back while the client seeds nothing yet.
const BREACHED_AGO = { gone: 5400, back: 93600 };
const LOST: { infoHash: string; ago: number; entry: Partial<HeldDownload> }[] = [
  { infoHash: "e1af6819", ago: BREACHED_AGO.gone, entry: { state: "errored", errorCode: "missing_files" } },
  { infoHash: "8d51568b", ago: BREACHED_AGO.back, entry: { state: "paused" } },
];

/**
 * Lay the lost seeds over the seeded subject.
 *
 * @param subject The trackers' subject, freshly seeded.
 */
function loseFiles(subject: TrackersHeld): void {
  for (const { infoHash, ago, entry } of LOST) {
    const own = (one: { infoHash: string }): boolean => one.infoHash.startsWith(infoHash);
    for (const download of subject.downloads.filter(own)) Object.assign(download, entry);
    for (const obligation of subject.obligations.filter(own)) obligation.breachedAt = nowSeconds() - ago;
  }
}

/**
 * The lost seeds « À traiter » draws: the entries the client holds whose obligation the loss broke.
 *
 * @returns The queue's `lostSeeds`, files back once the client no longer says them missing.
 */
export function servedLostSeeds(): Schemas["LostSeed"][] {
  const { downloads, obligations } = trackersState();
  return obligations.flatMap((obligation) => {
    const entry = downloads.find((one) => one.infoHash === obligation.infoHash && one.state !== "seeding");
    if (entry === undefined || obligation.breachedAt === null || obligation.releasedAt !== null) return [];
    return [{
      infoHash: obligation.infoHash, tracker: obligation.sourceTracker, title: obligation.title ?? obligation.infoHash,
      since: obligation.breachedAt, filesBack: entry.errorCode !== "missing_files",
    }];
  });
}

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
      ratioReasons: {},
      ratioPass: structuredClone(RATIO_PASS) as Schemas["RatioPass"],
    };
    loseFiles(subject);
    held.set(owner, subject);
  }
  return subject;
}

/** The dials a test turns to reach a trackers' state no verb produces. */
export type TrackerDials = {
  poseTrackerRatio: (tracker: string, ratio: number) => void;
  poseRatioUnknown: (tracker: string, reason: NonNullable<Schemas["Tracker"]["ratioUnknownReason"]>) => void;
  poseEntry: (infoHash: string, fields: Partial<Schemas["Download"]>) => void;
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

/** Those dials, over the trackers' subject. */
export const trackerDials: TrackerDials = {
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
    // long real name, no medium. The test that calls it says what it poses.
    for (const entry of trackersState().downloads) {
      if (entry.infoHash === infoHash) Object.assign(entry, fields);
    }
  },
};
