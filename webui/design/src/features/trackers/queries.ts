// What the « Trackers » page asks the server for.
//
// DECLARED BY THE FEATURE, never by the frame: the page's reads are its own,
// and the frame names the page once, in its navigation row.
import { useQuery } from "@tanstack/react-query";
import { read, sharedQueryClient } from "../../lib/query-client";
import type { Schemas } from "../../lib/contract-schemas";
import { ratioOf } from "../../lib/tracker-figures";
import { stateOf } from "./obligation-state";

/** One configured tracker, in the contract's names. */
export type Tracker = Schemas["Tracker"];

// THE CACHE KEYS, SPELLED AS LITERALS AND EXPORTED: the live relay's rules and
// the bar's badge key on them, and the relay's guard reads a key only where it
// is written out.
/** The key of the trackers' summary. */
export const trackersKey = ["/api/v1/trackers"];

/**
 * Every configured tracker, its ratio, volumes, trend and health.
 *
 * @returns The query, its answer in the contract's names.
 */
export function useTrackers() {
  return useQuery({
    queryKey: trackersKey,
    queryFn: async () => read<Tracker[]>(trackersKey[0]),
  });
}

/** The key a tracker's ledger is cached under, one entry per tracker: a ratio measured anew refreshes them. */
export const ledgerKey = ["/api/v1/trackers/ledger"];

/**
 * What a tracker's account moved day by day, its rate, and its room before each threshold.
 *
 * @param tracker The tracker's configured name.
 * @returns The query, its answer in the contract's names.
 */
export function useLedger(tracker: string) {
  return useQuery({
    queryKey: [...ledgerKey, tracker],
    queryFn: async () => read<Schemas["TrackerLedger"]>(`/api/v1/trackers/${encodeURIComponent(tracker)}/ledger`),
  });
}

/** One entry of the download client, on the tracker it runs on. */
export type Download = Schemas["Download"];

/** One seeding obligation an entry owes its tracker. */
export type Obligation = Schemas["Obligation"];

/**
 * How an entry is addressed among the client's: its hash, and the tracker it
 * runs on — EMPTY for an entry on none of the configured trackers.
 *
 * @param entry The download client's entry.
 * @returns `<hash>:<tracker>`.
 */
export function entryKey(entry: Download): string {
  return `${entry.infoHash}:${entry.tracker ?? ""}`;
}

/**
 * Whether an obligation is the one an entry owes: on its hash and its tracker.
 * An entry naming no tracker owes whatever is owed on its hash.
 *
 * @param obligation A seeding obligation.
 * @param entry The download client's entry.
 * @returns True when the entry owes it.
 */
export function bindsEntry(obligation: Obligation, entry: Download): boolean {
  return obligation.infoHash === entry.infoHash
    && (entry.tracker === null || obligation.sourceTracker === entry.tracker);
}

/** The key of the download client's entries. */
export const downloadsKey = ["/api/v1/acquisition/downloads"];

/** The key of the seeding obligations. */
export const obligationsKey = ["/api/v1/acquisition/obligations"];

/**
 * The key a media sheet's cross-seed block is cached under — its own, one entry
 * per medium: the stream's cross-seed events and the cross-seed's gestures refresh it.
 */
export const mediaCrossSeedKey = ["/api/v1/media/cross-seed"];

/**
 * Every entry the download client holds, one per tracker it runs on.
 *
 * @param enabled Whether to read at all; a block that only needs to know why the client is away reads then.
 * @returns The query, its answer in the contract's names.
 */
export function useDownloads(enabled = true) {
  return useQuery({
    queryKey: downloadsKey,
    queryFn: async () => read<Schemas["Downloads"]>(downloadsKey[0]),
    enabled,
  });
}

/**
 * Every seeding obligation, running or closed.
 *
 * @returns The query, its answer in the contract's names.
 */
export function useObligations() {
  return useQuery({
    queryKey: obligationsKey,
    queryFn: async () => read<Schemas["Obligations"]>(obligationsKey[0]),
  });
}

/** One setting of the catalogue, in the contract's names. */
export type Setting = Schemas["Setting"];

/** The address of the settings catalogue — the one the settings page reads. */
const CATALOGUE_ADDRESS = "/api/v1/config/schema";

/** The settings catalogue's read: its answer once there, and whether it failed. */
export type Catalogue = {
  /** The settings, every topic's in turn — undefined while the read is under way. */
  settings: Setting[] | undefined;
  /** Whether the read failed. */
  isError: boolean;
  /** Asks the read again. */
  retry: () => void;
};

/**
 * The settings catalogue, flattened: the SAME read the settings page makes,
 * under the same key, so both pages draw one answer. ITS WAIT AND ITS FAILURE
 * TRAVEL WITH IT: a caller must be able to tell « not yet » from « none ».
 *
 * @returns The catalogue's read.
 */
export function useSettingsCatalogue(): Catalogue {
  const query = useQuery({
    queryKey: [CATALOGUE_ADDRESS],
    queryFn: async () => read<Schemas["SettingsTopic"][]>(CATALOGUE_ADDRESS),
  });
  return {
    settings: query.data?.flatMap((topic) => topic.settings),
    isError: query.isError,
    retry: () => void query.refetch(),
  };
}

/**
 * The catalogue's settings as the cache holds them now: what a verb reads, outside a render.
 *
 * @returns The settings, every topic's in turn, or undefined while the read has not landed.
 */
export function heldCatalogue(): Setting[] | undefined {
  return sharedQueryClient?.getQueryData<Schemas["SettingsTopic"][]>([CATALOGUE_ADDRESS])
    ?.flatMap((topic) => topic.settings);
}

/** What the ratio alert says of the page's answers: per tracker, and per entry. */
export type Alert = {
  /** The trackers under their own alert threshold. */
  under: Set<string>;
  /** The trackers a failure switched off — one unit each, whatever the failure. */
  failed: Set<string>;
  /** The entries, `hash:tracker`, whose obligation is broken while they are still active. */
  breached: Set<string>;
  /** Per tracker, its broken obligations whose torrent is gone and that nobody has seen yet. */
  unseen: Map<string, number>;
  /**
   * Per tracker, its cross-seed FAILURES — the server's own count, narrowed to the
   * two failure families (OPEN 8 = A): never a mismatch, never « sans
   * correspondance ». A STATE, not an event: it leaves the count the moment its
   * pair stops reading failed, with no « seen » gesture (M5).
   */
  crossSeedFailed: Map<string, number>;
};

/**
 * The ratio alert — ONE derivation, read by every place it is drawn (§ 13).
 *
 * A tracker is in alert under its OWN threshold, never another's; a tracker a
 * failure switched off — a refused identifier, an unreachable host — counts once
 * for it, never once per torrent it affects (the cause lives on the tracker),
 * and one the operator switched off counts nothing: his choice is no fault; an obligation is in breach when it
 * is broken, neither met nor released, on an entry still in the client; a
 * broken obligation whose torrent is gone counts until it is marked seen, one
 * unit each; a cross-seed failure counts while its pair reads failed, one unit
 * each, as the server counts it.
 *
 * @param trackers The trackers' summary.
 * @param downloads The client's entries.
 * @param obligations The seeding obligations.
 * @returns What is in alert.
 */
export function alertOf(trackers: Tracker[], downloads: Download[], obligations: Obligation[]): Alert {
  return {
    // AN UNKNOWN ACCOUNT IS NEVER UNDER A THRESHOLD (K5-G6): no figure, no alert — and not a zero under it.
    under: new Set(trackers.filter((tracker) => {
      const ratio = ratioOf(tracker);
      return tracker.alertThreshold !== null && ratio !== null && ratio < tracker.alertThreshold;
    }).map((tracker) => tracker.name)),
    failed: new Set(trackers.filter((tracker) => tracker.disabled?.by === "failure")
      .map((tracker) => tracker.name)),
    breached: new Set(obligations
      .filter((obligation) => stateOf(obligation) === "broken" && downloads.some((entry) => bindsEntry(obligation, entry)))
      .map((obligation) => `${obligation.infoHash}:${obligation.sourceTracker}`)),
    unseen: new Map(trackers.map((tracker) => [
      tracker.name, tracker.brokenObligations.filter((row) => !row.seen).length,
    ])),
    crossSeedFailed: new Map(trackers.map((tracker) => [tracker.name, tracker.crossSeed.failed])),
  };
}

/**
 * The Trackers tab's badge: every unit of the alert, summed — the page's own
 * derivation read from the cache, never a second count (ruling 12, § 13).
 *
 * @returns How many things are in alert, 0 before the reads have answered.
 */
export function trackersBadge(): number {
  const trackers = sharedQueryClient?.getQueryData<Tracker[]>(trackersKey) ?? [];
  const downloads = sharedQueryClient?.getQueryData<Schemas["Downloads"]>(downloadsKey)?.downloads ?? [];
  const obligations = sharedQueryClient?.getQueryData<Schemas["Obligations"]>(obligationsKey)?.items ?? [];
  const alert = alertOf(trackers, downloads, obligations);
  const sum = (counts: Map<string, number>) => [...counts.values()].reduce((total, count) => total + count, 0);
  // THE CROSS-SEED'S FAILURES JOIN THE BADGE (ruling 12, OPEN 8 = A): failures only.
  return alert.under.size + alert.failed.size + alert.breached.size + sum(alert.unseen) + sum(alert.crossSeedFailed);
}

/**
 * The reads the badge derives from, OBSERVED on every page the bar is drawn on,
 * so a live event refetches them and the badge moves without the page open.
 */
export function useTrackersBadgeReads(): void {
  useTrackers();
  useDownloads();
  useObligations();
}
