// What a command's panel says once it was launched (row 536 D19): the run it asked, in what state, and
// what the run wrote — as text, with a way to the run's own screen.
//
// WHAT MAKES THIS NON-VACUOUS. The view is drawn over each state of a run; the sentence of one state
// is never found in another's, and no escape or object repr can reach the output.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const sent = vi.hoisted(() => ({ answer: { state: "queued", uid: "run-42" } as unknown }));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: vi.fn(async () => sent.answer),
}));
vi.mock("../../lib/shell-doors", () => ({ toast: { show: vi.fn() }, panel: { redraw: vi.fn() }, dialog: undefined }));

import { sendRun } from "./action-verbs";
import { maintenanceRoutes } from "../../mocks/handlers/maintenance";
import { pipelineRoutes } from "../../mocks/handlers/pipeline";
import { mockDials, resetMockState } from "../../mocks/state";
import * as stream from "../../mocks/stream";
import { resolve } from "../../mocks/router";
import { CommandOutcomeView, failureOf, launchedRunQuery } from "./panel-outcome";

await i18next.changeLanguage("fr");

type Run = Parameters<typeof CommandOutcomeView>[0]["run"];
const run = (extra: object): Run => ({
  runUid: "run-42", trigger: "web", dryRun: false, startedAt: "2026-12-21T17:50:00Z", endedAt: null, outcome: "running",
  durationS: null, kind: "maintenance", command: "library-status", steps: [], error: null, optionsJson: "{}",
  outputTail: null, ...extra,
}) as unknown as Run;
const drawn = (value: Run, uid = "run-42") =>
  renderToStaticMarkup(createElement(CommandOutcomeView, { uid, run: value })).replaceAll("&#x27;", "'");

describe("a launched command's outcome", () => {
  // Dev, 2026-12-26: the outcome of a blank run, added under the buttons, moved « Lancer » under the finger.
  it("keeps its place before a run is asked, and the same place whatever it says after", () => {
    const place = (html: string) => {
      expect(html).toContain('data-part="maintenance/outcome"');
      return html.slice(html.indexOf('class="') + 'class="'.length).split('"')[0].split(" ");
    };
    const before = renderToStaticMarkup(createElement(CommandOutcomeView, { uid: null, run: undefined }));
    expect(place(before).some((name) => name.startsWith("h-["))).toBe(true);
    for (const html of [drawn(undefined), drawn(run({ outcome: "queued" })), drawn(run({ outcome: "error", error: "x", outputTail: "y" }))])
      expect(place(html)).toEqual(place(before));
  });

  it("says the ask left while the run is not read yet", () => {
    expect(drawn(undefined)).toContain("Demande envoyée"); // french-ok: the rendered words
  });

  it.each([
    ["queued", "En attente dans la file"], // french-ok: the rendered words
    ["running", "En cours"], // french-ok: the rendered words
    ["success", "Terminée"], // french-ok: the rendered words
    ["error", "Échouée"], // french-ok: the rendered words
    ["killed", "Interrompue"], // french-ok: the rendered words
  ])("%s is said as «%s», and only that", (outcome, sentence) => {
    const html = drawn(run({ outcome }));
    expect(html).toContain(sentence);
    for (const other of ["En attente dans la file", "En cours", "Terminée", "Échouée", "Interrompue"]) { // french-ok: the words
      if (other !== sentence) expect(html).not.toContain(other);
    }
  });

  it("links the run's own screen, whatever its state", () => {
    expect(drawn(run({ outcome: "queued" }))).toContain('data-run="run-42"');
    expect(drawn(undefined)).toContain('data-run="run-42"');
  });

  it("shows what the run wrote, and the error of one that failed", () => {
    const html = drawn(run({ outcome: "error", error: "disk offline", outputTail: "scanned 12 files\nthen it stopped" }));
    expect(html).toContain("scanned 12 files");
    // IN THE READER'S WORDS: the engine's own text is the run page's folded detail.
    expect(html).toContain(i18next.t("screens.run.errors.engine_error"));
    expect(html).not.toContain("disk offline");
  });

  it("says a blank run was blank", () => {
    expect(drawn(run({ outcome: "success", dryRun: true }))).toContain("à blanc"); // french-ok: the rendered words
  });

  it("says a run that wrote nothing wrote nothing", () => {
    // french-ok: the rendered words
    expect(drawn(run({ outcome: "success", outputTail: "" }))).toContain("n'a rien écrit");
  });
});

describe("a launched command whose run cannot be read", () => {
  const drawnFailed = (failure: "missing" | "unreadable") =>
    renderToStaticMarkup(createElement(CommandOutcomeView, { uid: "run-42", run: undefined, failure })).replaceAll("&#x27;", "'");

  it("says the command could not start when the server holds no run, and links no run", () => {
    const html = drawnFailed("missing");
    // french-ok: the rendered words
    expect(html).toContain("n'a pas pu démarrer");
    expect(html).toContain('data-state="missing"');
    expect(html).not.toContain("Demande envoyée"); // french-ok: the rendered words
    expect(html).not.toContain("data-run=");
  });

  // A request settled without a run: read « running » while it waited for its worker, then held by nobody.
  it("says it could not start even after the run was read as running, and links no run", () => {
    const html = renderToStaticMarkup(
      createElement(CommandOutcomeView, { uid: "run-42", run: run({ outcome: "running" }), failure: "missing" }),
    ).replaceAll("&#x27;", "'");
    expect(html).toContain('data-state="missing"');
    expect(html).not.toContain("En cours"); // french-ok: the rendered words
    expect(html).not.toContain("data-run=");
  });

  it("says the read failed, never « asked », and keeps the link to the run", () => {
    const html = drawnFailed("unreadable");
    // french-ok: the rendered words
    expect(html).toContain("n'a pas pu être lu");
    expect(html).not.toContain("Demande envoyée"); // french-ok: the rendered words
    expect(html).toContain('data-run="run-42"');
  });

  it("sorts a failure: the server's 404 is missing, anything else unreadable", () => {
    expect(failureOf({ status: 404, title: "Not Found", detail: "", code: "run.not_found" })).toBe("missing");
    expect(failureOf({ status: 503, title: "Unavailable", detail: "", code: "library.unavailable" })).toBe("unreadable");
    expect(failureOf(new Error("offline"))).toBe("unreadable");
  });

  it("is what the mock gives a command whose request never became a run", async () => {
    resetMockState();
    mockDials.setMaintenanceLeavesNoRun(true);
    const at = (routes: ReturnType<typeof maintenanceRoutes>, method: string, path: string, body?: unknown) => {
      const found = resolve(routes, method, path);
      if (found === null) throw new Error(`no route ${method} ${path}`);
      return found.route.handle({ path, parameters: found.parameters, query: new URLSearchParams(), body });
    };
    const asked = at(maintenanceRoutes(), "POST", "/maintenance/actions/library-status/run", { dryRun: false }) as { uid: string };

    const read = at(pipelineRoutes(), "GET", `/pipeline/history/${asked.uid}`) as { status: number; coded?: { code: string } };

    expect(asked.uid).toBeTruthy();
    expect([read.status, read.coded?.code]).toEqual([404, "run.not_found"]);
    resetMockState();
  });
});

describe("the mock's real run", () => {
  const ask = (dryRun: boolean, action = "library-status") => {
    const routes = maintenanceRoutes();
    const path = `/maintenance/actions/${action}/run`;
    const found = resolve(routes, "POST", path);
    if (found === null) throw new Error("no route");
    return found.route.handle({ path, parameters: found.parameters, query: new URLSearchParams(), body: { dryRun } });
  };

  it("names its run and sends no event, as the lock it holds says nothing settled yet", () => {
    // A REAL RUN HOLDS THE LOCK until the layer resets: an event announcing it settled would move the levers
    // that hold still until an event arrives.
    resetMockState();
    const emitted = vi.spyOn(stream, "emit");
    const asked = ask(false) as { uid: string };
    expect(asked.uid).toMatch(/^maintenance-run-/);
    expect(emitted).not.toHaveBeenCalled();
    emitted.mockRestore();
    resetMockState();
  });

  it("announces a deleting command's trial as settled, which holds no lock", () => {
    resetMockState();
    const emitted = vi.spyOn(stream, "emit");
    ask(true, "library-clean");
    expect(emitted).toHaveBeenCalledWith("RunSettled", expect.objectContaining({ settlement: "success" }));
    emitted.mockRestore();
    resetMockState();
  });
});

describe("the ask keeps the run it named", () => {
  it("stores the uid under the command, and returns it", async () => {
    const stored: Record<string, unknown> = {};
    const client = {
      setQueryData: (key: unknown[], value: unknown) => { stored[JSON.stringify(key)] = value; },
      refetchQueries: async () => {},
    };

    const uid = await sendRun(client as never, "library-status", false);

    expect(uid).toBe("run-42");
    expect(stored[JSON.stringify(launchedRunQuery("library-status"))]).toEqual({ uid: "run-42", dry: false });
  });

  it("stores nothing when the server held no run for the ask", async () => {
    sent.answer = { state: "queued", uid: null };
    const stored: unknown[] = [];
    const client = { setQueryData: (...args: unknown[]) => stored.push(args), refetchQueries: async () => {} };

    expect(await sendRun(client as never, "library-status", true)).toBeNull();
    expect(stored).toEqual([]);
  });
});

// D19 left (dev audit 2): the panel printed the CLI's raw log, timestamped `[info]` lines included.
describe("what the panel prints of a run's output", () => {
  const LOG = "2026-12-22T08:12:26.973186 [info     ] cli.invoke.library_status      config=None";
  const WARNING = "2026-12-22T08:12:27.000000 [warning  ] indexer.cli.status        root_missing=medias2";

  it("leaves the command's own lines, and drops the log's info lines", () => {
    const html = drawn(run({ outcome: "success", outputTail: `${LOG}\nrepair queue: depth=0\n${WARNING}` }));
    expect(html).toContain("repair queue: depth=0");
    expect(html).toContain("root_missing=medias2");
    expect(html).not.toContain("[info");
    expect(html).not.toContain("cli.invoke.library_status");
  });

  // Rehearsal of 2026-12-27: « Indexer la médiathèque » opened on one raw English line per folder without an NFO.
  it("puts the summary first, and the log's warnings folded after it, counted", () => {
    const skipped = "[warning  ] indexer.item.skipped_no_provider_id media_dir=/x reason=nfo_missing";
    const html = drawn(run({ outcome: "success", outputTail: `${skipped}\n${WARNING}\n12 indexed` }));
    const [before, folded] = html.split('data-part="maintenance/raw-log"');
    expect(before).toContain("12 indexed");
    expect(before).not.toContain("nfo_missing");
    expect(folded).toContain("nfo_missing");
    expect(folded).toContain("root_missing=medias2");
    expect(folded).toContain(i18next.t("panels.maintenance.outcome.rawLog", { count: 2 }));
    expect(html).not.toContain('open=""');
  });

  // Reading of 2026-12-27: a run that ended well over a logged error folded it as one more « alerte ».
  it("says a logged error in the open, before the command's text, and folds the warnings alone", () => {
    const failed = "2026-12-27T09:45:08.607815 [error    ] library_clean.journal_store_unavailable error='disk I/O error'";
    const html = drawn(run({ outcome: "success", outputTail: `${WARNING}\n12 indexed\n${failed}` }));
    const [before, folded] = html.split('data-part="maintenance/raw-log"');
    expect(before).toContain("library_clean.journal_store_unavailable error='disk I/O error'");
    expect(before).toContain(i18next.t("panels.maintenance.outcome.loggedErrors", { count: 1 }));
    expect(before.indexOf("disk I/O error")).toBeLessThan(before.indexOf("12 indexed"));
    expect(folded).toContain(i18next.t("panels.maintenance.outcome.rawLog", { count: 1 }));

    const alone = drawn(run({ outcome: "success", outputTail: failed }));
    expect(alone).toContain("disk I/O error");
    expect(alone).not.toContain("maintenance/raw-log");
    expect(alone).not.toContain(i18next.t("panels.maintenance.outcome.wroteNothing"));
  });

  it("says the command wrote nothing when only info lines were left", () => {
    expect(drawn(run({ outcome: "success", outputTail: LOG }))).toContain(i18next.t("panels.maintenance.outcome.wroteNothing"));
  });
});

// Journeys of 2026-12-25: right after a trial the panel drew the same run's output twice, under « Lancer pour de
// vrai » and again under « Terminée à blanc ».
describe("the outcome of the run that is the open trial", () => {
  it("leaves the output to the block above, and still says what became of the run", async () => {
    const { trialDrawnAbove } = await import("./trial");
    const read = { degraded: false, trial: { runUid: "u1", endedAt: 1_000_000, output: "42 orphans" } };
    expect(trialDrawnAbove(read, "u1", 1_000_000 + 60_000)).toBe(true);
    const value = run({ outcome: "success", dryRun: true, outputTail: "42 orphans" });
    const html = renderToStaticMarkup(createElement(CommandOutcomeView, { uid: "u1", run: value, outputAbove: true }));
    expect(html).not.toContain("42 orphans");
    expect(html).not.toContain('data-part="maintenance/outcome-output"');
    expect(html).toContain('data-part="maintenance/outcome-said"');
  });

  it("draws the output itself when the run is not the open trial", async () => {
    const { trialDrawnAbove, TRIAL_VALID_MS } = await import("./trial");
    const read = { degraded: false, trial: { runUid: "u1", endedAt: 1_000_000, output: "42 orphans" } };
    expect(trialDrawnAbove(read, "u2", 1_000_000 + 60_000)).toBe(false);
    expect(trialDrawnAbove(read, "u1", 1_000_000 + TRIAL_VALID_MS + 1)).toBe(false);
    expect(trialDrawnAbove(undefined, "u1", 0)).toBe(false);
    expect(drawn(run({ outcome: "success", dryRun: true, outputTail: "42 orphans" }))).toContain("42 orphans");
  });
});
