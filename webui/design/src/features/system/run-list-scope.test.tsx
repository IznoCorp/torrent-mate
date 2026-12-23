// « Exécutions » says what its list holds (row 786, item g — the auditor's addition).
//
// WHAT MAKES THIS NON-VACUOUS. The server lists no successful pass of its quiet jobs and no index scan, so the list
// jumped a day while the schedulers above said passes an hour old: read without a word, the gap is a hole in the
// history. The section is rendered over a history, and over none.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const history = vi.hoisted(() => ({ data: undefined as unknown }));
vi.mock("./queries", () => ({
  usePipelineHistory: () => ({ data: history.data }),
  usePipelineState: () => ({ dataUpdatedAt: 0 }),
}));
vi.mock("../../ui/fact-rows", () => ({ FactRows: () => null }));
vi.mock("./run-verbs", () => ({}));

const SCOPE = "Tous les passages des planificateurs n'y figurent pas : le dernier de chacun se lit dans « Planificateurs »."; // french-ok: the rendered sentence

/** The text of the section's scope line. */
async function scope(): Promise<string> {
  await i18next.changeLanguage("fr");
  const { RunList } = await import("./run-list");
  const html = renderToStaticMarkup(createElement(RunList));
  return (/data-part="runs\/scope"[^>]*>([^<]*)</.exec(html)?.[1] ?? "").replace(/&#x27;/g, "'");
}

describe("the « Exécutions » section", () => {
  it("says not every scheduler's pass is listed, and where each one's last is read", async () => {
    history.data = { runs: [], degraded: false };
    expect(await scope()).toBe(SCOPE);
  });

  it("says it before the history has landed too: it is about the list, not about its rows", async () => {
    history.data = undefined;
    expect(await scope()).toBe(SCOPE);
  });
});
