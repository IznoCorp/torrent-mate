// The « Trackers » tab: one row per configured tracker.
//
// EACH ROW IS ITS OWN TRACKER'S, never an average: the ratio, the trend said in
// words and the Download / Upload volumes are the ones its own answer carries
// (§ 18, NE-DOIT-PAS-1). The rows keep the configuration's order — never
// re-sorted by ratio, which would move the row being read.
//
// A ROW OPENS ITS PANEL, as a torrent's card does (the operator's Q3: « de la
// cohérence partout »), and keeps ONE control of its own at its end: the
// activation switch, « facilement ». It files the SAME pending edit Réglages
// files for `tracker.providers.<name>.enabled`, written by the same save bar —
// one write, two doors. A tracker a failure switched off says why; switching it
// back on while the failure persists is REFUSED by the engine, and the refusal
// stays under the row, in the engine's words, never a toast that leaves.
import { useRights } from "../../lib/account";
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import i18next from "i18next";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { Markup, emptyNoteMarkup } from "../../ui/markup";
import { Legend } from "../../ui/legend";
import { Switch } from "../../ui/switch";
import { useStoreContent } from "../../lib/store-access";
import { pendingEdits, type WriteRefusal } from "../../lib/pending-edits-door";
import { writeRefusalWords } from "../../lib/refusal";
import {
  chip, emptyNote, factDetail, factList, factName, factRow, factRowBody, factValue, surfaceError, type ChipTone,
} from "../../ui/variants";
import { written } from "../../lib/byte-size";
import { trackerName } from "../../lib/tracker-name";
import { dayOf, volumeOf } from "./format";
import { ratioOf } from "../../lib/tracker-figures";
import { legendOf, type Code } from "./torrent-card";
import { rosterLine } from "./cross-seed-state";
import { pointsLine } from "./points";
import { activationOf, activationSetting, awaitingRestartWords, isOn, savedAwaitingRestart } from "./activation";
import { fileName, savedFile } from "../../lib/setting-files";
import { alertOf, useDownloads, useObligations, useSettingsCatalogue, useTrackers, type Alert, type Setting, type Tracker } from "./queries";

// The status of a write the engine refuses: the value will not be taken.
const REFUSED = 422;

/** One chip a row wears, the word its legend entry says, and the part its readers find it by. */
type RosterMark = { tone: ChipTone; label: string; word: string; part: string };

/**
 * Why a tracker a failure switched off is off, and since when.
 *
 * @param tracker The tracker, as its own answer carries it.
 * @returns The sentence, or null unless a failure switched it off.
 */
export function failureSentence(tracker: Tracker): string | null {
  const off = tracker.disabled;
  if (off === null || off.by !== "failure") return null;
  return i18next.t("screens.trackers.failureSince", {
    reason: i18next.t(`screens.trackers.failureReasons.${off.reason ?? "other"}`),
    date: off.since === null ? "?" : dayOf(off.since),
  });
}

/**
 * Why a tracker with no client is off.
 *
 * @param tracker The tracker, as its own answer carries it.
 * @returns The sentence, or null unless the engine has no client for it.
 */
export function noClientSentence(tracker: Tracker): string | null {
  return tracker.disabled?.by === "noClient" ? i18next.t("screens.trackers.noClient") : null;
}

/**
 * Why a tracker's ratio is unknown, in the operator's words (DOIT-2: every « nothing » has its reason shown).
 *
 * @param tracker The tracker, as its own answer carries it.
 * @returns The sentence, or null when its ratio is known.
 */
export function ratioReasonWords(tracker: Pick<Tracker, "ratioUnknownReason">): string | null {
  const reason = tracker.ratioUnknownReason;
  return reason === null ? null : i18next.t(`screens.trackers.ratioUnknownReasons.${reason}`);
}

/**
 * The chips one row wears — the row and the legend read this one derivation.
 *
 * @param tracker The tracker, as its own answer carries it.
 * @param alert The page's one alert derivation.
 * @returns The chips, in the order they are read.
 */
export function rosterMarks(tracker: Tracker, alert: Alert): RosterMark[] {
  const say = (key: string, values: Record<string, unknown> = {}) => i18next.t(`screens.trackers.${key}`, values);
  const marks: RosterMark[] = [];
  if (tracker.disabled !== null) {
    const byFailure = tracker.disabled.by === "failure";
    marks.push({
      tone: byFailure ? "danger" : "neutral",
      label: say("disabledByOperator"),
      word: say(byFailure ? "legendFailure" : tracker.disabled.by === "noClient" ? "legendNoClient" : "legendOperator"),
      part: "trackers/disabled",
    });
  }
  if (alert.under.has(tracker.name)) {
    marks.push({
      tone: "warning",
      label: say("alertBelowThreshold", { threshold: written(tracker.alertThreshold ?? 0, 2) }),
      word: say("legendAlert"),
      part: "trackers/alert",
    });
  }
  const unseen = alert.unseen.get(tracker.name) ?? 0;
  if (unseen > 0) {
    marks.push({
      tone: "danger", label: say("brokenObligations", { count: unseen }), word: say("legendBroken"),
      part: "trackers/broken-obligations",
    });
  }
  return marks;
}

/**
 * The line saying why a tracker's write failed.
 *
 * A REFUSAL (422) IS THE ENGINE'S ANSWER, said by its code and the reason it
 * names; one that carries no code keeps its message. Any other failure left the
 * edit pending and is worded by its code in the reader's language.
 *
 * @param props.refusal What the write earned.
 * @returns The line.
 */
export function WriteRefusalLine({ refusal }: { refusal: WriteRefusal }): ReactElement {
  const { t } = useTranslation();
  const refused = refusal.status === REFUSED;
  return (
    <p className={surfaceError({ tone: "danger" })} role="status" data-part="trackers/refusal"
      data-status={refusal.status}>
      <b>{t(refused ? "screens.trackers.refusedLead" : "screens.trackers.writeFailedLead")}</b>
      {writeRefusalWords(refusal)}
    </p>
  );
}

/**
 * One tracker's row: its summary, which opens its panel, and its switch.
 *
 * @param props.tracker The tracker, as its own answer carries it.
 * @param props.alert The page's one alert derivation.
 * @param props.settings The catalogue's settings, or undefined while unread.
 * @returns The row.
 */
function TrackerRow({ tracker, alert, settings }: {
  tracker: Tracker; alert: Alert; settings: readonly Setting[] | undefined;
}): ReactElement {
  const { t } = useTranslation();
  // THE IDENTITY IS THE CATALOGUE'S: null while it is unread, and for a setting no save writes.
  const identity = activationSetting(tracker.name, settings);
  // HELD BY A FILE EDITED BY HAND: the row says where, in place of a switch that would file nothing.
  const held = activationOf(tracker.name, settings);
  const byHand = held !== undefined && !savedFile(held.file) ? fileName(held.file) : null;
  // THE SWITCH DRAWS THE PENDING VALUE when an edit waits, else the one a save wrote and the restart will load,
  // else the served one.
  const pending = identity === null ? undefined : pendingEdits()?.pending(identity);
  const saved = savedAwaitingRestart(tracker, held);
  const on = pending === undefined ? saved ?? isOn(tracker) : pending.value === true;
  const awaiting = awaitingRestartWords(saved);
  const refusal = identity === null ? undefined : pendingEdits()?.refusal(identity);
  const control = useRights().holds("trackers.control");
  const marks = rosterMarks(tracker, alert);
  // UNKNOWN IS SAID, never drawn as a zero (K5-G6): no figures, no ratio, no volumes, no trend.
  const ratio = ratioOf(tracker);
  const { figures, trend } = tracker;
  return (
    <li className={factRow({ withControl: true })} data-part="trackers/entry" data-tracker={tracker.name}
      data-enabled={String(isOn(tracker))}>
      {/* THE NAME AND THE RATIO ON ONE LINE of the body's grid, as a fact row is designed. */}
      <button className={factRowBody({ withTarget: true })} data-part="trackers/body" data-tracker-open={tracker.name}>
        {/* THE NAME RÉGLAGES WRITES (« LaCale »), the configuration key staying the row's address. */}
        <span className={factName()} data-part="trackers/name">{trackerName(tracker.name)}</span>
        <span className={factValue()} data-part="trackers/ratio">
          {ratio === null ? t("screens.trackers.ratioUnknown") : t("screens.trackers.ratio", { ratio: written(ratio, 2) })}
        </span>
        {tracker.ratioUnknownReason === null ? null : (
          <span className={factDetail()} data-part="trackers/ratio-reason" data-reason={tracker.ratioUnknownReason}>
            {ratioReasonWords(tracker)}
          </span>
        )}
        {isOn(tracker) && trend !== null ? (
          <span className={factDetail()} data-part="trackers/trend">
            {t("screens.trackers.trend", { trend: t(`screens.trackers.trends.${trend}`) })}
          </span>
        ) : null}
        {isOn(tracker) && figures !== null ? (
          <span className={factDetail()} data-part="trackers/volumes">
            {t("screens.trackers.volumes", {
              downloaded: volumeOf(figures.downloadedBytes),
              uploaded: volumeOf(figures.uploadedBytes),
            })}
          </span>
        ) : null}
        {isOn(tracker) && figures !== null && figures.points !== null ? (
          <span className={factDetail()} data-part="trackers/points" data-unit={figures.points.unit}>
            {pointsLine(figures.points)}
          </span>
        ) : null}
        {failureSentence(tracker) === null ? null : (
          <span className={factDetail()} data-part="trackers/failure">{failureSentence(tracker)}</span>
        )}
        {noClientSentence(tracker) === null ? null : (
          <span className={factDetail()} data-part="trackers/no-client">{noClientSentence(tracker)}</span>
        )}
        {/* ITS CROSS-SEED AT REST, on its own line of the body's grid, never beside the ratio (S1). */}
        <span className={factDetail()} data-part="trackers/cross-seed"
          data-engine={String(tracker.crossSeed.engineEnabled)} data-own={String(tracker.crossSeed.enabled)}
          data-active={tracker.crossSeed.active} data-failed={tracker.crossSeed.failed}>
          {rosterLine(tracker.crossSeed)}
        </span>
        {marks.length > 0 ? (
          <span className={factDetail({ holds: "chips" })}>
            {marks.map((mark) => (
              <span key={mark.part} className={chip({ tone: mark.tone })} data-part={mark.part} data-tone={mark.tone}
                data-reason={mark.part === "trackers/disabled" ? tracker.disabled?.reason ?? "" : undefined}>
                {mark.label}
              </span>
            ))}
          </span>
        ) : null}
        {awaiting === null ? null : (
          <span className={factDetail()} data-part="trackers/awaits-restart">{awaiting}</span>
        )}
        {control && byHand !== null ? (
          <span className={factDetail()} data-part="trackers/by-hand">{t("screens.trackers.byHand", { file: byHand })}</span>
        ) : null}
      </button>
      {/* THE SWITCH IS A WRITE (`trackers.control`): the entry still says its state. ABSENT TOO where no
          save writes its setting, and where the engine has no client for the tracker — its block does
          nothing, so the switch would write a setting that changes nothing: a control is absent or it acts. */}
      {control && identity !== null && tracker.disabled?.by !== "noClient" ? <Switch checked={on} label={t("screens.trackers.switchLabel", { tracker: trackerName(tracker.name) })}
        data-part="trackers/switch" data-tracker-switch={tracker.name} /> : null}
      {refusal === undefined ? null : <WriteRefusalLine refusal={refusal} />}
    </li>
  );
}

/**
 * The « Trackers » tab.
 *
 * @returns The roster under its legend, or the sentence saying none is
 *     configured; while the read is in flight, its skeletons, and when it
 *     failed, the failure.
 */
export function TrackersTab(): ReactElement {
  const { t } = useTranslation();
  // A PENDING EDIT FILED BY THE SWITCH is a store bump, never a new answer: the
  // tab listens to it, so the switch moves under the finger.
  useStoreContent((content) => content.version);
  const read = useTrackers();
  const trackers = read.data;
  const { data: downloads } = useDownloads();
  const { data: obligations } = useObligations();
  // THE SAME CATALOGUE Réglages reads, so the switch can file its edit — and the
  // panel's policy rows read it too.
  const { settings } = useSettingsCatalogue();
  // THE READ IN FLIGHT, OR FAILED, IS SAID — never an empty tab standing for either.
  if (read.isError) {
    return <SurfaceError
        subject={t("screens.trackers.errorSubject")}
        failure={read.error ?? undefined}
        onRetry={() => void read.refetch()}
      />;
  }
  if (!trackers) return <Skeletons count={3} shape="card" />;
  const alert = alertOf(trackers, downloads?.downloads ?? [], obligations?.items ?? []);
  if (trackers.length === 0) {
    return (
      <Markup
        className={emptyNote()} data-part="empty-state"
        html={emptyNoteMarkup(t("screens.trackers.empty"), t("screens.trackers.emptyBody"))}
      />
    );
  }
  // THE LEGEND READS THE CHIPS THE ROWS DRAW, only those present.
  const codes: Code[] = trackers.flatMap((tracker) =>
    rosterMarks(tracker, alert).map((mark): Code => ({ kind: "chip", tone: mark.tone, word: mark.word })));
  return (
    <>
      <Legend entries={legendOf(codes)} />
      <ol className={factList({ paired: true })} data-part="trackers/roster">
        {trackers.map((tracker) => <TrackerRow key={tracker.name} tracker={tracker} alert={alert} settings={settings} />)}
      </ol>
    </>
  );
}
