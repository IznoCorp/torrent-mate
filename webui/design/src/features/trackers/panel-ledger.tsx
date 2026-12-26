// A tracker's ledger, as a block of its panel (the ratio module, form B part 1): what the account
// uploaded and downloaded day by day, its rate, and the room before each threshold.
//
// MEASURE AND SHOW: nothing here starts, prefers or stops a download, and nothing hints at it.
//
// A FIGURE SAYS WHAT IT IS. A day nothing measures is a dashed ghost and says why (not read, or too few
// readings), never a zero; a day partly read says « au moins »; the rate names the period it rests on; a
// room nothing can compute reads « inconnu », with its reason. And the volumes are the ACCOUNT's, shared by
// three environments and the torrents added by hand: the block says so before the first figure.
import { useState, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import i18next from "i18next";
import { registerBlock } from "../../ui/panel/contract";
import { Legend, type LegendEntry } from "../../ui/legend";
import { SkeletonLine, SurfaceError } from "../../ui/state-surfaces";
import {
  cardCaption, dayChart, dayChartBar, dayChartColumn, dayChartEnds, dayChartGhost, dayChartHalf, dayChartReading,
  factDetail, factList, factName, factRow, factRowBody, factValue, ruleNote, sectionHeading, sheetFacts,
} from "../../ui/variants";
import { sizeOf, written } from "../../lib/byte-size";
import { dayOf, epochOfDay } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";
import { useLedger } from "./queries";

declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    /** A tracker's ledger: the block reads it by the tracker's configured name. */
    trackerLedger: { tracker: string };
  }
}

type Ledger = Schemas["TrackerLedger"];
type LedgerDay = Schemas["TrackerLedgerDay"];
type LedgerThreshold = Schemas["TrackerLedgerThreshold"];

// The least a bar that is not zero is drawn at, in per cent of its half: small is not none.
const LEAST_BAR = 3;

/**
 * A sentence of the ledger, in the interface's language.
 *
 * @param key The sentence's key under the ledger's words.
 * @param values What it names.
 * @returns The sentence.
 */
function say(key: string, values: Record<string, string> = {}): string {
  return i18next.t(`screens.trackers.ledger.${key}`, values);
}

/**
 * A day of the ledger in words: its date, its two volumes, and how much of the day they cover.
 *
 * @param day The day.
 * @returns The sentence.
 */
export function daySentence(day: LedgerDay): string {
  const date = dayOf(epochOfDay(day.day));
  if (day.uploadedBytes === null || day.downloadedBytes === null) {
    // READ AND NOT MEASURED IS NOT « NO READING »: the first reading after an outage has nothing to be compared to.
    return say(day.state === "unmeasured" ? "day.unmeasured" : "day.unread", { date });
  }
  return say(`day.${day.state}`, {
    date, uploaded: sizeOf(day.uploadedBytes), downloaded: sizeOf(day.downloadedBytes),
  });
}

/**
 * The room before a threshold, short enough for a value: what can still be downloaded, or the upload missing.
 *
 * @param threshold The threshold.
 * @returns The value.
 */
export function roomWords(threshold: LedgerThreshold): string {
  if (threshold.downloadRoomBytes !== null) return say("room", { volume: sizeOf(threshold.downloadRoomBytes) });
  if (threshold.uploadMissingBytes !== null) return say("missing", { volume: sizeOf(threshold.uploadMissingBytes) });
  return say("unknown");
}

/**
 * What a threshold's sub-line says: what its value counts, then when the present rate crosses it.
 *
 * @param threshold The threshold.
 * @returns The sentences.
 */
export function outlookWords(threshold: LedgerThreshold): string {
  if (threshold.below === null) return say("outlook.unknown");
  const way = threshold.below ? "below" : "above";
  const when = threshold.outlook === "unknown"
    ? say("outlook.unknown")
    : say(`outlook.${way}.${threshold.outlook}`, {
      date: threshold.crossesAt === null ? "" : dayOf(threshold.crossesAt),
    });
  return `${say(`counts.${way}`)} ${when}`;
}

/**
 * The height of a bar, in per cent of its half.
 *
 * @param bytes The volume.
 * @param peak The period's largest volume, either way.
 * @returns The height, 0 for a volume of 0.
 */
export function barHeight(bytes: number, peak: number): number {
  return bytes === 0 || peak === 0 ? 0 : Math.max(LEAST_BAR, Math.round((bytes / peak) * 100));
}

/**
 * The period's days, two bars each on one scale, and the sentence of the day chosen — today's until one is.
 *
 * @param props.days The days, oldest first.
 * @returns The chart.
 */
function LedgerChart({ days }: { days: LedgerDay[] }): ReactElement {
  const [chosen, choose] = useState<string | null>(null);
  const selected = days.find((day) => day.day === chosen) ?? days[days.length - 1];
  const peak = Math.max(0, ...days.flatMap((day) => [day.uploadedBytes ?? 0, day.downloadedBytes ?? 0]));
  const entries: LegendEntry[] = [
    { key: "uploaded", tone: "info", label: say("legend.uploaded") },
    { key: "downloaded", tone: "waiting", label: say("legend.downloaded") },
  ];
  if (days.some((day) => day.uploadedBytes === null)) {
    entries.push({ key: "unknown", tone: "unknown", label: say("legend.unknown") });
  }
  return (
    <>
      <Legend entries={entries} />
      <div className={dayChart()} data-part="trackers/ledger-chart" role="group" aria-label={say("chartLabel")}>
        {days.map((day) => (
          <button key={day.day} type="button" className={dayChartColumn({ selected: day === selected })}
            data-part="trackers/ledger-day" data-state={day.state} aria-pressed={day === selected}
            aria-label={daySentence(day)} onClick={() => choose(day.day)}>
            <span className={dayChartHalf({ side: "up" })}>
              {day.uploadedBytes === null ? <span className={dayChartGhost()} /> : (
                <span className={dayChartBar({ tone: "info", faint: day.state === "partial" })}
                  style={{ height: `${barHeight(day.uploadedBytes, peak)}%` }} />
              )}
            </span>
            <span className={dayChartHalf({ side: "down" })}>
              {day.downloadedBytes === null ? null : (
                <span className={dayChartBar({ tone: "waiting", faint: day.state === "partial" })}
                  style={{ height: `${barHeight(day.downloadedBytes, peak)}%` }} />
              )}
            </span>
          </button>
        ))}
      </div>
      <div className={dayChartEnds()}>
        <span>{dayOf(epochOfDay(days[0].day))}</span>
        {peak === 0 ? null : <span>{say("peak", { volume: sizeOf(peak) })}</span>}
        <span>{say("today")}</span>
      </div>
      <p className={dayChartReading()} data-part="trackers/ledger-reading" aria-live="polite">{daySentence(selected)}</p>
    </>
  );
}

/**
 * The rate, then each threshold with its room and its date.
 *
 * @param props.ledger The ledger.
 * @returns The rows.
 */
function LedgerFacts({ ledger }: { ledger: Ledger }): ReactElement {
  const { trend, thresholds } = ledger;
  return (
    <ul className={`${factList()} ${sheetFacts()}`} data-part="trackers/ledger-facts">
      <li className={factRow()} data-part="trackers/ledger-trend">
        <div className={factRowBody()}>
          <span className={factName()}>{say("trend")}</span>
          {trend === null ? <span className={factValue()}>{say("unknown")}</span> : null}
          <span className={factDetail()}>
            {trend === null ? say("trendUnknown") : say("trendDetail", {
              uploaded: sizeOf(trend.uploadedPerDay), downloaded: sizeOf(trend.downloadedPerDay),
              since: dayOf(trend.since), until: dayOf(trend.until),
            })}
          </span>
        </div>
      </li>
      {thresholds.map((threshold) => (
        <li key={threshold.kind} className={factRow()} data-part="trackers/ledger-threshold" data-kind={threshold.kind}>
          <div className={factRowBody({ valueWraps: true })}>
            <span className={factName()}>{say(`kinds.${threshold.kind}`, { ratio: written(threshold.ratio, 2) })}</span>
            <span className={factValue()}>{roomWords(threshold)}</span>
            <span className={factDetail()}>{outlookWords(threshold)}</span>
          </div>
        </li>
      ))}
    </ul>
  );
}

/**
 * The whole ledger, once it is read.
 *
 * @param props.ledger The ledger.
 * @returns The chart, the facts, and why the room is unknown when it is.
 */
export function LedgerView({ ledger }: { ledger: Ledger }): ReactElement {
  return (
    <>
      <LedgerChart days={ledger.days} />
      <LedgerFacts ledger={ledger} />
      {ledger.roomUnknownReason === null ? null : (
        <p className={ruleNote()} data-part="trackers/ledger-room-reason" data-reason={ledger.roomUnknownReason}>
          {say(`roomReasons.${ledger.roomUnknownReason}`)}
        </p>
      )}
    </>
  );
}

/**
 * The block: its title, whose volumes they are, and the ledger, its wait or its failure.
 *
 * @param props.tracker The tracker's configured name.
 * @returns The block.
 */
function TrackerLedgerBlock({ tracker }: { tracker: string }): ReactElement {
  const { t } = useTranslation();
  const query = useLedger(tracker);
  return (
    <section className={sheetFacts()} data-part="trackers/ledger">
      <h3 className={sectionHeading()}>{t("screens.trackers.ledger.title")}</h3>
      <p className={cardCaption()}>{t("screens.trackers.ledger.shared")}</p>
      {query.data !== undefined ? <LedgerView ledger={query.data} /> : query.isError ? (
        <SurfaceError subject={t("screens.trackers.ledger.errorSubject")} failure={query.error}
          onRetry={() => void query.refetch()} />
      ) : <SkeletonLine width="wide" />}
    </section>
  );
}

registerBlock("trackerLedger", (block) => <TrackerLedgerBlock tracker={block.tracker} />);
