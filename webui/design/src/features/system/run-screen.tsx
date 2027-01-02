// One passage, at its own address: what triggered it, how it ended, each step
// with its counts and its reasons, and its raw output folded away.
//
// THE NARRATIVE IS THE STEPS. A run's raw output is diagnosis material, and
// DOIT-1 asks this interface to speak clear French; so what a reader meets is
// the steps, composed in words from their counts, and the raw lines are a
// disclosure closed until someone asks for them.
//
// WHAT IS NOT KNOWN IS NOT PRINTED AS AN ANSWER (§13). A run still going has
// got to some steps and not others: the ones it has not got to are drawn as
// « — », never as « pas faite », and carry no count. A run nobody holds is
// said, with a way back, never drawn as an empty passage.
import { Chip } from "../../ui/chip";
import { chipTone } from "../../ui/fact-rows";
import { OUTCOME_TONE, endedAfterRun, lateMoment, outcomeWord, passageOutcome, stepOutcome } from "./outcome";
import { useParams } from "@tanstack/react-router";
import { useTranslation } from "react-i18next";
import { Fragment, type ReactElement } from "react";
import { useRun } from "./queries";
import { leftBehindPointer } from "./run-left-behind";
import { type AcquisitionQueue, useAcquisitionQueue } from "../../lib/queue";
import { useUiState } from "../../lib/store-access";
import { coherenceReport, reasonInWords, runErrorDetail, runErrorInWords } from "../../lib/reasons";
import { commandName } from "../../lib/command-name";
import { splitOutput } from "../../lib/command-log";
import { ResultView } from "../../ui/result-view";
import { durationInWords, whenItRan } from "./run-list";
import { filingDetails, filingLine, filingShare } from "../../lib/filing-progress";
import { useEngineDrawing } from "../../lib/engine-drawing";
import {
  headedGroup,
  runError,
  runFact,
  runFacts,
  runFiling,
  runCopy,
  runReason,
  runStep,
  runStepCounts,
  runStepHead,
  runSubject,
  runSummary,
} from "./variants";
import {
  backAction,
  body,
  cardProgress,
  crossReference,
  crossReferenceLink,
  factList,
  screen,
  screenBar,
  scrollport,
  sectionHeading,
  runLog,
  type ChipTone,
} from "../../ui/variants";
import { guidance } from "../../ui/variants/layout";
import { Disclosure } from "../../ui/disclosure";
import { Icon } from "../../ui/icon";
import { SkeletonLine, SurfaceError } from "../../ui/state-surfaces";
import { bridge } from "../../lib/shell-doors";
import { isRequestFailure } from "../../lib/query-client";
import type { components } from "../../contract/types";

type RunDetail = components["schemas"]["RunDetail"];
type StepTiming = components["schemas"]["StepTiming"];
type Translate = (key: string, options?: Record<string, unknown>) => string;

/** The status the backend answers for a run nobody holds. */
const NOT_FOUND = 404;

/** What a run and a step still going are, as the contract's own token spells it. */
const RUNNING = "running";
/** What a step that failed is. */
const FAILED = "error";

/**
 * THE STEPS OF A PIPELINE PASSAGE, IN THE ORDER THEY RUN. The answer of a run
 * still going carries only the steps it has got to, so the ones ahead of it
 * are named from here — the interface's own knowledge of what a passage is,
 * used to say « not yet », never to say what they did.
 */
const PIPELINE_STEPS = [
  "ingest",
  "sort",
  "clean",
  "scrape",
  "cleanup",
  "enforce",
  "verify",
  "trailers",
  "dispatch",
];

/** Each count a step records, and the phrase it is said in. */
/** The counter a command's step records its exit code under. */
const EXIT_CODE = "rc";

const COUNT_KEYS = [
  ["successCount", "screens.run.succeeded"],
  ["skipCount", "screens.run.skipped"],
  ["errorCount", "screens.run.failed"],
  ["unmatchedCount", "screens.run.unmatched"],
] as const;

/** Between two facts of a passage's head, its dot kept at the end of the line it closes. */
const BETWEEN_FACTS = "\u00a0· ";

/** The figure a command counts its items in error under. */
const ERRORS = "errors";

/** The named count that is a count of media, said like the others. */
const BLOCKED = "blocked";

/**
 * What one step counted, in words.
 *
 * A ZERO IS NOT SAID. « 0 ignoré » reads as a report that found something to
 * count; a step that counted nothing says so once.
 *
 * A FAILED STEP IS NOT ALSO SAID BLOCKED: its chip says what became of it. With
 * nothing else counted it has no line, « aucun élément » denying the medium it
 * failed on.
 *
 * @param step The step, as the run recorded it.
 * @param say The translator.
 * @returns The composed line, empty when there is none to draw.
 */
function countsInWords(step: StepTiming, say: Translate): string {
  const parts = COUNT_KEYS.flatMap(([field, key]) => {
    const count = step[field] ?? 0;
    return count > 0 ? [say(key, { count })] : [];
  });
  const failedBlock = step.status === FAILED && (step.counts?.[BLOCKED] ?? 0) > 0;
  for (const [name, count] of Object.entries(step.counts ?? {})) {
    if (failedBlock && name === BLOCKED) continue;
    // SAID ONCE: a command's own count of its items in error is the one the server serves as the step's.
    if (name === ERRORS && (step.errorCount ?? 0) > 0) continue;
    if (count > 0 && name === BLOCKED) {
      // SAID AS THE COUNTS BESIDE IT, and as the run list says it: « 1 bloqué ».
      parts.push(say("screens.run.count.blocked", { count }));
    } else if (count > 0) {
      parts.push(
        say("screens.run.counted", {
          name: say(`screens.run.count.${name}`, { defaultValue: name }),
          count,
        }),
      );
    }
  }
  if (parts.length > 0) return parts.join(" · ");
  // A COMMAND'S EXIT CODE IS NOT A COUNT OF ITEMS: a maintenance step records `rc` alone, and « aucun élément »
  // under a pass that walked the whole library denied what it did. It has no line.
  const names = Object.keys(step.counts ?? {});
  if (names.length > 0 && names.every((name) => name === EXIT_CODE)) return "";
  return failedBlock ? "" : say("screens.run.nothingCounted");
}

/**
 * Whether a step counted items whose reasons were not kept.
 *
 * @param step The step as recorded.
 * @returns True when it counted something and holds no list of reasons.
 */
function reasonsLost(step: StepTiming): boolean {
  return step.reasons === null && COUNT_KEYS.some(([field]) => (step[field] ?? 0) > 0);
}

/** The statuses a step that ended after its passage is said in, each with its own sentence. */
const LATE_STATUSES = new Set(["success", FAILED, BLOCKED]);

/** The step that copies a medium onto its disk. */
const DISPATCH = "dispatch";

/** The kind of the only run that handles media: a pipeline passage. */
const PIPELINE = "pipeline";

/** The kind of a command run from « Maintenance ». */
const MAINTENANCE = "maintenance";

/**
 * Whether a passage left something « À traiter » holds: a step blocked or failed, or a medium counted blocked.
 *
 * DRAWN ON A SERVED FACT ONLY (row 882): « Ce que ce passage a laissé » over a passage that left nothing led to an
 * empty tab.
 *
 * ONLY A PIPELINE PASSAGE LEAVES SOMETHING. A job (the health check, the seed sweep) and a maintenance command
 * handle no medium: a failed one pointed at « À traiter » as if it had left a card there.
 *
 * @param run The run.
 * @returns True when it is a pipeline passage and one of its steps says so.
 */
export function leftSomething(run: Pick<RunDetail, "steps" | "kind">): boolean {
  if (run.kind !== PIPELINE) return false;
  return run.steps.some((step) => step.status === FAILED || step.status === BLOCKED || (step.counts?.[BLOCKED] ?? 0) > 0);
}

/** The tone each step status wears: a step that failed is loud, one running is news. */
const STEP_TONE: Record<string, ChipTone> = {
  success: "success",
  error: "danger",
  running: "info",
  skipped: "neutral",
  blocked: "warning",
  unfinished: "neutral",
  incomplete: "warning",
  warned: "warning",
};

/**
 * The copy a passage makes now, under its « rangement »: its bar, its figures, its turn and where it goes.
 *
 * @param props.filing The copy, as the server read it.
 * @returns The lines.
 */
export function FilingLines({ filing }: { filing: NonNullable<RunDetail["filing"]> }): ReactElement {
  const share = filingShare(filing);
  return (
    <span className={runCopy()} data-part="run/filing" data-state={filing.state}>
      <span className={runFiling()} data-part="run/filing-line">{filingLine(filing)}</span>
      {share === undefined ? null : (
        <progress className={cardProgress()} data-part="run/filing-progress" value={share.value} max={1}
                  aria-label={share.label} />
      )}
      {filingDetails(filing).map((line) => (
        <span className={runFiling()} data-part="run/filing-detail" key={line}>{line}</span>
      ))}
    </span>
  );
}

/**
 * One step, drawn: its name, its status, its counts, its reasons.
 *
 * @param props.step The step as recorded, or only its name when not yet got to.
 * @param props.run The passage's end, against which a step that ended after it says when, and the copy it makes.
 * @returns The row.
 */
export function StepRow({
  step,
  run,
}: {
  step: StepTiming | { name: string; status?: undefined };
  run?: Pick<RunDetail, "endedAt" | "filing">;
}): ReactElement {
  const { t } = useTranslation();
  const known = step.status !== undefined;
  const live = step.status === RUNNING;
  const ended = stepOutcome(step);
  const counted = known && !live ? countsInWords(step as StepTiming, t) : "";
  // A STEP THAT ENDED AFTER THE PASSAGE SAYS SO, WITH ITS HOUR (row 882): never « non terminée » for a Plex check
  // that settled once the passage had ended.
  const lateAt = known && run !== undefined && endedAfterRun(step) && LATE_STATUSES.has(step.status as string)
    ? lateMoment(step as StepTiming, run) : null;
  return (
    <li className={runStep()} data-part="run/step" data-step={step.name}>
      <span className={runStepHead()}>
        <span>
          {/* A COMMAND'S STEP CARRIES THE COMMAND'S ID: named as the command is, never by that id. */}
          {t(`screens.run.step.${step.name}`, { defaultValue: commandName(step.name) })}
        </span>
        <span data-part="run/step-status">
          {known ? (
            <Chip
              tone={STEP_TONE[step.status as string] ?? "neutral"}
              label={t(ended.word, { defaultValue: step.status, ...ended.params })}
            />
          ) : (
            t("screens.run.stepStatus.unknown")
          )}
        </span>
      </span>
      {lateAt !== null ? (
        <span className={runStepCounts()} data-part="run/step-late">
          {t(`screens.run.endedAfterRun.${step.status}`, { time: lateAt })}
        </span>
      ) : null}
      {live && step.name === DISPATCH && run?.filing ? <FilingLines filing={run.filing} /> : null}
      {counted ? (
        <span className={runStepCounts()} data-part="run/step-counts">
          {counted}
        </span>
      ) : null}
      {((step as StepTiming).reasons ?? []).map((reason, index) => (
        <span className={runReason()} data-part="run/reason" key={index}>
          {reasonInWords(reason)}
        </span>
      ))}
      {/* A RUN RECORDED BEFORE REASONS WERE CODES KEPT ITS COUNTS ONLY, and the
          row says so rather than showing items with no reason (§ 8). */}
      {known && !live && reasonsLost(step as StepTiming) ? (
        <span className={runReason()} data-part="run/reason-lost">
          {t("screens.run.reasonsLost")}
        </span>
      ) : null}
    </li>
  );
}

/**
 * What one passage says about itself, once its read has answered.
 *
 * @param props.run The run.
 * @param props.queue The queue « À traiter » draws, as it answered; undefined while it has not, or when refused.
 * @returns The passage's body.
 */
export function RunBody({ run, queue }: { run: RunDetail; queue?: AcquisitionQueue }): ReactElement {
  const { t } = useTranslation();
  // THE PASSAGE'S OWN CARD WHEN « À TRAITER » HOLDS IT (row 906), else the tab as a whole for a passage that left something.
  const pointer = leftBehindPointer(run.journeyId, leftSomething(run), queue);
  const going = run.outcome === RUNNING;
  const known = new Set(run.steps.map((step) => step.name));
  const ahead =
    going && run.kind === "pipeline"
      // A RUN RECORDS A STEP ONCE IT ENDED: a copy under way says its « rangement » is running before the run does.
      ? PIPELINE_STEPS.filter((name) => !known.has(name)).map((name) =>
          name === DISPATCH && run.filing ? { name, status: RUNNING } as StepTiming : { name })
      : [];
  const duration = durationInWords(run.durationS, t);
  const failure = runErrorInWords(run);
  const detail = runErrorDetail(run);
  const report = coherenceReport(run);
  const folded = detail !== null ? (
    <Disclosure summary={<span data-part="run/error-detail-toggle">{t("screens.run.errorDetail")}</span>}>
      <pre className={runLog()} data-part="run/error-detail" tabIndex={0}>{detail}</pre>
    </Disclosure>
  ) : null;
  // A COMMAND'S RESULT IS READ HERE IN WORDS TOO: its panel leads to this page, which only held the raw line.
  const result = run.kind === MAINTENANCE && !going ? splitOutput(run.outputTail ?? null).written : null;
  const ended = passageOutcome(run) ?? { word: outcomeWord(run.outcome), tone: OUTCOME_TONE[RUNNING] };
  return (
    <>
      {run.subject ? (
        <h2 className={runSubject()} data-part="run/subject">{run.subject}</h2>
      ) : null}
      <div className={runSummary()}>
        <span data-part="run/outcome">
          <Chip tone={chipTone(ended.tone)} label={t(ended.word, ended.params)} />
        </span>
        <span className={runFacts()}>
          {[
            <span data-part="run/trigger">
              {run.kind === MAINTENANCE && run.command
                ? commandName(run.command)
                : t("screens.run.triggeredBy", {
                    trigger: t(`screens.system.trigger.${run.trigger}`, {
                      defaultValue: run.trigger,
                    }),
                  })}
            </span>,
            <span className={runFact()}>{whenItRan(run)}</span>,
            duration !== "" ? <span className={runFact()} data-part="run/duration">{duration}</span> : null,
            run.dryRun ? <span className={runFact()} data-part="run/dry-run">{t("screens.run.dryRun")}</span> : null,
          ].filter((fact) => fact !== null).map((fact, index) => (
            <Fragment key={index}>
              {index > 0 ? BETWEEN_FACTS : null}
              {fact}
            </Fragment>
          ))}
        </span>
      </div>

      {failure ? (
        // THE FAILURE IS LOUD, and whole: the reason is data, and cutting it
        // short would be the interface deciding which part of it matters. It is worded from its
        // code; an exception's own text, in English, is the detail under it.
        <div role="alert">
          <h2 className={sectionHeading()} data-part="heading">
            {t("screens.run.error")}
          </h2>
          <p className={runError()} data-part="run/error">
            {failure}
          </p>
          {/* THE ENGINE'S OWN TEXT IS A DETAIL, folded under the words: it helps whoever repairs, and is no
              sentence to meet first. Drawn for the codes whose text says more than their words do. */}
          {folded}
        </div>
      ) : null}

      {report !== null ? (
        <div className={headedGroup()}>
          <h2 className={sectionHeading()} data-part="heading">
            {t("screens.run.coherence.heading")}
          </h2>
          <p className={runStepCounts()} data-part="run/coherence">
            {report.summary.join(" ")}
          </p>
          {report.found.length > 0 ? (
            <ul className={factList()} data-part="run/coherence-found">
              {report.found.map((line, index) => (
                <li className={runStep()} key={index}>{line}</li>
              ))}
            </ul>
          ) : null}
          {folded}
        </div>
      ) : null}

      {/* A RUN'S OPTIONS ARE NEVER PRINTED AS RECORDED: raw JSON with the engine's own keys is no sentence
          (row 845). A passage's medium is said above, from `subject`; what else they hold the server does not
          word yet, so the line is absent. */}

      {result !== null ? (
        <div className={headedGroup()}>
          <h2 className={sectionHeading()} data-part="heading">
            {t("screens.run.result")}
          </h2>
          <ResultView output={result} onPage data-part="run/result" />
        </div>
      ) : null}

      {run.steps.length + ahead.length > 0 ? (
        <div className={headedGroup()}>
          <h2 className={sectionHeading()} data-part="heading">
            {t("screens.run.steps")}
          </h2>
          <ol className={factList()} data-part="run/steps">
            {[...run.steps, ...ahead].map((step) => (
              <StepRow key={step.name} step={step} run={run} />
            ))}
          </ol>
        </div>
      ) : null}

      {/* NOTHING IS OWED YET by a passage that waits or goes: « not kept » is said of one that ended, with nothing else to tell it. */}
      {going || run.outcome === "queued" ? null : run.outputTail ? (
        <Disclosure
          summary={
            <span data-part="run/log-toggle">{t("screens.run.rawLog")}</span>
          }
        >
          {/* FOCUSABLE, because it scrolls: a keyboard reaches the lines below
              its height only through a region it can focus. */}
          <pre className={runLog()} data-part="run/log" tabIndex={0}>
            {run.outputTail}
          </pre>
        </Disclosure>
      ) : run.outputRemoved ? (
        <p className={guidance()} data-part="run/log">
          {t("screens.run.logRemoved")}
        </p>
      ) : run.steps.length > 0 ? null : (
        // NEVER AN EMPTY BOX. A run recorded before output capture existed has
        // no log, and an empty frame reads as « nothing happened ». A RUN WHOSE STEPS
        // ARE DRAWN is told by them: « not kept » under them read as something lost.
        <p className={guidance()} data-part="run/log">
          {t("screens.run.noLog")}
        </p>
      )}

      {pointer !== null ? (
        <button
          className={crossReference()}
          data-part="cross-reference"
          data-go="acq"
          data-dial={pointer.dial}
        >
          {t("screens.run.leftBehind")}
          <span className={crossReferenceLink()}>
            {t(pointer.card ? "screens.run.leftBehindCardLink" : "screens.run.leftBehindLink")}
          </span>
        </button>
      ) : null}
    </>
  );
}

/**
 * The run screen.
 *
 * @returns The passage's own surface, in whichever state its read left it.
 */
export function RunScreen(): ReactElement {
  const { runUid } = useParams({ from: "/run/$runUid" });
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  const read = useRun(runUid);
  // THE QUEUE « À TRAITER » DRAWS, read only to find the passage's card in it (row 906); unanswered or refused, no card.
  const state = useUiState();
  const queue = useAcquisitionQueue(state.scen === "loaded" ? "loaded" : "");
  const missing =
    read.isError &&
    isRequestFailure(read.error) &&
    read.error.status === NOT_FOUND;

  return (
    <section
      className={screen({ open: true })}
      data-part="screen"
      data-open=""
      data-key={`run:${runUid}`}
      aria-label={t("screens.run.title")}
    >
      <div className={screenBar()} data-part="screen/bar">
        <button
          className={backAction({ floor: true })}
          data-part="screen/back"
          onClick={() => bridge.back()}
        >
          <Icon paths={icons.left} />
          {t("screens.run.back")}
        </button>
      </div>
      <div className={scrollport()} data-part="viewport">
        <div className={body()} data-part="run">
          {read.data !== undefined ? <RunBody run={read.data} queue={queue.isError ? undefined : queue.data} /> : null}
          {read.isPending ? <SkeletonLine width="wide" /> : null}
          {missing ? (
            // A DOOR OUT, never a dead end (DOIT-7): a stale link lands here,
            // and the passages it came from are one tap away. The door IS a
            // Retour — the screen's own — so the passages are given back once,
            // never stacked a second time over the screen (§ 16 rule 1).
            <div className={guidance()} data-part="run/not-found">
              {t("screens.run.notFound")}{" "}
              <button className={backAction({ floor: true })} onClick={() => bridge.back()}>
                {t("screens.run.notFoundBack")}
              </button>
            </div>
          ) : null}
          {read.isError && !missing ? (
            <SurfaceError
              subject={t("screens.run.errorSubject")}
              failure={read.error}
              onRetry={() => void read.refetch()}
            />
          ) : null}
        </div>
      </div>
    </section>
  );
}
