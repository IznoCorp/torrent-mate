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
import { guidance, liveDot, liveStrip } from "../../ui/variants";
import { useLaunchedWatch, useWatchRun } from "./watch-run";
import { detectionFigures, detectionWords, type DetectionCounts } from "./detection-words";
import { usePipelineHistory } from "./queries";
import { whenItRan } from "./run-list";
import type { ReactElement } from "react";
import type { TFunction } from "i18next";

/** What a step of a run carries when it counted something. */
type Counts = DetectionCounts & { available?: number; grabbed?: number };

/** The command a veille runs, as the history records it. */
const DETECTION_COMMAND = "follow-detect";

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
  run: Parameters<typeof whenItRan>[0] & { steps?: { counts?: unknown }[] | null },
  t: TFunction,
): string {
  const counts = (run.steps?.[0]?.counts ?? {}) as Counts;
  return `${t("screens.system.watchLast", { when: whenItRan(run) })} ${figuresOf(counts, t)}`;
}

/**
 * The veille's block: its last run, its figures, and its button.
 *
 * @returns The block, in whichever of DOIT-6's states the run is in.
 */
export function WatchBlock(): ReactElement {
  const { t } = useTranslation();
  const launched = useLaunchedWatch();
  const { data: run } = useWatchRun(launched?.runUid);
  // AT REST, THE LAST VEILLE THE HISTORY HOLDS — not a key of this interface's
  // own, which knew only what was launched from this screen since it opened.
  const { data: history } = usePipelineHistory();
  const last = history?.runs.find(
    (one) => one.command === DETECTION_COMMAND && one.outcome !== "running",
  );

  return (
    <div data-part="levers/watch">
      {/* WHILE A VEILLE RUNS, the line is the live strip Découvrir draws: its dot
          is seen, and it says the run is going now. */}
      <div className={run?.outcome === "running" ? liveStrip() : guidance()} data-part="levers/figures">
        {launched?.failed ? (
          t("screens.system.watchFailed")
        ) : run === undefined ? (
          history === undefined ? null : last === undefined ? (
            t("screens.system.watchIdle")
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
      <button className={actionButton({ kind: "cardFoot" })} data-part="levers/watch-now" data-watch-now="">
        {t("panels.standby.runNow")}
      </button>
    </div>
  );
}
