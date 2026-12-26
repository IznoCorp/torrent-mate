// The ledger the layer answers for a tracker: invented days that end on the account's own seeded counters.
//
// THE ARITHMETIC IS THE SERVER'S (`app/trackers/ledger.py`), in the few lines the seeds need: the room is
// U / T - D, the crossing (U - T·D) / (T·d - u) days away. The real one is tested where it lives.
import { scenario } from "./scenario";
import { mockState } from "./state";
import type { components } from "../contract/types";

type Schemas = components["schemas"];
type Ledger = Schemas["TrackerLedger"];
type Figures = NonNullable<Schemas["Tracker"]["figures"]>;

const DAY_SECONDS = 86400;
const MILLISECONDS_PER_SECOND = 1000;
const HORIZON_DAYS = 365;

// A MONTH'S HALF OF INVENTED DAYS, in thousandths of the account's own totals: null for a day not read.
const UPLOADED = [null, 4, 6, 3, 5, 9, 12, 7, null, 6, 8, 5, 4, 3];
const DOWNLOADED = [null, 0, 11, 0, 2, 0, 21, 5, null, 0, 14, 0, 3, 1];
const THOUSANDTHS = 1000;

/**
 * The value a numeric setting of a tracker's economy holds.
 *
 * @param tracker The tracker's configured name.
 * @param field The setting's name in the block.
 * @returns The value, or null when no setting names one.
 */
function economyOf(tracker: string, field: string): number | null {
  const key = `tracker.providers.${tracker}.economy.${field}`;
  const raw = mockState().settings.flatMap((topic) => topic.settings).find((one) => one.key === key)?.raw;
  return typeof raw === "number" && raw > 0 ? raw : null;
}

/**
 * One threshold's room and crossing.
 *
 * @param kind Which threshold.
 * @param ratio Its value.
 * @param figures The account's counters, or null when it was never read.
 * @param trend The rate.
 * @returns The threshold.
 */
function thresholdOf(
  kind: Schemas["TrackerLedgerThreshold"]["kind"], ratio: number, figures: Figures | null, trend: Ledger["trend"],
): Schemas["TrackerLedgerThreshold"] {
  const unknown = { below: null, downloadRoomBytes: null, uploadMissingBytes: null, crossesAt: null };
  if (figures === null || trend === null) return { kind, ratio, ...unknown, outlook: "unknown" };
  const margin = figures.uploadedBytes - ratio * figures.downloadedBytes;
  const below = margin < 0;
  const eaten = ratio * trend.downloadedPerDay - trend.uploadedPerDay;
  const days = margin / eaten;
  const outlook = eaten === 0 || days < 0 ? "never" : days > HORIZON_DAYS ? "beyondYear" : "dated";
  return {
    kind, ratio, below, outlook,
    downloadRoomBytes: below ? null : Math.floor(margin / ratio),
    uploadMissingBytes: below ? Math.ceil(-margin) : null,
    crossesAt: outlook === "dated" ? trend.until + days * DAY_SECONDS : null,
  };
}

/**
 * A tracker's ledger over the fortnight that ends on the layer's day.
 *
 * @param tracker The tracker as the layer holds it.
 * @param alertThreshold Its alert threshold, as its settings hold it.
 * @returns The ledger.
 */
export function ledgerOf(
  tracker: Pick<Schemas["Tracker"], "name" | "figures">, alertThreshold: number | null,
): Ledger {
  const { figures, name } = tracker;
  const now = Math.floor(Date.parse(scenario().now) / MILLISECONDS_PER_SECOND);
  const last = UPLOADED.length - 1;
  const volume = (share: number | null, total: number | undefined): number | null =>
    share === null || total === undefined ? null : Math.round((share * total) / THOUSANDTHS);
  const days = UPLOADED.map((share, index): Schemas["TrackerLedgerDay"] => {
    const uploadedBytes = volume(share, figures?.uploadedBytes);
    return {
      day: new Date((now - (last - index) * DAY_SECONDS) * MILLISECONDS_PER_SECOND).toISOString().slice(0, 10),
      uploadedBytes,
      downloadedBytes: volume(DOWNLOADED[index], figures?.downloadedBytes),
      // THE FIRST DAY READ began in its middle; today is not over.
      state: uploadedBytes === null ? "unread" : index === last ? "running" : index === 1 ? "partial" : "whole",
    };
  });
  const perDay = (values: (number | null)[]) =>
    Math.round(values.reduce<number>((sum, value) => sum + (value ?? 0), 0) / last);
  const trend = figures === null ? null : {
    since: now - (last - 1) * DAY_SECONDS, until: now,
    uploadedPerDay: perDay(days.map((day) => day.uploadedBytes)),
    downloadedPerDay: perDay(days.map((day) => day.downloadedBytes)),
  };
  const set = [
    ["alert", alertThreshold], ["floor", economyOf(name, "account_min_ratio")], ["target", economyOf(name, "target_ratio")],
  ] as const;
  return {
    tracker: name, observedAt: figures === null ? null : now, days, trend,
    thresholds: set.flatMap(([kind, ratio]) => (ratio === null ? [] : [thresholdOf(kind, ratio, figures, trend)])),
    roomUnknownReason: figures === null ? "notRead" : null,
  };
}
