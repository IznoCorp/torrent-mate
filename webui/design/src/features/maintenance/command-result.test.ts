// What a command's panel prints of the result the command returned: words, never a field's name nor a raw object.
//
// WHAT MAKES THIS NON-VACUOUS. The shapes are the commands' own, one per kind of value (a count, a flag, a list, counts
// by reason, a null), and the two panels that print an output are both drawn over them.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

vi.mock("../../lib/shell-doors", () => ({ toast: { show: vi.fn() }, panel: { redraw: vi.fn() }, dialog: undefined }));

import { resultInWords } from "../../lib/command-result";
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
      expect(html).toContain(`${field("rows_to_delete")} : 4`);
      expect(html).not.toContain("rows_to_delete");
      expect(html).not.toContain("dry_run");
    }
  });

  it("names each season whose episode count was wrong, in a trial as in the run itself", () => {
    const details = [{ title: "Friends", season: 9, old_count: 49, actual_count: 23 }];
    const season = i18next.t("panels.maintenance.result.entry.seasonCount", { season: 9, before: 49, after: 23 });
    for (const result of [{ apply: false, would_fix: 1, details }, { apply: true, fixed: 1, details }]) {
      expect(said(result)).toContain(`· Friends\n    ${season}`);
    }
  });

  it("says a flag only when it is true, and nothing of a value that is not known", () => {
    expect(said({ processed: 3, budget_exhausted: false })).toBe(`${field("processed")} : 3`);
    expect(said({ processed: 3, budget_exhausted: true })).toContain(field("budget_exhausted"));
    expect(said({ repair_would_drain: 0, oldest_pending_age_seconds: null })).toBe(`${field("repair_would_drain")} : 0`);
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
      `${field("ghost_items")} : 1`, "  · Un film",
      `${field("groups")} : 1`, "  · Un autre (2002)",
      `${field("duplicates")} : 1`, "  · tmdb 12",
      `${field("phantom_rows")} : 2`,
    ]);
  });

  it("sums the counts by reason, then says the reasons that hold something", () => {
    const lines = said({ skipped: { nfo_missing: 2, nfo_parse_error: 0, no_provider_id: 1 } }).split("\n");
    expect(lines[0]).toBe(`${field("skipped")} : 3`);
    expect(lines).toHaveLength(3);
  });
});

describe("the things a result names", () => {
  it("draws a diagnosis' problems first, each with what was found, and never a check's code", () => {
    const text = said({ checks: [
      { check: "integrity_check", status: "ok", count: null },
      { check: "nfo_missing", status: "warn", count: 3 },
      { check: "phantom_paths", status: "skip", count: null },
    ] });
    const name = (check: string) => i18next.t(`panels.maintenance.result.check.${check}.name`);
    expect(text.split("\n")).toEqual([
      `${field("checks_problems")} : 1`, `  · ${name("nfo_missing")}`,
      `    ${i18next.t("panels.maintenance.result.check.nfo_missing.found", { count: 3 })}`,
      `${field("checks_ok")} : 1`, `  · ${name("integrity_check")}`,
      `${field("checks_skipped")} : 1`, `  · ${name("phantom_paths")}`,
    ]);
  });

  it("names each medium to improve with its size, its priority and the reasons", () => {
    const text = said({ recommendations: [{ title: "Un film", priority: "high", size_bytes: 1024 ** 3, notes: ["trop gros"] }] });
    expect(text).toContain("  · Un film");
    expect(text).toContain(i18next.t("panels.maintenance.result.entry.priority.high"));
    expect(text).toContain("trop gros");
    expect(text).not.toMatch(/high|size_bytes/);
  });

  it("says a failed check in words, and an instant in the reader's zone", () => {
    const text = said({ problems: [{ title: "Un film", year: 2001, checks: ["dir_naming"], to_improve: [] }], last_scan_at: 1780000000 });
    expect(text).toContain("Un film (2001)");
    expect(text).toContain(i18next.t("checks.dir_naming"));
    expect(text).not.toMatch(/dir_naming|1780000000/);
  });

  it("says a file not found, that it is kept, and when it goes", () => {
    const text = said({ files_not_found: { count: 12, first: [{ title: "a.mkv", passes_left: 1 }, { title: "b.mkv", passes_left: 2 }] } });
    expect(text.split("\n")[0]).toBe(`${field("files_not_found")} : 12`);
    expect(text).toContain(i18next.t("panels.maintenance.result.entry.passesLeft", { count: 1 }));
    expect(text).toContain(i18next.t("panels.maintenance.result.entry.passesLeft", { count: 2 }));
    expect(text).toContain(i18next.t("panels.maintenance.result.entry.others", { count: 10 }));
  });

  it("bounds a long list, the rest one tap away and counted", () => {
    const facts = { recommendations: Array.from({ length: 25 }, (_, at) => ({ title: `Film ${at}`, notes: [] })) };
    const run = { runUid: "u1", dryRun: false, outcome: "warned", outputTail: JSON.stringify(facts), error: null, steps: [] } as never;
    const html = renderToStaticMarkup(createElement(CommandOutcomeView, { uid: "u1", run })).replaceAll("&#x27;", "'");
    expect(html).toContain(i18next.t("panels.maintenance.outcome.warned"));
    const [open, folded] = html.split(i18next.t("panels.maintenance.result.seeOthers", { count: 17 }));
    expect(open).toContain("Film 7<");
    expect(open).not.toContain("Film 8<");
    expect(folded).toContain("Film 24<");
  });
});

describe("a diagnosis that could not read everything", () => {
  const line = (key: string, params = {}) => i18next.t(`panels.maintenance.result.check.${key}`, params);

  it("names the disk away, and counts no missing folder when it found none", () => {
    const text = said({ checks: [{ check: "phantom_paths", status: "warn", count: 0, disks: ["Films"] }] });
    expect(text).toContain(i18next.t("panels.maintenance.result.entry.disksAway", { count: 1, disks: "Films" }));
    expect(text).not.toContain(line("phantom_paths.found", { count: 0 }));
    const both = said({ checks: [{ check: "phantom_paths", status: "warn", count: 2, disks: ["Films"] }] });
    expect(both).toContain(line("phantom_paths.found", { count: 2 }));
    expect(both).toContain("Films");
  });

  it("counts the files it could not read, and never says it found none", () => {
    const text = said({ checks: [{ check: "whole_videos", status: "warn", count: 0, filesUnread: 3 }] });
    expect(text).toContain(i18next.t("panels.maintenance.result.entry.filesUnread", { count: 3 }));
    expect(text).not.toContain(line("whole_videos.found", { count: 0 }));
    const both = said({ checks: [{ check: "whole_videos", status: "warn", count: 2, filesUnread: 1 }] });
    expect(both).toContain(line("whole_videos.found", { count: 2 }));
    expect(both).toContain(i18next.t("panels.maintenance.result.entry.filesUnread", { count: 1 }));
  });

  it("says a store it could not read, never that it holds nothing", () => {
    const text = said({ checks: [{ check: "index_outbox_failed", status: "warn", count: null, unread: true }] });
    expect(text).toContain(i18next.t("panels.maintenance.result.entry.checkUnread"));
    expect(text).not.toContain(line("index_outbox_failed.found", { count: 0 }));
  });
});

describe("a validation's corrections", () => {
  const corrected = [
    { title: "Un film", year: 2001, removed: ["Extras/vide"], renamed: [] },
    { title: "Autre 2002", year: null, removed: [], renamed: [{ from: "Autre 2002", to: "Autre (2002)" }] },
  ];
  const entry = (key: string, params: Record<string, string>) => i18next.t(`panels.maintenance.result.entry.${key}`, params);

  it("are named by a trial as what would be done, and by the real run as done", () => {
    const [trial, real] = [said({ apply: false, corrected }), said({ apply: true, corrected })];
    for (const [text, tense] of [[trial, "would"], [real, "did"]] as const) {
      expect(text).toContain(entry(`${tense}Remove`, { name: "Extras/vide" }));
      expect(text).toContain(entry(`${tense}Rename`, { from: "Autre 2002", to: "Autre (2002)" }));
    }
    expect(trial).not.toContain(entry("didRemove", { name: "Extras/vide" }));
  });
});

describe("a trial's result", () => {
  // THE COMMANDS THAT PRINT ONE KEY FOR A TRIAL AND FOR A REAL RUN: in a trial the count is what would change.
  const SHARED: [flag: string, trial: boolean, counts: object][] = [
    ["dry_run", true, { items_updated: 12, ids_added_count: 30, ratings_added_count: 5 }],
    ["dry_run", true, { canonical_provider_populated: 3, external_ids_seeded_with_canonical: 2, external_ids_seeded_alone: 1 }],
    ["apply", false, { episode_level_fixed: 2, item_level_fixed: 1 }],
    ["apply", false, { plan: [{ survivor: 1, reason: "newest", deleted: [2] }] }],
  ];

  it("never says as done what only a real run does", () => {
    for (const [flag, trial, counts] of SHARED) {
      const real = said({ [flag]: !trial, ...counts }).split("\n");
      const dry = said({ [flag]: trial, ...counts }).split("\n");
      expect(real).toEqual(Object.entries(counts).map(([key, value]) => `${field(key)} : ${Array.isArray(value) ? value.length : value}`));
      expect(dry).toHaveLength(real.length);
      for (const line of dry) {
        expect(real).not.toContain(line);
        expect(line).toMatch(/ser(?:ait|aient) /); // french-ok: the conditional a trial speaks in
      }
    }
  });

  it("keeps the words of what a trial does measure", () => {
    expect(said({ dry_run: true, items_scanned: 9 })).toBe(`${field("items_scanned")} : 9`);
  });
});

describe("a result nobody worded", () => {
  const untold = i18next.t("panels.maintenance.result.untold");

  it("is a sentence, never the object", () => {
    expect(said({ flux_capacitor: 3 })).toBe(untold);
    expect(said({ processed: 1, flux_capacitor: 3 })).toBe(`${field("processed")} : 1\n${i18next.t("panels.maintenance.result.more")}`);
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
