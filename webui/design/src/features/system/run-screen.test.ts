// One step of a passage: what it counted, and that the detail was not kept when it was not (DESIGN § 2.8).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";
import { RunBody, StepRow } from "./run-screen";

await i18next.changeLanguage("fr");

type Step = Schemas["StepTiming"];

/** The markup of one step's row. */
function drawn(extra: Partial<Step>): string {
  const step: Step = {
    name: "verify", status: "success", startedAt: null, endedAt: null, elapsedS: 1,
    successCount: 1, skipCount: 0, errorCount: 0, unmatchedCount: 0, reasons: [], ...extra,
  };
  return renderToStaticMarkup(createElement("ol", null, createElement(StepRow, { step })));
}

describe("a step recorded before its reasons were codes", () => {
  it("says the detail was not kept", () => {
    expect(drawn({ reasons: null })).toContain('data-part="run/reason-lost"');
  });

  it("says nothing of it for a step that kept an empty list, or counted nothing", () => {
    expect(drawn({ reasons: [] })).not.toContain("run/reason-lost");
    expect(drawn({ reasons: null, successCount: 0 })).not.toContain("run/reason-lost");
  });
});

describe("a step's blocked media", () => {
  it("are counted in the form of the counts beside them", () => {
    expect(drawn({ counts: { blocked: 1 } })).toContain("1 réussi · 1 bloqué<"); // french-ok: the rendered line
    expect(drawn({ counts: { blocked: 2 } })).toContain("1 réussi · 2 bloqués<"); // french-ok: the rendered line
  });
});

describe("a passage's facts", () => {
  it("are separated as the journal's rows are", () => {
    const run: Schemas["RunDetail"] = {
      runUid: "a", trigger: "cli", dryRun: true, startedAt: "2026-07-14T10:01:00+00:00", endedAt: null,
      outcome: "error", durationS: 1, kind: "pipeline", command: null, steps: [], error: null,
      optionsJson: null, outputTail: null,
    };
    const text = renderToStaticMarkup(createElement(RunBody, { run })).replace(/<[^>]*>/g, "").replace(/\s+/g, " ");
    expect(text).toMatch(/en ligne de commande · 14\/07 .* · 1 s · à blanc/); // french-ok: the rendered line
  });
});
