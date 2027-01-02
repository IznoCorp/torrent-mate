// « Les passages » — what the machine has done lately, one row per run.
//
// A ROW IS A PATH. Each run has its own address, and the row leads there: the
// list answers « what happened », the screen behind it answers « what happened
// in that one ». A list that shows a summary and nothing to open is a list the
// reader has to take on trust.
//
// THE LINE IS COMPOSED HERE, from the counts. A server sending « 1 rangé · 1
// bloqué » would be writing the interface's words for it, and the demand
// register asks for the figures instead. So this file builds the sentence, and
// the rule reads the figures against it.
//
// AND A SHORT LIST SAYS IT IS SHORT. `degraded` means the read failed and what
// is drawn may be missing rows: printing it as a complete list is the clause
// NE-DOIT-PAS-5 names, and the sentence sits ABOVE the rows it qualifies.
import i18next from "i18next";
import { useTranslation } from "react-i18next";
import { crossReference, crossReferenceLink, emptyNote, factList, sectionHeading } from "../../ui/variants";
import { FactRows } from "../../ui/fact-rows";
import { guidance } from "../../ui/variants/layout";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import { detectionWords, endedWords, type DetectionCounts } from "./detection-words";
import { blockedStep, endedAfterRun, itemsInError, lateFailure, passageOutcome } from "./outcome";
import { usePipelineHistory, usePipelineState } from "./queries";
import { commandName } from "../../lib/command-name";
import { momentOf } from "../../lib/clock";
import { filingLine } from "../../lib/filing-progress";
import { unbroken } from "../../lib/unbroken";
import "./run-verbs";
import type { ReactElement } from "react";
import { headedGroup } from "./variants";
import type { components } from "../../contract/types";

type RunSummary = components["schemas"]["RunSummary"];

/** Seconds in a minute, for the duration a row says. */
const MINUTE = 60;
/** Seconds in an hour: from there on, a duration is said in minutes alone. */
const HOUR = 60 * MINUTE;
const HOUR_MINUTES = HOUR / MINUTE;

/** The step whose success count is what a passage RANGED. */
const DISPATCH = "dispatch";
/** What a maintenance run is, as the contract's own token spells it. */
const MAINTENANCE = "maintenance";
/** The command a veille runs, as the history records it. */
const DETECTION_COMMAND = "follow-detect";

/**
 * When a passage ran, as the row says it.
 *
 * COMPOSED FROM THE INSTANT, never printed raw. An ISO timestamp is a machine's
 * way of writing a date, and this interface's reader is not a machine.
 *
 * ONE MEDIUM'S PASSAGE IS DATED BY ITS FILING (row 414 D22). Eight seasons of a
 * show opened in the same minute all read that minute; what tells them apart is
 * when each was filed, and the history lists them in that order.
 *
 * AN HOUR SAYS WHAT IT IS: « début » for the start, « fin » for the filing. One run read
 * « 02 h 17 » in the list and « 02 h 18 » in its header, two instants taken for one.
 *
 * @param run The run.
 * @returns The moment, in the page's one date style, led by its meaning.
 */
export function whenItRan(run: Pick<RunSummary, "startedAt"> & Partial<Pick<RunSummary, "endedAt" | "subject">>): string {
  const filed = Boolean(run.subject && run.endedAt);
  return i18next.t(filed ? "screens.system.runEnd" : "screens.system.runStart", { when: momentItRan(run) });
}

/**
 * The instant a passage is dated by, in the one date style of the page.
 *
 * ONE DATE STYLE ON SYSTÈME (preprod reading of 2026-12-26): the history read « 26/12 05 h 55 » beside the
 * services' « depuis le 23 décembre à 21 h 02 » and the schedulers' « le 25 décembre à 06 h 30 ». Every moment
 * of the page is said by the clock's one wording: the hour alone today, the day and the hour before.
 *
 * @param run The run.
 * @returns The moment, with no word of what it is.
 */
export function momentItRan(run: Pick<RunSummary, "startedAt"> & Partial<Pick<RunSummary, "endedAt" | "subject">>): string {
  const filed = Boolean(run.subject && run.endedAt);
  return momentOf(Date.parse(filed && run.endedAt ? run.endedAt : run.startedAt) / 1000);
}

/**
 * One duration, as the row says it.
 *
 * @param seconds How long it took, or null when the run has not ended.
 * @param say The translator.
 * @returns The duration in words, or an empty string.
 */
export function durationInWords(seconds: number | null | undefined,
                         say: (key: string, options?: { count?: number; hours?: number; minutes?: string; seconds?: string }) => string): string {
  if (seconds === null || seconds === undefined) return "";
  const total = Math.round(seconds);
  if (total < MINUTE) return say("screens.system.runSeconds", { count: total });
  if (total >= HOUR) return say("screens.system.runHoursMinutes", hoursAndMinutes(Math.round(seconds / MINUTE)));
  // UNDER AN HOUR THE SECONDS ARE SAID. Rounded to the minute, 104 s read
  // « 2 min » and 439 s « 7 min »: a passage's length is what the row reports,
  // and a figure a minute off is not that length.
  const minute = Math.floor(total / MINUTE);
  const rest = total % MINUTE;
  if (rest === 0) return say("screens.system.runMinutes", { count: minute });
  return say("screens.system.runMinutesSeconds", { count: minute, seconds: String(rest).padStart(2, "0") });
}

/**
 * A count of minutes past the hour, as its sentence takes it.
 *
 * @param count The minutes.
 * @returns Its hours, and the minutes left in two figures.
 */
function hoursAndMinutes(count: number): { hours: number; minutes: string } {
  return { hours: Math.floor(count / HOUR_MINUTES), minutes: String(count % HOUR_MINUTES).padStart(2, "0") };
}

/**
 * How long a passage still going has been going, as its row says it.
 *
 * THE RUNNING ROW HAD NOTHING ON ITS SECOND LINE (B-538): its duration is null
 * until it ends, so it read one text line shorter than the same row once ended.
 * It says the time elapsed instead, in the words the rungs use for a step under
 * way — « en cours » — counted in whole minutes, and in words under the first
 * one: « 0 min » would read as a passage that has not begun. Past the hour it is
 * said in hours and minutes: « 457 min » is a sum the reader was left to do.
 *
 * @param startedAt When the run started, as the history answers it.
 * @param say The translator.
 * @param now The instant it is read at, in milliseconds.
 * @returns The elapsed time in words, or an empty string when the start does not parse.
 */
function runningSince(startedAt: string, say: (key: string, options?: { count?: number; hours?: number; minutes?: string }) => string,
                      now: number): string {
  const started = Date.parse(startedAt);
  if (Number.isNaN(started)) return "";
  const count = Math.floor(Math.max(0, now - started) / 1000 / MINUTE);
  if (count === 0) return say("screens.system.runRunningJustNow");
  if (count < HOUR_MINUTES) return say("screens.system.runRunningSince", { count });
  return say("screens.system.runRunningSinceHours", hoursAndMinutes(count));
}

/**
 * What one passage DID, composed from the counts it recorded.
 *
 * @param run The run, as the history answers it.
 * @param say The translator.
 * @param now The instant a running passage's elapsed time is read at, in milliseconds.
 * @returns The composite line.
 */
export function whatItDid(run: RunSummary,
                   say: (key: string, options?: { count?: number; hours?: number; minutes?: string; step?: string; defaultValue?: string }) => string,
                   now: number = Date.now()): string {
  const steps = run.steps ?? [];
  const duration = run.outcome === "running"
    ? runningSince(run.startedAt, say, now)
    : durationInWords(run.durationS, say);
  // A FAILED RUN SAYS WHERE IT STOPPED, before anything it counted, and so does a
  // medium that stayed blocked.
  // A COMMAND'S STEP IS ITS OWN ARGUMENT LINE: with no word for it, no step is named.
  // NOT A STEP THAT ENDED AFTER THE PASSAGE (row 904): the passage did not stop there, its outcome says what came after.
  const late = new Set(steps.filter(endedAfterRun).map((one) => one.name));
  const halted = [run.failedStep, blockedStep(run)].find((name) => name && !late.has(name)) ?? null;
  const step = halted ? say(`screens.run.step.${halted}`, { defaultValue: "" }) : "";
  const stopped = step === "" ? null : say("screens.system.runStopped", { step });
  // A TUNNEL STILL CLIMBING SAYS THE RUNG IT IS ON (row 414 D22): « Mettre tout
  // en pause » over no line naming what runs is a pipeline busy with nothing.
  const rung = run.subject && run.outcome === "running" ? steps.at(-1)?.name : undefined;
  const climbing = rung ? say(`screens.run.step.${rung}`, { defaultValue: "" }) : "";
  // PER KIND. A detection counts what it detected, and « rien de nouveau »
  // over a count is the report contradicting itself; a run still going and a
  // command whose steps count nothing have nothing to report yet but their time.
  if (run.command === DETECTION_COMMAND || run.kind === MAINTENANCE || run.outcome === "running") {
    const parts: string[] = [];
    // A DETECTION THAT RECORDED NOTHING YET (still going, or waiting) says nothing of what it found.
    if (run.command === DETECTION_COMMAND && steps[0]?.counts) {
      parts.push(detectionWords(steps[0]?.counts as DetectionCounts | undefined, say as never, {
        found: "screens.system.detectedCount", owned: "screens.system.runNothingOwned", nothing: "screens.system.runNothing",
      }));
      const ended = endedWords(steps[0]?.counts as DetectionCounts | undefined, say as never, run.dryRun);
      if (ended !== null) parts.push(ended);
    }
    if (duration !== "") parts.push(duration);
    // WHAT IT COPIES NOW, and how far it is: a run that files for an hour is not one that hangs.
    if (run.filing) parts.push(...(run.subject ? [] : [run.filing.item]), filingLine(run.filing, now));
    return [stopped, climbing, ...parts].filter(Boolean).join(" · ");
  }
  const dispatched = steps.find((step) => step.name === DISPATCH)?.successCount ?? 0;
  const blocked = run.blockedCount ?? 0;
  const parts = [stopped];
  // NOTHING IS A SENTENCE OF ITS OWN. « 0 rangé » reads as a report that counted
  // something; « rien de nouveau » is what the run actually found — never said
  // of a run that stopped before filing anything, nor of one whose items were in error.
  // ONE MEDIUM'S PASSAGE COUNTS NO MEDIA: its row's word says it is blocked, and a
  // passage that filed nothing still processed the medium its row names.
  if (dispatched > 0) parts.push(say("screens.system.runSorted", { count: dispatched }));
  else if (stopped === null && !run.subject && itemsInError(run) === 0) parts.push(say("screens.system.runNothing", { count: 0 }));
  if (blocked > 0 && !run.subject) parts.push(say("screens.system.runBlocked", { count: blocked }));
  if (duration !== "") parts.push(duration);
  // ITS RELEASE, LAST: two passages of one show differ by it when nothing else does.
  if (run.subject && run.release) parts.push(run.release);
  return parts.filter(Boolean).join(" · ");
}

/**
 * What one passage was: a medium's title, a command and its medium, or what started it — and that it was dry, when it was.
 *
 * A DRY RUN SAYS SO WHEREVER A PASSAGE IS NAMED: its page alone did, and the history read as if it had acted.
 *
 * @param run The run.
 * @param say The translator.
 * @returns The phrase.
 */
export function whatRan(run: Pick<RunSummary, "subject" | "kind" | "command" | "trigger"> & Partial<Pick<RunSummary, "season" | "dryRun">>,
                        say: (key: string, options?: Record<string, string>) => string): string {
  return [whoRan(run, say), run.dryRun ? say("screens.run.dryRun") : null].filter(Boolean).join(" · ");
}

/**
 * A medium's title with its season, a command and its medium, or what started the passage.
 *
 * @param run The run.
 * @param say The translator.
 * @returns The phrase.
 */
function whoRan(run: Parameters<typeof whatRan>[0], say: Parameters<typeof whatRan>[1]): string {
  // A COMMAND ABOUT ONE MEDIUM says both: the title alone read as that medium's passage through the pipeline.
  if (run.subject && run.kind === MAINTENANCE && run.command) {
    return `${commandName(run.command)} · ${run.subject}`;
  }
  if (run.subject) {
    // THE SEASON BESIDE THE TITLE: each season of a show is its own tunnel, and its own line.
    const season = run.season === null || run.season === undefined
      ? null
      : say("screens.system.runSeason", { season: String(run.season) });
    return season === null ? run.subject : `${run.subject} · ${season}`;
  }
  if (run.kind === MAINTENANCE && run.command) {
    return say("screens.system.runCommand", { command: commandName(run.command) });
  }
  return say(`screens.system.trigger.${run.trigger}`, { defaultValue: run.trigger });
}

/**
 * A passage's row name: when it ran, and what it was.
 *
 * @param run The run.
 * @param say The translator.
 * @returns The name, its quotation marks bound to their words.
 */
export function runLabel(run: Pick<RunSummary, "startedAt" | "subject" | "kind" | "command" | "trigger">
                           & Partial<Pick<RunSummary, "endedAt" | "season" | "dryRun">>,
                         say: (key: string, options?: Record<string, string>) => string): string {
  return unbroken(`${whenItRan(run)} · ${whatRan(run, say)}`);
}

/**
 * The passages, newest first, each one a path to its own screen.
 *
 * @returns The section, in whichever of its states the read left it.
 */
export function RunList(): ReactElement {
  const { t } = useTranslation();
  const { data: history, isError, error, refetch } = usePipelineHistory();
  // A RUN UNDER WAY SAYS ITS TIME ANEW at each answer of the status, which its steps bring: the history
  // does not move until it ends, and the page does not draw for another's read. Read, so it is followed.
  void usePipelineState().dataUpdatedAt;
  const runs = history?.runs ?? [];

  return (
    <div className={headedGroup()} data-part="runs">
      <h2 className={sectionHeading()} data-part="heading">{t("screens.system.runs")}</h2>

      {/* WHAT THE LIST HOLDS, SAID ONCE (row 786 g, the auditor's addition): the server leaves some schedulers'
          passes out of it, so a scheduler whose last pass is not listed here read as a hole in the history. It
          names no job: no served fact says which passes are left out, only that each scheduler's last one is read
          from its own row. Row 810 drops this line if the list ever holds every pass.
      */}
      <div className={guidance()} data-part="runs/scope">
        {t("screens.system.runsScope", { section: t("screens.system.schedulers") })}
      </div>

      {history?.degraded ? (
        // ABOVE THE ROWS IT QUALIFIES, because a warning under a list is read
        // after the list has already been believed.
        <div className={guidance()} data-part="runs/degraded">
          {t("screens.system.runsDegraded")}
        </div>
      ) : null}

      {history !== undefined && runs.length === 0 ? (
        <div data-part="runs/empty">
          <p className={emptyNote()} data-part="empty-state">{t("screens.system.noRuns")}</p>
        </div>
      ) : null}

      {history === undefined ? (
        isError
          ? <SurfaceError subject={t("screens.system.runsSubject")} failure={error} onRetry={() => void refetch()} />
          : <Reading />
      ) : <ol className={factList()} data-part="flux">
        <FactRows
          rows={runs.map((run) => {
            const ended = passageOutcome(run);
            return {
              label: runLabel(run, t),
              value: ended ? t(ended.word, ended.params) : "",
              tone: ended?.tone,
              // The late words are a sentence with an hour (row 906): their chip wraps rather than being cut.
              valueWraps: run.outcome === "success" && lateFailure(run) !== null,
              secondaryLine: whatItDid(run, t),
              target: { run: run.runUid },
            };
          })}
        />
      </ol>}

      <button className={crossReference()} data-part="cross-reference" data-go="acq" data-dial="todo">
        {t("screens.system.toAcquisition")}
        <span className={crossReferenceLink()}>{t("screens.system.toAcquisitionLink")}</span>
      </button>
    </div>
  );
}
