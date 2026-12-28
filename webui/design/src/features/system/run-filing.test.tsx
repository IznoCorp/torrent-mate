// A pipeline run that is copying a medium says so on its line and on its page: « Le pipeline en cours ne finit
// jamais. » was a run that copied for an hour and named nothing.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { filingLine } from "../../lib/filing-progress";
import type { Schemas } from "../../lib/contract-schemas";
import { whatItDid } from "./run-list";

vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
}));

const { RunBody } = await import("./run-screen");

const NOW = Date.parse("2026-12-27T10:14:00Z");
const FILING: Schemas["FilingProgress"] = {
  item: "An Invented Title (2024)", disk: "Disk1", folder: "movies/An Invented Title (2024)", state: "copying",
  since: NOW / 1000 - 60, bytesDone: 5, bytesTotal: 10, etaSeconds: null, position: 3, queueLength: 12,
};
const RUN = {
  runUid: "a", trigger: "web", dryRun: false, startedAt: "2026-12-27T10:00:00Z", endedAt: null, outcome: "running" as const,
  durationS: null, kind: "pipeline" as const, command: null, subject: null, failedStep: null, blockedCount: 0,
  steps: [{ name: "verify", status: "success" }],
};

/** The run's page, as markup. */
const page = (run: object): string => renderToStaticMarkup(createElement(RunBody, { run: run as never }));

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("the line of a run that copies", () => {
  it("names the medium and says its copy, after how long the run has been going", () => {
    const line = whatItDid({ ...RUN, filing: FILING } as never, i18next.t as never, NOW);
    expect(line.endsWith(`${FILING.item} · ${filingLine(FILING, NOW)}`)).toBe(true);
  });

  it("does not name again the medium its own row names", () => {
    const line = whatItDid({ ...RUN, subject: FILING.item, filing: FILING } as never, i18next.t as never, NOW);
    expect(line).not.toContain(FILING.item);
    expect(line).toContain(filingLine(FILING, NOW));
  });

  it("says nothing of a copy where there is none", () => {
    expect(whatItDid({ ...RUN, filing: null } as never, i18next.t as never, NOW)).not.toContain("Disk1");
  });
});

describe("the page of a run that copies", () => {
  it("draws the bar, the turn and the folder under its « rangement »", () => {
    const html = page({ ...RUN, filing: FILING });
    expect(html).toMatch(/<progress[^>]*data-part="run\/filing-progress"[^>]*value="0.5"/);
    expect(html).toContain("3 sur 12"); // french-ok: the rendered words
    expect(html).toContain(FILING.folder);
    // A run records a step once it ended: the copy alone says this one runs.
    const dispatch = html.slice(html.indexOf('data-step="dispatch"'));
    expect(dispatch).toContain(i18next.t("screens.run.stepStatus.running"));
    expect(html.indexOf('data-part="run/filing"')).toBeGreaterThan(html.indexOf('data-step="dispatch"'));
  });

  it("draws none of it on a run that copies nothing", () => {
    expect(page({ ...RUN, filing: null })).not.toContain('data-part="run/filing"');
  });

  it("draws it on a passage too, whose steps name the one it is on", () => {
    const html = page({ ...RUN, command: "tunnel", steps: [{ name: "dispatch", status: "running" }], filing: FILING });
    expect(html.match(/data-part="run\/filing"/g)).toHaveLength(1);
  });
});
