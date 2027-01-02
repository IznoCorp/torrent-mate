// The list's line of a passage that succeeded, then whose Plex check ended badly after it (row 904, the auditor's
// ruling): it says both, the step named, for a late failure and for a late block alike.
//
// WHAT MAKES THIS NON-VACUOUS. The list is rendered over a served history and the rows it hands its fact rows are
// read as drawn: the line's word is the outcome's sentence with its step filled in, never a key's raw « {{step}} »,
// and a late success leaves the passage its own word.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";

const shown = vi.hoisted(() => ({ history: undefined as unknown, rows: [] as { value: string }[] }));
vi.mock("./queries", () => ({
  usePipelineHistory: () => ({ data: shown.history }),
  usePipelineState: () => ({ dataUpdatedAt: 0 }),
}));
vi.mock("../../ui/fact-rows", () => ({
  FactRows: ({ rows }: { rows: { value: string }[] }) => {
    shown.rows = rows;
    return null;
  },
}));
vi.mock("./run-verbs", () => ({}));

/**
 * One medium's passage as the list answers it, its Plex check ended after it.
 *
 * @param status How the Plex check ended.
 * @returns The summary.
 */
function passage(status: string): Schemas["RunSummary"] {
  return {
    runUid: "a", trigger: "completion", dryRun: false, startedAt: "2026-08-14T05:08:22+00:00",
    endedAt: "2026-08-14T05:10:06+00:00", outcome: "success", durationS: 104, kind: "pipeline", command: null,
    error: null, subject: "Les Grues de Marbre", blockedCount: 0, failedStep: status === "error" ? "plex" : null,
    steps: [
      { name: "dispatch", status: "success", successCount: 1 },
      { name: "plex", status, successCount: status === "success" ? 1 : 0, endedAfterRun: true },
    ],
  } as Schemas["RunSummary"];
}

/** The word the list's one line says for a passage. */
async function lineOf(run: Schemas["RunSummary"]): Promise<string> {
  await i18next.changeLanguage("fr");
  shown.history = { runs: [run], degraded: false };
  const { RunList } = await import("./run-list");
  renderToStaticMarkup(createElement(RunList));
  return shown.rows[0]?.value ?? "";
}

const PLEX = () => i18next.t("screens.run.stepSubject.plex");

describe("the list's line of a passage whose Plex check ended after it", () => {
  it("says it succeeded, then the check failed", async () => {
    const line = await lineOf(passage("error"));
    expect(line).toBe(i18next.t("screens.run.outcome.lateFailure", { step: PLEX() }));
    expect(line).not.toContain("{{");
  });

  it("says it succeeded, then the check got blocked", async () => {
    const line = await lineOf(passage("blocked"));
    expect(line).toBe(i18next.t("screens.run.outcome.lateBlocked", { step: PLEX() }));
    expect(line).not.toContain("{{");
  });

  it("leaves a late success the passage's own word", async () => {
    expect(await lineOf(passage("success"))).toBe(i18next.t("screens.run.outcome.success"));
  });
});

describe("the way to « À traiter » under the list", () => {
  // DRAWN OVER A LIST ON ITS WAY, it stood where the thumb was and was pushed off the screen by the answer.
  it("is drawn with the list, and never before it", async () => {
    await i18next.changeLanguage("fr");
    const { RunList } = await import("./run-list");
    const drawn = (): string => renderToStaticMarkup(createElement(RunList));
    shown.history = undefined;
    expect(drawn()).not.toContain('data-dial="todo"');
    shown.history = { runs: [passage("success")], degraded: false };
    expect(drawn()).toContain('data-dial="todo"');
  });
});
