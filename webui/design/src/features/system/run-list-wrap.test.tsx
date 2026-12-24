// The list's late line wraps rather than being cut (row 906): its words are a sentence with an hour, which a chip on
// one line cuts at 320px (`responsive.py`, `system-runs-late-failure`).
//
// WHAT MAKES THIS NON-VACUOUS. The list is drawn over two passages, one late and one plain, through the real fact
// rows: only the late one's chip may wrap and only its row caps the value's track; the plain one keeps the default
// chip and row, to the class.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";

const shown = vi.hoisted(() => ({ history: undefined as unknown }));
vi.mock("./queries", () => ({
  usePipelineHistory: () => ({ data: shown.history }),
  usePipelineState: () => ({ dataUpdatedAt: 0 }),
}));
vi.mock("./run-verbs", () => ({}));

// What the wrapping variants add, as `ui/variants/surfaces.ts` writes them and the markup escapes them.
const CHIP_WRAPS = "[&amp;.chip]:whitespace-normal";
const VALUE_CAPPED = "[&amp;.fw]:grid-cols-[minmax(0,1fr)_fit-content(60%)]";

/**
 * One medium's passage as the list answers it.
 *
 * @param uid Its uid.
 * @param late Whether its Plex check failed after it, at a served hour.
 * @returns The summary.
 */
function passage(uid: string, late: boolean): Schemas["RunSummary"] {
  return {
    runUid: uid, trigger: "completion", dryRun: false, startedAt: "2026-08-14T05:08:22+00:00",
    endedAt: "2026-08-14T05:10:06+00:00", outcome: "success", durationS: 104, kind: "pipeline", command: null,
    error: null, subject: "Les Grues de Marbre", blockedCount: 0, failedStep: late ? "plex" : null,
    steps: [
      { name: "dispatch", status: "success", successCount: 1 },
      late
        ? { name: "plex", status: "error", successCount: 0, endedAfterRun: true, endedAt: "2026-08-14T05:35:06+00:00" }
        : { name: "plex", status: "success", successCount: 1 },
    ],
  } as Schemas["RunSummary"];
}

/**
 * The row the list draws for one passage, as markup.
 *
 * @param html The whole list.
 * @param uid The passage's uid.
 * @returns Its row's body, opening tag to the chip's closing one.
 */
function rowOf(html: string, uid: string): string {
  return html.match(new RegExp(`<button[^>]*data-run="${uid}"[^>]*>.*?data-part="chip"[^>]*>`))?.[0] ?? "";
}

describe("the list's late line", () => {
  it("wraps its chip inside a row whose value takes at most 60% of the line; a plain line keeps the default", async () => {
    await i18next.changeLanguage("fr");
    shown.history = { runs: [passage("late", true), passage("plain", false)], degraded: false };
    const { RunList } = await import("./run-list");
    const html = renderToStaticMarkup(createElement(RunList));
    const late = rowOf(html, "late");
    const plain = rowOf(html, "plain");
    expect(late).toContain(CHIP_WRAPS);
    expect(late).toContain(VALUE_CAPPED);
    expect(plain).not.toBe("");
    expect(plain).not.toContain(CHIP_WRAPS);
    expect(plain).not.toContain(VALUE_CAPPED);
  });
});
