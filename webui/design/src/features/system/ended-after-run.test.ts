// A step that ended after its passage (rows 882, 904): one medium's Plex check that settled from its tunnel stay
// once the passage had ended, served with its real end and the contract's `endedAfterRun`.
//
// WHAT MAKES THIS NON-VACUOUS. Each sentence is read off what the list and the page draw from one served passage,
// and set beside the same passage with the step ended inside it: the late words appear only for the late step, the
// outcome keeps « réussi » unless that late step failed, and « Ce que ce passage a laissé » follows a served fact.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";
import { timeOfDay } from "../../lib/clock";
import { passageOutcome } from "./outcome";
import { whatItDid } from "./run-list";
import { RunBody, leftSomething } from "./run-screen";

await i18next.changeLanguage("fr");

const say = i18next.t.bind(i18next) as unknown as (key: string, options?: Record<string, unknown>) => string;

/** The passage's end, and its Plex check's, 25 minutes later the same day. */
const RUN_END = "2026-08-14T05:10:06+00:00";
const PLEX_END = "2026-08-14T05:35:06+00:00";

type Step = Schemas["StepTiming"];

/**
 * One medium's passage, its last step the Plex check.
 *
 * @param plex The Plex step's own facts.
 * @returns The passage, as the run's page reads it.
 */
function passage(plex: Partial<Step>): Schemas["RunDetail"] {
  const steps: Step[] = [
    { name: "dispatch", status: "success", startedAt: null, endedAt: RUN_END, successCount: 1, reasons: [] },
    { name: "plex", status: "success", startedAt: null, endedAt: PLEX_END, successCount: 1, reasons: [], ...plex },
  ];
  return {
    runUid: "a", trigger: "completion", dryRun: false, startedAt: "2026-08-14T05:08:22+00:00", endedAt: RUN_END,
    outcome: "success", durationS: 104, kind: "pipeline", command: null, steps, error: null, optionsJson: null,
    outputTail: null, subject: "Les Grues de Marbre",
  };
}

/**
 * The same passage as the list answers it: counts only, the failed step named.
 *
 * @param run The passage.
 * @returns Its summary.
 */
function summary(run: Schemas["RunDetail"]): Schemas["RunSummary"] {
  return {
    ...run, blockedCount: 0, failedStep: run.steps.find((step) => step.status === "error")?.name ?? null,
    steps: run.steps.map(({ startedAt: _s, endedAt: _e, elapsedS: _l, reasons: _r, ...counts }) => counts),
  } as Schemas["RunSummary"];
}

/** The visible text of the run's page. */
function page(run: Schemas["RunDetail"]): string {
  return renderToStaticMarkup(createElement(RunBody, { run })).replace(/<[^>]*>/g, "").replace(/&#x27;/g, "'").replace(/\s+/g, " ");
}

const LATE_TIME_SERVED = timeOfDay(Date.parse(PLEX_END) / 1000);
// `page` reads every space as an ordinary one.
const LATE_TIME = LATE_TIME_SERVED.replace(/\s+/g, " ");
const PLEX = say("screens.run.stepSubject.plex");

describe("a Plex check that settled after its passage", () => {
  it("says on its step that it ended after the passage, with its hour", () => {
    expect(page(passage({ endedAfterRun: true }))).toContain(say("screens.run.endedAfterRun.success", { time: LATE_TIME }));
    expect(page(passage({ endedAfterRun: true, status: "error", counts: { blocked: 1 } })))
      .toContain(say("screens.run.endedAfterRun.error", { time: LATE_TIME }));
  });

  it("says nothing of the kind for a step that ended inside the passage", () => {
    expect(renderToStaticMarkup(createElement(RunBody, { run: passage({}) }))).not.toContain("run/step-late");
  });

  it("leaves a passage that succeeded and whose check succeeded « réussi »", () => {
    expect(passageOutcome(passage({ endedAfterRun: true }))?.word).toBe("screens.run.outcome.success");
  });
});

describe("a passage that succeeded, then whose Plex check failed (row 904)", () => {
  const late = passage({ endedAfterRun: true, status: "error", counts: { blocked: 1 } });

  it("says both on its page's head, with the hour of that end", () => {
    const words = say("screens.run.outcome.lateFailureAt", { step: PLEX, time: LATE_TIME });
    expect(passageOutcome(late)).toEqual({ word: "screens.run.outcome.lateFailureAt", tone: "warning", params: { step: PLEX, time: LATE_TIME_SERVED } });
    expect(page(late)).toContain(words);
  });

  it("says both on the list's line, which serves no hour for a step", () => {
    const ended = passageOutcome(summary(late));
    expect(ended).toEqual({ word: "screens.run.outcome.lateFailure", tone: "warning", params: { step: PLEX } });
  });

  it("is not said to have stopped at the step that failed after it", () => {
    expect(whatItDid(summary(late), say)).not.toContain(say("screens.system.runStopped", { step: say("screens.run.step.plex") }));
    // The same step failed INSIDE the passage is where it stopped, and the line says so.
    const inside = { ...late, outcome: "error" as const, steps: late.steps.map((step) => ({ ...step, endedAfterRun: false })) };
    expect(whatItDid(summary(inside), say)).toContain(say("screens.system.runStopped", { step: say("screens.run.step.plex") }));
  });

  it("keeps the passage's own word for a failure inside it", () => {
    expect(passageOutcome({ ...late, outcome: "error" })?.word).toBe("screens.run.outcome.error");
  });
});

describe("a passage that succeeded, then whose Plex check got blocked (row 904, the auditor's ruling)", () => {
  const late = passage({ endedAfterRun: true, status: "blocked", counts: { blocked: 1 } });

  it("says both on its page's head, with the hour of that end, never « bloqué » alone", () => {
    expect(passageOutcome(late)).toEqual({ word: "screens.run.outcome.lateBlockedAt", tone: "warning", params: { step: PLEX, time: LATE_TIME_SERVED } });
    expect(page(late)).toContain(say("screens.run.outcome.lateBlockedAt", { step: PLEX, time: LATE_TIME }));
  });

  it("says on its step that it got blocked after the passage, with its hour", () => {
    expect(page(late)).toContain(say("screens.run.endedAfterRun.blocked", { time: LATE_TIME }));
  });

  it("keeps « bloqué » for a passage whose own step stayed blocked", () => {
    expect(passageOutcome(passage({ status: "blocked" }))?.word).toBe("screens.run.outcome.blocked");
  });
});

describe("a step served late in a status the run's page has no late words for", () => {
  it("draws no late line, rather than a missing key", () => {
    const html = renderToStaticMarkup(createElement(RunBody, { run: passage({ endedAfterRun: true, status: "running" }) }));
    expect(html).not.toContain("run/step-late");
    expect(html).not.toContain("screens.run.endedAfterRun");
  });
});

describe("« Ce que ce passage a laissé »", () => {
  it("is drawn only when a step says something was left", () => {
    expect(leftSomething(passage({ endedAfterRun: true }))).toBe(false);
    expect(page(passage({ endedAfterRun: true }))).not.toContain(say("screens.run.leftBehind"));
    expect(leftSomething(passage({ endedAfterRun: true, status: "error" }))).toBe(true);
    expect(leftSomething(passage({ status: "blocked" }))).toBe(true);
    expect(leftSomething(passage({ counts: { blocked: 1 } }))).toBe(true);
    expect(page(passage({ status: "blocked" }))).toContain(say("screens.run.leftBehind"));
  });

  it("is never drawn for a failed job or command: only a pipeline passage handles a medium", () => {
    const job: Schemas["RunDetail"] = {
      ...passage({}), kind: "maintenance", command: "health-check", outcome: "error", subject: null,
      steps: [{ name: "health-check", status: "error", startedAt: null, endedAt: RUN_END, counts: { anomalies: 2 }, reasons: [] }],
    };
    expect(leftSomething(job)).toBe(false);
    expect(page(job)).not.toContain(say("screens.run.leftBehind"));
    // The same steps on a pipeline passage do leave something: the kind is what decides.
    expect(leftSomething({ ...job, kind: "pipeline" })).toBe(true);
  });
});
