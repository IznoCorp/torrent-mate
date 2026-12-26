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
import { detectionWords, unreadWords, type DetectionCounts } from "./detection-words";
import { runErrorInWords } from "../../lib/reasons";
import { useSchedulers } from "./queries";
import { momentItRan } from "./run-list";
import { momentOf } from "../../lib/clock";
import type { ReactElement } from "react";
import type { TFunction } from "i18next";

/** The job a veille is, as the schedulers name it. */
const DETECTION_JOB = "follow-detect";
/** The job that searches what a veille found. */
const SEARCH_JOB = "search";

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
 * What a veille found and what became of it, in the words its counts allow.
 *
 * ONLY WHAT WAS COUNTED IS SAID (`detection-words.ts`): DOIT-6's three figures when the run carries them, what is
 * still to search with the moment the next search runs, and what the check could not read.
 *
 * @param counts The run's first step's counts.
 * @param t The translator.
 * @param searchAt When the next scheduled search runs, epoch seconds; none when it is off or not read yet.
 * @returns The sentences.
 */
export function figuresOf(counts: DetectionCounts, t: TFunction, searchAt?: number | null): string {
  const say = (key: string, options?: { count: number }) => t(key, options);
  const found = detectionWords(counts, say, WORDS);
  const next = (counts.unsearched ?? 0) > 0 && searchAt != null
    ? [t("screens.system.watchNextSearch", { when: momentOf(searchAt) })]
    : [];
  return [found.endsWith(".") || counts.available === undefined ? found : `${found}.`, ...next, ...unreadWords(counts, say)].join(" ");
}

/**
 * A failed check's line: that it failed, then why, in the words the run's own page uses.
 *
 * @param line What failed, and when.
 * @param run The run, once read.
 * @returns The line.
 */
function failedCheck(line: string, run: Parameters<typeof runErrorInWords>[0] | undefined): string {
  const why = run === undefined ? null : runErrorInWords(run);
  return why === null ? line : `${line} ${why}`;
}

/**
 * A settled check's line: when it ran, then what it found.
 *
 * THE DATE STAYS once the operator's own check has ended (row 536 D17): it was printed only at rest, so
 * pressing the button replaced « Dernière vérification : 21/12 03 h 30 » by a bare figure.
 *
 * @param run The run, from the history or read by its uid.
 * @param t The translator.
 * @param searchAt When the next scheduled search runs, epoch seconds.
 * @returns The line.
 */
function lastCheck(
  run: Parameters<typeof momentItRan>[0] & { steps?: { counts?: unknown }[] | null },
  t: TFunction,
  searchAt: number | null | undefined,
): string {
  const counts = (run.steps?.[0]?.counts ?? {}) as DetectionCounts;
  // THE MOMENT ALONE: « Dernière vérification : début 26/12 03 h 30 — … » carried the history's « début » into a
  // sentence that already says what the moment is.
  return `${t("screens.system.watchLast", { when: momentItRan(run) })} ${figuresOf(counts, t, searchAt)}`;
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
  const searchAt = schedulers?.find((one) => one.id === SEARCH_JOB)?.nextAt;
  // ITS FIGURES ARE THE RUN'S, and so is the reason it failed: read by the uid the job names.
  const { data: last } = useWatchRun(launched === undefined ? job?.lastRunUid ?? undefined : undefined);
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
            failedCheck(t(endedBadly, { when: momentOf(job.lastAt) }), last)
          ) : notEnded !== undefined ? (
            // A CHECK THAT HAS NOT ENDED HAS FOUND NOTHING YET: no date of a « last » check, no figure.
            <>
              {live ? <span className={liveDot()} data-part="levers/live-dot" /> : null}
              {t(notEnded)}
            </>
          ) : last === undefined ? (
            t("screens.system.watchLastAt", { when: momentOf(job.lastAt) })
          ) : (
            lastCheck(last, t, searchAt)
          )
        ) : run.outcome === "queued" ? (
          t("screens.system.watchQueued")
        ) : run.outcome === "running" ? (
          <>
            <span className={liveDot()} data-part="levers/live-dot" />
            {t("screens.system.watchRunning")}
          </>
        ) : run.outcome === "error" ? (
          failedCheck(t("screens.system.watchFailed"), run)
        ) : (
          lastCheck(run, t, searchAt)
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
