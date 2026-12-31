// Where a copy onto a disk stands: the words, said once.
//
// THE SERVER READS THE COPY AND SERVES FACTS (`FilingProgress` in the contract); the card in « En cours », the
// journey sheet, the run's page and Système's list of runs read their words from here, so one copy is never at two
// figures on two screens.
//
// AN ESTIMATE IS SAID ONLY WHERE THE SERVER FOUNDED ONE: with none, the line says it cannot be estimated yet, never a
// guess. A copy that no longer moves says so, and since when: AT WHAT TIME, not for how long, as nothing more is
// served while it stands still and a length would stay the one of the moment the page was drawn.
import i18next from "i18next";
import { doneOf, sizeOf, written } from "./byte-size";
import { momentOf } from "./clock";
import type { Schemas } from "./contract-schemas";

/** What the server serves of a copy under way. */
export type FilingProgress = Schemas["FilingProgress"];

/** A copy's share done, and the figure that says it. */
export type FilingShare = { value: number; label: string };

// THE DURATION UNITS A LINE COUNTS IN.
const MINUTE_S = 60;
const HOUR_MINUTES = 60;

// A SIZE OF THREE FIGURES, « 888 Mio ».
const WIDE = /^\d{3}/;

/**
 * A length of time as a filing's line says it: « 12 min », « 1 h 05 ».
 *
 * @param seconds The length.
 * @returns The words.
 */
function lengthOf(seconds: number): string {
  const minutes = Math.round(Math.max(0, seconds) / MINUTE_S);
  if (minutes < HOUR_MINUTES) return i18next.t("surfaces.filing.minutes", { minutes });
  return i18next.t("surfaces.filing.hours", {
    hours: Math.floor(minutes / HOUR_MINUTES),
    minutes: String(minutes % HOUR_MINUTES).padStart(2, "0"),
  });
}

/**
 * The time a copy still takes, as its sentence ends on it.
 *
 * @param seconds The server's estimate.
 * @returns The words.
 */
function timeLeft(seconds: number): string {
  if (Math.round(seconds / MINUTE_S) === 0) return i18next.t("surfaces.filing.leftUnderAMinute");
  return i18next.t("surfaces.filing.leftAbout", { length: lengthOf(seconds) });
}

/**
 * The share of a copy that is done, for its bar.
 *
 * NONE BEFORE THE FIRST BYTE IS ASKED FOR, nor where the copy cannot say its count: an empty bar over a filing that
 * waits its turn would read as a copy that does not move.
 *
 * ROUNDED DOWN: « 100 % » is only ever a copy whose every byte is there.
 *
 * @param filing The copy.
 * @returns The share from 0 to 1 with its words, or undefined where there is none to draw.
 */
export function filingShare(filing: FilingProgress): FilingShare | undefined {
  const { bytesDone, bytesTotal, state } = filing;
  if (state === "waiting" || bytesDone == null || bytesTotal == null || bytesTotal <= 0) return undefined;
  const percent = Math.floor((bytesDone / bytesTotal) * 100);
  return {
    value: bytesDone / bytesTotal,
    label: i18next.t("surfaces.filing.share", { percent: written(percent, 0) }),
  };
}

/**
 * The sentence a copy under way is said in: what it does, where to, how much of it, and how long it still takes.
 *
 * @param filing The copy.
 * @param now The instant it is read at, in milliseconds.
 * @returns The sentence.
 */
export function filingLine(filing: FilingProgress, now: number = Date.now()): string {
  const { bytesDone, bytesTotal, disk, etaSeconds, position, queueLength, since, state } = filing;
  const total = bytesTotal == null ? "" : sizeOf(bytesTotal);
  if (state === "waiting") {
    return position == null || queueLength == null
      ? i18next.t("surfaces.filing.waiting", { disk })
      : i18next.t("surfaces.filing.waitingAt", { disk, position, queue: queueLength });
  }
  if (state === "resuming") return i18next.t("surfaces.filing.resuming", { disk });
  if (state === "finishing") return i18next.t("surfaces.filing.finishing", { disk, total });
  const read = filingShare(filing);
  if (read === undefined || bytesDone == null) return i18next.t("surfaces.filing.unread", { disk, total });
  const done = sizeOf(bytesDone);
  const share = read.label;
  if (state === "stalled") {
    return i18next.t("surfaces.filing.stalled", { disk, done, total, share, moment: momentOf(since, new Date(now)) });
  }
  return etaSeconds == null
    ? i18next.t("surfaces.filing.copyingUnfounded", { disk, done, total, share })
    : i18next.t("surfaces.filing.copying", { disk, done, total, share, left: timeLeft(etaSeconds) });
}

/**
 * The same copy on one line, at a phone's width: a card's, and its journey's under the ladder. The whole sentence is its
 * run's to say.
 *
 * @param filing The copy.
 * @param now The instant it is read at, in milliseconds.
 * @returns The line.
 */
export function filingCardLine(filing: FilingProgress, now: number = Date.now()): string {
  const { bytesDone, bytesTotal, etaSeconds, position, queueLength, since, state } = filing;
  if (state === "waiting") {
    return position == null || queueLength == null
      ? i18next.t("surfaces.filingCard.waiting")
      : i18next.t("surfaces.filingCard.waitingAt", { position, queue: queueLength });
  }
  if (state === "resuming") return i18next.t("surfaces.filingCard.resuming");
  if (state === "finishing") return i18next.t("surfaces.filingCard.finishing");
  if (state === "stalled") return i18next.t("surfaces.filingCard.stalled", { moment: momentOf(since, new Date(now)) });
  const read = filingShare(filing);
  if (read === undefined || bytesDone == null || bytesTotal == null) return i18next.t("surfaces.filingCard.unread");
  const said = { ...doneOf(bytesDone, bytesTotal), share: read.label };
  if (etaSeconds == null) return i18next.t("surfaces.filingCard.copyingUnfounded", said);
  const left = Math.round(etaSeconds / MINUTE_S) === 0
    ? i18next.t("surfaces.filingCard.leftUnderAMinute") : timeLeft(etaSeconds);
  // THREE FIGURES A SIDE LEAVE NO ROOM FOR THE SHARE, which the bar under the line draws.
  return i18next.t(WIDE.test(said.total) ? "surfaces.filingCard.copyingWide" : "surfaces.filingCard.copying", { ...said, left });
}

/**
 * What the pages with the room for it add under a copy's sentence: its turn in a run that files several media, and
 * the folder it goes to.
 *
 * @param filing The copy.
 * @returns The lines.
 */
export function filingDetails(filing: FilingProgress): string[] {
  const { disk, folder, item, position, queueLength, state } = filing;
  // A FILING THAT WAITS HAS ITS PLACE IN ITS SENTENCE: here the rank is the one of a run's own media.
  const turn = state === "waiting" || position == null || queueLength == null
    ? [] : [i18next.t("surfaces.filing.turn", { item, position, queue: queueLength })];
  return [...turn, i18next.t("surfaces.filing.destination", { disk, folder })];
}
