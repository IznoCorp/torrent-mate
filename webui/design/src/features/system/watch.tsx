// The veille: when it last ran, what it found, and the button that asks again.
//
// A SEQUENCE, NOT AN ANSWER (DOIT-6). Asked, running, then the three figures —
// each a state of its own, because a run takes minutes and an interface that
// jumps from the press to the numbers is describing a machine nobody has.
//
// THE ZERO CASE IS A SENTENCE, not three zeros. « Rien de nouveau » is what the
// veille found, and it is an answer; printing « 0 détectés, 0 disponibles, 0
// récupérés » says the same thing in the voice of a report that found something.
//
// ONE TAP DETECTS, SEARCHES AND TAKES (the operator, 2026-12-26): the figures fill in while the run goes, and its
// end says why what it detected was not taken. What a tap does is written above the button, since it can download.
import { useTranslation } from "react-i18next";
import { actionButton } from "../../ui/variants/controls";
import { crossReference, crossReferenceLink, guidance, liveDot, liveStrip } from "../../ui/variants";
import { watchEffect, watchSubject } from "./variants";
import { useCheckBusy, useLaunchedWatch, useWatchRun } from "./watch-run";
import { useRights } from "../../lib/account";
import { checkScope } from "../../lib/check-scope";
import { grabFailedSentence, refusalVerdict } from "../../lib/follow-outcome";
import { detectionWords, endedWords, unreadWords, type DetectionCounts } from "./detection-words";
import { runErrorInWords } from "../../lib/reasons";
import { useSchedulers } from "./queries";
import { momentItRan } from "./run-list";
import { momentOf } from "../../lib/clock";
import type { ReactElement } from "react";
import type { TFunction } from "i18next";
import type { components } from "../../contract/types";

/** The job a veille is, as the schedulers name it. */
export const DETECTION_JOB = "follow-detect";
/** The job that searches what a veille found. */
const SEARCH_JOB = "search";

/** What a detection's step serves of itself. */
type DetectionStep = { counts?: unknown; notTaken?: NotTaken[] };
/** Why media a detection opened were searched and are not taken. */
type NotTaken = components["schemas"]["NotTaken"];
/** The code of a check whose search concluded nothing. */
const INCONCLUSIVE = "search_inconclusive";

/** The words of a last check that did not end well, by how it ended. */
const ENDED_BADLY: Record<string, string> = {
  error: "screens.system.watchLastFailed",
  killed: "screens.system.watchLastKilled",
  incomplete: "screens.system.watchLastIncomplete",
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
  const ended = endedWords(counts, say);
  return [
    found.endsWith(".") || counts.available === undefined ? found : `${found}.`,
    ...next, ...(ended === null ? [] : [`${ended}.`]), ...unreadWords(counts, say),
  ].join(" ");
}

/**
 * Why one cause held media back, in the words a follow's card says it.
 *
 * @param held The cause, as the server serves it.
 * @param t The translator.
 * @returns The sentence.
 */
function whyNotTaken(held: NotTaken, t: TFunction): string {
  const failed = grabFailedSentence(held.grabFailed, t);
  if (failed !== null) return failed;
  if (held.inconclusive === true) return t("screens.acquisition.searchInconclusive");
  if (held.refusals === undefined) return t("surfaces.card.searchVerdictBare");
  const verdict = refusalVerdict(held.refusals, t);
  return verdict === null ? t("screens.acquisition.noConformRelease") : t("screens.acquisition.verdictSentence", { verdict });
}

/**
 * What was detected and is not taken, one sentence per cause: the ceiling, the freeleech, the language…
 *
 * @param step The detection's step.
 * @param t The translator.
 * @param code The run's own failure, which is said already.
 * @returns The sentences; none when everything detected was taken, or is not searched yet.
 */
function notTakenWords(step: DetectionStep | undefined, t: TFunction, code?: string | null): string[] {
  return (step?.notTaken ?? [])
    .filter((held) => !(held.inconclusive === true && code === INCONCLUSIVE))
    .map((held) => t("screens.system.watchNotTaken", { count: held.count, why: whyNotTaken(held, t) }));
}

/**
 * The line of a check that did not end well: how, why in the words the run's own page uses, then what it had done.
 *
 * WHAT IT HAD DONE STAYS TRUE: a check whose search the trackers did not answer has detected media all the same, and
 * one cut on its way may have taken some. A check that failed before its detection ended carries no such figure.
 *
 * @param line What failed or was cut, and when.
 * @param run The run, once read.
 * @param t The translator.
 * @param searchAt When the next scheduled search runs, epoch seconds.
 * @returns The line.
 */
function badlyEnded(
  line: string,
  run: (Parameters<typeof runErrorInWords>[0] & { steps?: DetectionStep[] | null }) | undefined,
  t: TFunction,
  searchAt: number | null | undefined,
): string {
  if (run === undefined) return line;
  const why = runErrorInWords(run);
  const step = run.steps?.[0];
  const counts = (step?.counts ?? {}) as DetectionCounts;
  const done = counts.available === undefined ? [] : [figuresOf(counts, t, searchAt), ...notTakenWords(step, t, run.errorCode)];
  return [line, ...(why === null ? [] : [why]), ...done].join(" ");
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
  run: Parameters<typeof momentItRan>[0] & { steps?: DetectionStep[] | null },
  t: TFunction,
  searchAt: number | null | undefined,
): string {
  const counts = (run.steps?.[0]?.counts ?? {}) as DetectionCounts;
  // THE MOMENT ALONE: « Dernière vérification : début 26/12 03 h 30 — … » carried the history's « début » into a
  // sentence that already says what the moment is.
  return [
    t("screens.system.watchLast", { when: momentItRan(run) }),
    figuresOf(counts, t, searchAt),
    ...notTakenWords(run.steps?.[0], t),
  ].join(" ");
}

/**
 * A running check's line: that it runs, and its figures as soon as it has detected something.
 *
 * NO « PROCHAINE RECHERCHE » while it goes: its own search is the next one.
 *
 * @param run The run.
 * @param t The translator.
 * @returns The line.
 */
function goingCheck(run: { steps?: DetectionStep[] | null } | undefined, t: TFunction): string {
  const counts = (run?.steps?.[0]?.counts ?? {}) as DetectionCounts;
  const going = t("screens.system.watchRunning");
  return counts.available === undefined ? going : `${going} ${figuresOf(counts, t)}`;
}

/**
 * Whether a run got as far as detecting something.
 *
 * @param run The run.
 * @returns True when its detection's step carries figures.
 */
function hasDetected(run: { steps?: DetectionStep[] | null }): boolean {
  return ((run.steps?.[0]?.counts ?? {}) as DetectionCounts).available !== undefined;
}

/**
 * Where the check stands: asked, running with its figures, ended with what became of what it found, or failed.
 *
 * ONE LINE FOR THE TWO SURFACES THAT OFFER THE CHECK, Système's block and the « ⋮ » sheet of Acquisitions
 * (`detection-block.tsx`): the sheet drew a time read when it opened and nothing of the run its own button had
 * started, so the two screens told two stories of one check.
 *
 * @param props.leadsToRun Whether a failed check leads to its passage.
 * @returns The line, in whichever of DOIT-6's states the run is in.
 */
export function CheckLine({ leadsToRun = false }: { leadsToRun?: boolean }): ReactElement | null {
  const { t } = useTranslation();
  const launched = useLaunchedWatch();
  const { data: run, isError: runUnread } = useWatchRun(launched?.runUid);
  // AT REST, THE LAST VEILLE THE SERVER NAMES — the job's last pass, a fact it serves whatever the history's
  // first page holds: read from that page, a check older than fifty runs read « jamais lancée ».
  const rights = useRights();
  const sees = !rights.known || rights.holds("system.view");
  const { data: schedulers, isError: unread } = useSchedulers(sees);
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
  // ACCEPTED, AND ITS RUN NOT READ YET: on a slow network the previous check's line stood there with the button
  // given back, as if the tap had done nothing.
  const awaited = launched?.runUid !== undefined && run === undefined && !runUnread;
  const live = !awaited && !launched?.failed && (run?.outcome ?? standing) === "running";

  // THE SCHEDULE IS SYSTÈME'S: who may only press the button reads of its own check, and nothing before it.
  if (!sees && launched === undefined) return null;

  // A FAILED CHECK LEADS TO ITS PASSAGE, where its error is said in full: the sentence alone said that it failed.
  const failedRun = leadsToRun && launched === undefined && run === undefined && endedBadly !== undefined ? job?.lastRunUid : undefined;

  return (
    <>
      {/* WHILE A VEILLE RUNS, the line is the live strip Découvrir draws: its dot
          is seen, and it says the run is going now. */}
      <div className={live ? liveStrip() : guidance()} data-part="levers/figures">
        {launched?.failed ? (
          t("screens.system.watchFailed")
        ) : awaited ? (
          t("screens.system.watchAsked")
        ) : run === undefined ? (
          schedulers === undefined ? (unread ? t("screens.system.unavailable") : t("surfaces.reading")) : job === undefined || job.lastAt === null ? (
            t("screens.system.watchIdle")
          ) : endedBadly !== undefined ? (
            // A FAILED CHECK IS SAID FAILED, never worded as a check that found something.
            badlyEnded(t(endedBadly, { when: momentOf(job.lastAt) }), last, t, searchAt)
          ) : notEnded !== undefined ? (
            // A CHECK THAT HAS NOT ENDED IS NO « LAST » CHECK: no date, and only the figures its run already counts.
            <>
              {live ? <span className={liveDot()} data-part="levers/live-dot" /> : null}
              {live ? goingCheck(last, t) : t(notEnded)}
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
            {goingCheck(run, t)}
          </>
        ) : run.outcome === "error" ? (
          // WHAT IT DETECTED BEFORE IT FAILED is said with it: « n'a pas pu s'exécuter » is a check that detected nothing.
          badlyEnded(t(hasDetected(run) ? "screens.system.watchLastFailed" : "screens.system.watchFailed", { when: momentItRan(run) }), run, t, searchAt)
        ) : run.outcome === "killed" ? (
          badlyEnded(t("screens.system.watchLastKilled", { when: momentItRan(run) }), run, t, searchAt)
        ) : (
          lastCheck(run, t, searchAt)
        )}
      </div>
      {failedRun ? (
        <button className={crossReference()} data-part="levers/watch-run" data-run={failedRun}>
          <span className={crossReferenceLink()}>{t("screens.system.watchSeeRun")}</span>
        </button>
      ) : null}
    </>
  );
}

/**
 * The veille's block: its last run, its figures, and its button.
 *
 * @returns The block.
 */
export function WatchBlock(): ReactElement {
  const { t } = useTranslation();
  // THE ASK IS OUT, OR ITS CHECK GOES: the button says so and takes no second press.
  const busy = useCheckBusy();
  const scope = checkScope(useRights());
  return (
    <div data-part="levers/watch">
      {/* THE BLOCK NAMES WHAT IT CHECKS: under the automatic-processing switch, « Dernière vérification » and
          « Vérifier maintenant » read as that switch's. */}
      <h3 className={watchSubject()} data-part="levers/watch-subject">{t("panels.standby.title")}</h3>
      <CheckLine leadsToRun />
      {/* WHAT A TAP DOES, before the tap: it can download, and what it does depends on the account's rights. */}
      {scope === null || scope === "refused" ? null : (
        <p className={watchEffect()} data-part="levers/watch-effect">{t(`screens.system.watchEffect.${scope}`)}</p>
      )}
      {scope === "refused" ? null : (
        <button className={actionButton({ kind: "cardFoot" })} data-part="levers/watch-now" data-watch-now=""
          disabled={busy !== undefined} aria-busy={busy !== undefined || undefined}>
          {t(busy ?? "screens.system.watchNow")}
        </button>
      )}
    </div>
  );
}
