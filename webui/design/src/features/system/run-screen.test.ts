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

describe("a command's items in error", () => {
  it("are said once, whichever of its two counts holds them", () => {
    const row = drawn({ status: "incomplete", successCount: 0, errorCount: 1, counts: { fixed: 0, errors: 1 } });
    expect(row).not.toContain("erreurs"); // french-ok: the figure's own word
    expect(row).toContain("run/step-counts");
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
    expect(text).toMatch(/en ligne de commande · début le 14 juillet à .* · 1 s · essai sans modification/); // french-ok: the rendered line
  });
});

describe("a failed step", () => {
  it("is not said blocked too, nor to have counted nothing", () => {
    const row = drawn({ status: "error", successCount: 0, counts: { blocked: 1 } });
    expect(row).toContain("en échec"); // french-ok: the rendered word
    expect(row).not.toContain("bloqué"); // french-ok: the rendered word
    expect(row).not.toContain("run/step-counts");
  });

  it("still says what else it counted", () => {
    expect(drawn({ status: "error", counts: { blocked: 1 } })).toContain(">1 réussi<"); // french-ok: the rendered line
  });
});

describe("one medium's passage", () => {
  const passage: Schemas["RunDetail"] = {
    runUid: "a", trigger: "completion", dryRun: false, startedAt: "2026-08-14T05:08:22+00:00",
    endedAt: "2026-08-14T05:09:00+00:00", outcome: "success", durationS: 38, kind: "pipeline", command: null,
    subject: "Silo", optionsJson: '{"subject": "Silo"}', outputTail: null, error: null,
    steps: [{ name: "plex", status: "blocked", counts: { blocked: 1 }, reasons: [] }],
  };

  it("is titled by its medium, says it is blocked, and shows no raw options", () => {
    const markup = renderToStaticMarkup(createElement(RunBody, { run: passage }));
    expect(markup).toContain('data-part="run/subject">Silo<');
    expect(markup).toContain("bloqué<"); // french-ok: the rendered word
    expect(markup).not.toContain("run/options");
  });

  it("says nothing of an output « not kept » while it waits, nor under steps that tell it", () => {
    const drawn = (outcome: string) =>
      renderToStaticMarkup(createElement(RunBody, { run: { ...passage, outcome, outputTail: null } as typeof passage }));
    expect(drawn("queued")).not.toContain('data-part="run/log"');
    // ITS STEPS TELL IT: « not kept » under them read as something lost.
    expect(drawn("error")).not.toContain('data-part="run/log"');
    expect(renderToStaticMarkup(createElement(RunBody, { run: { ...passage, steps: [] } }))).toContain('data-part="run/log"');
  });

  it("says that its text left with age, its steps drawn or not", () => {
    for (const steps of [passage.steps, []]) {
      const markup = renderToStaticMarkup(createElement(RunBody, { run: { ...passage, steps, outputRemoved: true } }));
      expect(markup.replaceAll("&#x27;", "'")).toContain(i18next.t("screens.run.logRemoved"));
      expect(markup).not.toContain(i18next.t("screens.run.noLog"));
    }
  });

  it("words the Plex check and a step left unfinished", () => {
    const row = drawn({ name: "plex", status: "unfinished", successCount: 0 });
    expect(row).toContain("Vérification dans Plex"); // french-ok: the rendered words
    expect(row).toContain("non terminée"); // french-ok: the rendered words
  });
});

describe("a maintenance command's page", () => {
  const run: Schemas["RunDetail"] = {
    runUid: "c", trigger: "web", dryRun: true, startedAt: "2026-08-14T05:08:22+00:00",
    endedAt: "2026-08-14T05:09:00+00:00", outcome: "success", durationS: 3, kind: "maintenance",
    command: "library-gc", steps: [], error: null, subject: null, optionsJson: null,
    outputTail: '{"dry_run": true, "rows_to_delete": 4, "flux_capacitor": 3}',
  };
  const page = (extra: object = {}) => renderToStaticMarkup(createElement(RunBody, { run: { ...run, ...extra } as typeof run }));
  const result = (markup: string) => markup.split('data-part="run/log-toggle"')[0];

  it("says the result in words above the raw log, which stays whole", () => {
    const markup = page();
    expect(result(markup)).toContain(i18next.t("panels.maintenance.result.fact", { label: i18next.t("panels.maintenance.result.fields.rows_to_delete"), value: 4 }));
    expect(result(markup)).not.toContain("rows_to_delete");
    expect(markup.split('data-part="run/log"')[1]).toContain("rows_to_delete");
  });

  it("sends what has no words to the log below, never to the page the reader is on", () => {
    expect(result(page())).toContain(i18next.t("panels.maintenance.result.moreHere"));
    expect(page()).not.toContain(i18next.t("panels.maintenance.result.more"));
    expect(page({ outputTail: '{"flux_capacitor": 3}' })).toContain(i18next.t("panels.maintenance.result.untoldHere"));
  });

  it("draws no result for a pipeline passage, a run still going or one that wrote nothing", () => {
    for (const extra of [{ kind: "pipeline" }, { outcome: "running" }, { outputTail: null }, { outputTail: "[info     ] quiet" }]) {
      expect(page(extra)).not.toContain('data-part="run/result"');
    }
  });
});

describe("a run whose options name no medium", () => {
  it("prints no raw options: no JSON, no engine key (row 845)", () => {
    const run: Schemas["RunDetail"] = {
      runUid: "b", trigger: "manual", dryRun: false, startedAt: "2026-08-14T05:08:22+00:00", endedAt: null,
      outcome: "success", durationS: 3, kind: "pipeline", command: null, steps: [], error: null,
      subject: null, optionsJson: '{"followed_id": 44}', outputTail: null,
    };
    const markup = renderToStaticMarkup(createElement(RunBody, { run }));
    expect(markup).not.toContain("run/options");
    expect(markup).not.toContain("followed_id");
  });
});
