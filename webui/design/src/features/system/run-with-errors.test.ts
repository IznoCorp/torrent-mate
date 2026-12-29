// A batch passage whose step counted items in error: the step and the passage say it, never « faite » nor « réussi »
// over « 1 en erreur ». The server serves both `incomplete`.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";
import { passageOutcome } from "./outcome";
import { whatItDid } from "./run-list";
import { RunBody } from "./run-screen";

await i18next.changeLanguage("fr");

type Step = Schemas["StepTiming"];

const say = i18next.t.bind(i18next) as unknown as (key: string, options?: Record<string, unknown>) => string;

/**
 * A batch passage.
 *
 * @param outcome How it ended.
 * @param scrape The identification step's own facts.
 * @returns The passage, as its page reads it.
 */
function passage(outcome: Schemas["RunOutcome"], scrape: Partial<Step>): Schemas["RunDetail"] {
  return {
    runUid: "a", trigger: "web", dryRun: false, startedAt: "2026-08-14T05:08:22+00:00", endedAt: "2026-08-14T05:10:06+00:00",
    outcome, durationS: 104, kind: "pipeline", command: null, error: null, optionsJson: null, outputTail: null,
    steps: [
      { name: "sort", status: "success", startedAt: null, endedAt: null, successCount: 2, reasons: [] },
      { name: "scrape", status: "success", startedAt: null, endedAt: null, successCount: 1, reasons: [], ...scrape },
    ],
  };
}

const PARTLY = passage("incomplete", { status: "incomplete", errorCount: 1 });

describe("a batch passage that ended with items in error", () => {
  it("says so on its chip, with how many", () => {
    const ended = passageOutcome(PARTLY)!;
    expect(say(ended.word, ended.params)).toBe("terminé, 1 en erreur"); // french-ok: the rendered words are asserted
    expect(ended.tone).toBe("warning");
  });

  it("says so on its page, for the passage and for the step", () => {
    const page = renderToStaticMarkup(createElement(RunBody, { run: PARTLY })).replace(/<[^>]*>/g, "|");
    expect(page).toContain("|terminé, 1 en erreur|"); // french-ok: the rendered words are asserted
    expect(page).toContain("|terminée, 1 en erreur|"); // french-ok: the rendered words are asserted
    expect(page).not.toContain(`|${say("screens.run.outcome.success")}|`);
  });

  it("is not said to have found nothing new in the history", () => {
    const nothing = say("screens.system.runNothing", { count: 0 });
    const summary = { ...PARTLY, blockedCount: 0, failedStep: null } as unknown as Schemas["RunSummary"];
    expect(whatItDid(summary, say as never)).not.toContain(nothing);
    const well = { ...passage("success", {}), blockedCount: 0, failedStep: null } as unknown as Schemas["RunSummary"];
    expect(whatItDid(well, say as never)).toContain(nothing);
  });

  it("keeps its word when nothing was in error, or when it deferred without an error", () => {
    expect(passageOutcome(passage("success", {}))?.word).toBe("screens.run.outcome.success");
    expect(passageOutcome(passage("incomplete", { status: "incomplete" }))?.word).toBe("screens.run.outcome.incomplete");
  });
});
