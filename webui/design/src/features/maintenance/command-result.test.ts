// What a command's panel prints of the result the command returned: words, never a field's name nor a raw object.
//
// WHAT MAKES THIS NON-VACUOUS. The shapes are the commands' own, one per kind of value (a count, a flag, a list, counts
// by reason, a null), and the two panels that print an output are both drawn over them.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

vi.mock("../../lib/shell-doors", () => ({ toast: { show: vi.fn() }, panel: { redraw: vi.fn() }, dialog: undefined }));

import { resultInWords } from "./command-result";
import { CommandOutcomeView } from "./panel-outcome";
import { RealRunView } from "./panel-run-for-real";

await i18next.changeLanguage("fr");

const GC = '{"dry_run": true, "older_than_days": 30, "rows_to_delete": 4}';
const said = (result: object) => resultInWords(JSON.stringify(result));
const field = (key: string) => i18next.t(`panels.maintenance.result.fields.${key}`);

describe("a command's result", () => {
  it("is drawn in words by both panels that print an output", () => {
    const run = { runUid: "u1", dryRun: true, outcome: "success", outputTail: GC, error: null, steps: [] } as never;
    const outcome = renderToStaticMarkup(createElement(CommandOutcomeView, { uid: "u1", run }));
    const state = { kind: "open", trial: { runUid: "u1", endedAt: 1, output: GC }, closesAt: 2 } as never;
    const real = renderToStaticMarkup(createElement(RealRunView, { state, refusal: null, asking: false, onRun: () => undefined }));
    for (const html of [outcome, real]) {
      expect(html).toContain(`${field("rows_to_delete")} : 4`);
      expect(html).not.toContain("rows_to_delete");
      expect(html).not.toContain("dry_run");
    }
  });

  it("says a flag only when it is true, and nothing of a value that is not known", () => {
    expect(said({ processed: 3, budget_exhausted: false })).toBe(`${field("processed")} : 3`);
    expect(said({ processed: 3, budget_exhausted: true })).toContain(field("budget_exhausted"));
    expect(said({ repair_would_drain: 0, oldest_pending_age_seconds: null })).toBe(`${field("repair_would_drain")} : 0`);
  });

  it("counts a list and names what a person can recognise in it", () => {
    const lines = said({
      ghost_items: [{ item_id: 7, title: "Un film", dispatch_path: "/d/Un film (2001)", reason: "gone" }],
      groups: [{ dispatch_path: "/d/films/Un autre (2002)", keeper_id: 1, merged_ids: [2] }],
      duplicates: [{ provider: "tmdb", provider_id: 12, kind: "movie", rows: [] }],
      phantom_rows: [41, 42],
      errors: [],
    }).split("\n");
    expect(lines).toEqual([
      `${field("ghost_items")} : 1`, "  · Un film",
      `${field("groups")} : 1`, "  · Un autre (2002)",
      `${field("duplicates")} : 1`, "  · tmdb 12",
      `${field("phantom_rows")} : 2`,
    ]);
  });

  it("sums the counts by reason, then says the reasons that hold something", () => {
    const lines = said({ skipped: { nfo_missing: 2, nfo_parse_error: 0, no_provider_id: 1 } }).split("\n");
    expect(lines[0]).toBe(`${field("skipped")} : 3`);
    expect(lines).toHaveLength(3);
  });
});

describe("a result nobody worded", () => {
  const untold = i18next.t("panels.maintenance.result.untold");

  it("is a sentence, never the object", () => {
    expect(said({ flux_capacitor: 3 })).toBe(untold);
    expect(said({ processed: 1, flux_capacitor: 3 })).toBe(`${field("processed")} : 1\n${i18next.t("panels.maintenance.result.more")}`);
  });

  it("stands for a representation folded over several lines too, and leaves what follows", () => {
    expect(resultInWords("{'apply': False, 'rows': [{'title': 'Un',\n'id': 1}, {'title': 'Deux',\n'id': 2}]}\nFini.")).toBe(`${untold}\nFini.`);
    expect(resultInWords("{\n    'rows': [\n        {'id': 1}\n    ]\n}\nFini.")).toBe(`${untold}\nFini.`);
    expect(resultInWords('tle": "Un"}], "would_fix": 2}\nFini.')).toBe(`${untold}\nFini.`);
  });

  it("never touches a sentence the command wrote itself, a bracketed name included", () => {
    const own = "[Groupe] Un film (2001)\n12 fichiers sans NFO";
    expect(resultInWords(own)).toBe(own);
  });
});
