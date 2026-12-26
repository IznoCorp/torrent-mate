// The veille: when it last ran, what it found, and the button that asks again.
//
// A SEQUENCE, NOT AN ANSWER (DOIT-6). Asked, running, then the three figures —
// each a state of its own, because a run takes minutes and an interface that
// jumps from the press to the numbers is describing a machine nobody has.
//
// THE ZERO CASE IS A SENTENCE, not three zeros. « Rien de nouveau » is what the
// veille found, and it is an answer; printing « 0 détectés, 0 disponibles, 0
// récupérés » says the same thing in the voice of a report that found something.
import { useTranslation } from "react-i18next";
import { actionButton } from "../../ui/variants/controls";
import { crossReference, crossReferenceLink, guidance, liveDot, liveStrip } from "../../ui/variants";
import { watchSubject } from "./variants";
import { WATCH_NOW, useLaunchedWatch, useWatchRun } from "./watch-run";
import { useFlights } from "../../lib/acts-in-flight";
import { detectionFigures, detectionWords, type DetectionCounts } from "./detection-words";
import { useSchedulers } from "./queries";
import { momentItRan } from "./run-list";
import { momentOf } from "../../lib/clock";
import type { ReactElement } from "react";
import type { TFunction } from "i18next";

/** What a step of a run carries when it counted something. */
type Counts = DetectionCounts & { available?: number; grabbed?: number };

/** The job a veille is, as the schedulers name it. */
const DETECTION_JOB = "follow-detect";

/** The words of a last check that did not end well, by how it ended. */
const ENDED_BADLY: Record<string, string> = {
  error: "screens.system.watchLastFailed",
  killed: "screens.system.watchLastKilled",
};

/** The words of a pass that has not ended, by where it stands. */
const NOT_ENDED: Record<string, string> = {
  queued: "screens.system.watchQueued",
  running: "screens.system.watchRunning",
};

/** The sentences a veille's found, owned-only and empty cases are said in. */
const WORDS = { found: "screens.system.detectedCount", owned: "screens.system.watchNothingOwned", nothing: "screens.system.watchNothing" };

/**
 * What a veille found, in the words its counts allow.
 *
 * ONLY WHAT WAS COUNTED IS SAID. DOIT-6's three figures are drawn when the run
 * carries all three; a run that recorded only what it detected says that, and
 * nothing is printed as a zero it never counted (§13). WHAT « DETECTED » MEANS
 * is what was found NEW — what the pass merely met already owned is said as
 * such, never as a detection (row 536 D17).
 *
 * @param counts The run's first step's counts.
 * @param t The translator.
 * @returns The sentence.
 */
export function figuresOf(counts: Counts, t: TFunction): string {
  const say = (key: string, options?: { count: number }) => t(key, options);
  const { available, grabbed } = counts;
  const { found } = detectionFigures(counts);
  if (counts.detected !== undefined && available !== undefined && grabbed !== undefined) {
    return found + available + grabbed === 0
      ? detectionWords(counts, say, WORDS)
      : t("screens.system.watchFigures", { detected: found, available, grabbed });
  }
  return detectionWords(counts, say, WORDS);
}

/**
 * A settled check's line: when it ran, then what it found.
 *
 * THE DATE STAYS once the operator's own check has ended (row 536 D17): it was printed only at rest, so
 * pressing the button replaced « Dernière vérification : 21/12 03 h 30 » by a bare figure.
 *
 * @param run The run, from the history or read by its uid.
 * @param t The translator.
 * @returns The line.
 */
function lastCheck(
  run: Parameters<typeof momentItRan>[0] & { steps?: { counts?: unknown }[] | null },
  t: TFunction,
): string {
  const counts = (run.steps?.[0]?.counts ?? {}) as Counts;
  // THE MOMENT ALONE: « Dernière vérification : début 26/12 03 h 30 — … » carried the history's « début » into a
  // sentence that already says what the moment is.
  return `${t("screens.system.watchLast", { when: momentItRan(run) })} ${figuresOf(counts, t)}`;
}

/**
 * The veille's block: its last run, its figures, and its button.
 *
 * @returns The block, in whichever of DOIT-6's states the run is in.
 */
export function WatchBlock(): ReactElement {
  const { t } = useTranslation();
  const launched = useLaunchedWatch();
  // THE ASK IS OUT: the button says so and takes no second press.
  const asking = useFlights().has(WATCH_NOW);
  const { data: run } = useWatchRun(launched?.runUid);
  // AT REST, THE LAST VEILLE THE SERVER NAMES — the job's last pass, a fact it serves whatever the history's
  // first page holds: read from that page, a check older than fifty runs read « jamais lancée ».
  const { data: schedulers, isError: unread } = useSchedulers();
  const job = schedulers?.find((one) => one.id === DETECTION_JOB);
  const failed = job?.lastOutcome != null && job.lastOutcome in ENDED_BADLY;
  // ITS FIGURES ARE THE RUN'S, read by the uid the job names; a check that failed found nothing to count.
  const { data: last } = useWatchRun(launched === undefined && !failed ? job?.lastRunUid ?? undefined : undefined);
  // WHERE THE LAST PASS STANDS: the run's own answer once it is read, the schedulers' before. The job's last
  // pass is its newest one WHATEVER ITS OUTCOME, so a pass nobody launched from this screen (the night's,
  // another tab's) is named while it still runs: it is said running, and « Dernière vérification » dates only
  // a pass that has ended, with what it found.
  const standing = job?.lastAt == null ? undefined : last?.outcome ?? job.lastOutcome ?? undefined;
  const endedBadly = standing ? ENDED_BADLY[standing] : undefined;
  const notEnded = standing ? NOT_ENDED[standing] : undefined;
  const live = !launched?.failed && (run?.outcome ?? standing) === "running";

  // A FAILED CHECK LEADS TO ITS PASSAGE, where its error is said in full: the sentence alone said that it failed.
  const failedRun = launched === undefined && run === undefined && endedBadly !== undefined ? job?.lastRunUid : undefined;

  return (
    <div data-part="levers/watch">
      {/* THE BLOCK NAMES WHAT IT CHECKS: under the automatic-processing switch, « Dernière vérification » and
          « Vérifier maintenant » read as that switch's. */}
      <h3 className={watchSubject()} data-part="levers/watch-subject">{t("panels.standby.title")}</h3>
      {/* WHILE A VEILLE RUNS, the line is the live strip Découvrir draws: its dot
          is seen, and it says the run is going now. */}
      <div className={live ? liveStrip() : guidance()} data-part="levers/figures">
        {launched?.failed ? (
          t("screens.system.watchFailed")
        ) : run === undefined ? (
          schedulers === undefined ? (unread ? t("screens.system.unavailable") : t("surfaces.reading")) : job === undefined || job.lastAt === null ? (
            t("screens.system.watchIdle")
          ) : endedBadly !== undefined ? (
            // A FAILED CHECK IS SAID FAILED, never worded as a check that found something.
            t(endedBadly, { when: momentOf(job.lastAt) })
          ) : notEnded !== undefined ? (
            // A CHECK THAT HAS NOT ENDED HAS FOUND NOTHING YET: no date of a « last » check, no figure.
            <>
              {live ? <span className={liveDot()} data-part="levers/live-dot" /> : null}
              {t(notEnded)}
            </>
          ) : last === undefined ? (
            t("screens.system.watchLastAt", { when: momentOf(job.lastAt) })
          ) : (
            lastCheck(last, t)
          )
        ) : run.outcome === "queued" ? (
          t("screens.system.watchQueued")
        ) : run.outcome === "running" ? (
          <>
            <span className={liveDot()} data-part="levers/live-dot" />
            {t("screens.system.watchRunning")}
          </>
        ) : run.outcome === "error" ? (
          t("screens.system.watchFailed")
        ) : (
          lastCheck(run, t)
        )}
      </div>
      {failedRun ? (
        <button className={crossReference()} data-part="levers/watch-run" data-run={failedRun}>
          <span className={crossReferenceLink()}>{t("screens.system.watchSeeRun")}</span>
        </button>
      ) : null}
      <button className={actionButton({ kind: "cardFoot" })} data-part="levers/watch-now" data-watch-now=""
        disabled={asking} aria-busy={asking || undefined}>
        {t(asking ? "screens.system.watchAsked" : "screens.system.watchNow")}
      </button>
    </div>
  );
}
