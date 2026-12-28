// The layer answers Système's and Maintenance's gaps as the contract closes them (K8-G1 to G5, G8 to G10).
//
// WHAT MAKES THIS NON-VACUOUS. Each correction is held two ways: the CONTRACT says it (the old
// sentence fields are gone, the new fields required), and the LAYER answers it on every row,
// never the first one alone — so no page can keep reading a sentence it was never owed.
import { beforeEach, describe, expect, it } from "vitest";
import contract from "../../../../contract/openapi.json";
import { routes } from "./handlers";
import { poseServiceDown } from "./handlers/posed-block";
import { resolve, settled } from "./router";
import { scenario } from "./scenario";
import { mockDials, mockState, resetMockState } from "./state";
import { todoCards } from "../lib/arrival-slots";
import { passageOutcome } from "../features/system/outcome";

type Answer = { status: number; payload: any };

const CONTRACT = contract as any;
const SCHEMAS = CONTRACT.components.schemas;

/**
 * Calls one operation as the interface would.
 *
 * @param method The method.
 * @param path The path, its identifier already encoded.
 * @param query The query string.
 * @param body The request body, if any.
 * @returns The answer.
 */
function call(method: string, path: string, query = "", body?: unknown): Answer {
  const found = resolve(routes(), method, path);
  if (found === null) throw new Error(`no route ${method} ${path}`);
  const answer = found.route.handle({ path, parameters: found.parameters, query: new URLSearchParams(query), body });
  return settled(200, answer as never) as Answer;
}

/** The keys of every row of one list read, sorted, each distinct set once. */
const shapes = (path: string) => [...new Set((call("GET", path).payload as object[])
  .map((row) => Object.keys(row).sort().join()))];

beforeEach(() => resetMockState());

describe("what the review asked of the layer", () => {
  it("names the command asked as the lock's holder", () => {
    call("POST", "/maintenance/actions/library-clean/run", "", { dryRun: false });
    expect(call("GET", "/maintenance/locks").payload.pipelineLock)
      .toMatchObject({ held: true, holder: "maintenance", command: "library-clean" });
  });

  it("takes a mode nobody named as the preview, as the contract says: an empty body never runs for real", () => {
    // An action that offers a preview: nothing is held.
    expect(call("POST", "/maintenance/actions/library-clean/run", "", {}).payload.state).toBe("queued");
    expect(call("POST", "/maintenance/actions/library-repair/run").payload.state).toBe("queued");
    expect(call("GET", "/maintenance/locks").payload.pipelineLock.held).toBe(false);
    // A writing action with no preview: its real run must be asked.
    const refusal = call("POST", "/maintenance/actions/library-verify/run", "", {});
    expect([refusal.status, refusal.payload.code]).toEqual([400, "request.invalid"]);
    expect(call("GET", "/maintenance/locks").payload.pipelineLock.held).toBe(false);
    // A read-only action has nothing to preview and writes nothing: it runs.
    call("POST", "/maintenance/actions/library-status/run", "", {});
    expect(call("GET", "/maintenance/locks").payload.pipelineLock)
      .toMatchObject({ held: true, command: "library-status" });
  });

  it("forgets a stopped command: the next holder of the lock is not named after it", () => {
    call("POST", "/maintenance/actions/library-clean/run", "", { dryRun: false });
    call("POST", "/pipeline/kill");
    call("POST", "/acquisition/detect");
    expect(call("GET", "/maintenance/locks").payload.pipelineLock)
      .toMatchObject({ holder: "maintenance", command: "follow-detect" });
  });

  it("journals nothing after the layer's today, newest first", () => {
    const rows = call("GET", "/maintenance/destructive-log").payload.rows as { at: number }[];
    const endOfToday = Date.parse(`${scenario().now}T23:59:59+02:00`) / 1000;
    expect(rows.filter((row) => row.at > endOfToday)).toEqual([]);
    expect(rows.map((row) => row.at)).toEqual([...rows.map((row) => row.at)].sort((a, b) => b - a));
  });

  it("lists the command line among the journal's actors", () => {
    expect(SCHEMAS.JournalRow.properties.actor.enum).toContain("cli");
  });
});

describe("the five reads answer facts, never sentences (K8-G1)", () => {
  it("no schema carries the fixture's sentences", () => {
    expect(SCHEMAS.Fact).toBeUndefined();
  });

  it.each([
    ["/system/services", "checkedAt,id,since,state"],
    ["/system/dependencies", "checkedAt,id,since,state"],
    ["/maintenance/disks", "floorBytes,freeBytes,id,state,totalBytes"],
    ["/maintenance/index-health", "at,count,id,mode,parts,state"],
    ["/maintenance/schedulers", "command,cron,enabled,id,lastAt,lastOutcome,lastRunUid,nextAt,offBy,state"],
  ])("%s answers every row in one shape", (path, keys) => {
    expect(shapes(path)).toEqual([keys]);
  });

  it("serves each component's own site, engine and shared deployment", () => {
    expect((call("GET", "/system/services").payload as any[]).map((one) => one.id))
      .toEqual(["web", "supervisor", "autodeploy"]);
    expect(SCHEMAS.ComponentState.enum).toContain("unknown");
  });

  it("serves a dependency posed down since when", () => {
    poseServiceDown("plex", 5);
    const plex = (call("GET", "/system/dependencies").payload as any[]).find((one) => one.id === "plex");
    expect(plex.state).toBe("offline");
    expect(plex.since).toBeLessThan(Date.now() / 1000);
  });
});

describe("the errors are a tally and the latest, as facts (K8-G2)", () => {
  it("declares and answers {total, outOf, latest}", () => {
    expect(Object.keys(SCHEMAS.CodeErrors.properties).sort()).toEqual(["latest", "outOf", "total"]);
    const answer = call("GET", "/system/errors").payload;
    expect(typeof answer.total).toBe("number");
    expect(Object.keys(answer.latest).sort()).toEqual(["at", "code", "command", "runUid", "step"]);
  });
});

describe("the journal is rows of facts, a page at a time (K8-G3)", () => {
  it("declares limit and offset", () => {
    const names = CONTRACT.paths["/maintenance/destructive-log"].get.parameters.map((one: any) => one.name);
    expect(names).toEqual(["limit", "offset"]);
  });

  it("pages, and keeps the total of the whole journal", () => {
    const all = call("GET", "/maintenance/destructive-log").payload;
    const second = call("GET", "/maintenance/destructive-log", "limit=2&offset=1").payload;
    expect(second.rows).toEqual(all.rows.slice(1, 3));
    expect(second.total).toBe(all.total);
  });
});

describe("a maintenance action is ids and codes (K8-G4, G5)", () => {
  it("declares the enums and no word", () => {
    const properties = SCHEMAS.MaintenanceAction.properties;
    expect(Object.keys(properties).sort()).toEqual(["dryRun", "group", "id", "long", "risk", "unavailable"]);
    expect(properties.risk.enum).toEqual(["ro", "write", "destructive"]);
    expect(properties.group.enum).toEqual(["query", "scan", "repair", "clean", "fix", "analyze"]);
  });

  it("declares and answers a 404 for an action nobody holds", () => {
    const run = CONTRACT.paths["/maintenance/actions/{actionId}/run"].post;
    expect(run.responses["404"]).toEqual({ $ref: "#/components/responses/Problem" });
    const answer = call("POST", "/maintenance/actions/library-search/run", "", { dryRun: false });
    expect([answer.status, answer.payload.code]).toEqual([404, "maintenance.action_unknown"]);
  });
});

describe("a run is facts: reasons as codes, the failing step, the blocked count (K8-G8, G9)", () => {
  it("declares the reasons as codes with their parameters", () => {
    expect(SCHEMAS.StepTiming.properties.reasons.items).toEqual({ $ref: "#/components/schemas/StepReason" });
    expect(SCHEMAS.StepReason.required.sort()).toEqual(["code", "params"]);
  });

  it("drops the summary's sentences and adds its facts", () => {
    const properties = Object.keys(SCHEMAS.RunSummary.properties);
    for (const gone of ["when", "succeeded", "cause", "result"]) expect(properties).not.toContain(gone);
    for (const added of ["failedStep", "blockedCount", "subject"]) {
      expect(SCHEMAS.RunSummary.required).toContain(added);
    }
    expect(SCHEMAS.PipelineExecution).toBeUndefined();
  });

  it("serves every seeded reason as a declared code, and the facts on every summary", () => {
    const runs = call("GET", "/pipeline/history").payload.runs as any[];
    let reasons = 0;
    for (const summary of runs) {
      const detail = call("GET", `/pipeline/history/${summary.runUid}`).payload;
      for (const step of detail.steps) {
        for (const reason of step.reasons ?? []) {
          reasons += 1;
          expect(SCHEMAS.StepReasonCode.enum).toContain(reason.code);
        }
      }
      const failed = detail.steps.find((step: any) => step.status === "error");
      expect(summary.failedStep).toBe(failed?.name ?? null);
    }
    expect(reasons).toBeGreaterThan(0);
    expect(runs.some((run) => run.blockedCount > 0)).toBe(true);
    expect(runs.some((run) => run.failedStep !== null)).toBe(true);
  });
});

describe("a run's list steps and its page (row 906)", () => {
  it("lists each step with the end its page serves, and names no journey on the list", () => {
    const runs = call("GET", "/pipeline/history").payload.runs as any[];
    expect(runs.length).toBeGreaterThan(0);
    for (const summary of runs) {
      const detail = call("GET", `/pipeline/history/${summary.runUid}`).payload;
      expect(summary.steps.map((step: any) => step.endedAt))
        .toEqual(detail.steps.map((step: any) => step.endedAt ?? null));
      expect(summary).not.toHaveProperty("journeyId");
    }
  });

  it("lists a late Plex failure with its end, so the list line says its hour", () => {
    mockDials.setRunPlexEndedAfter("failed", "Les Grues de Marbre");
    const listed = (call("GET", "/pipeline/history").payload.runs as any[]).find((run) => run.subject === "Les Grues de Marbre");
    expect(passageOutcome(listed)?.word).toBe("screens.run.outcome.lateFailureAt");
  });

  it("names the journey of a card « À traiter » holds, and one no card carries when it is gone", () => {
    const journeys = () => todoCards(call("GET", "/acquisition/to-handle").payload).map((card) => card.journeyId);
    const page = () => {
      const run = (call("GET", "/pipeline/history").payload.runs as any[]).find((one) => one.kind === "pipeline");
      return call("GET", `/pipeline/history/${run.runUid}`).payload;
    };
    mockDials.setRunPlexEndedAfter("failed", "Les Grues de Marbre");
    mockDials.setRunJourney(true);
    const held = page();
    expect(journeys()).toContain(held.journeyId);
    mockDials.setRunJourney(false);
    const gone = page();
    expect(typeof gone.journeyId).toBe("string");
    expect(journeys()).not.toContain(gone.journeyId);
  });
});

describe("the lock names its holder (K8-G10)", () => {
  it("declares holder, command and runUid", () => {
    for (const field of ["holder", "command", "runUid"]) expect(SCHEMAS.LockState.required).toContain(field);
  });

  it("answers the pipeline while it runs, and nobody when free", () => {
    expect(call("GET", "/maintenance/locks").payload.pipelineLock.holder).toBeNull();
    mockState().pipelineState = "running";
    expect(call("GET", "/maintenance/locks").payload.pipelineLock.holder).toBe("pipeline");
  });

  it("answers a stale writer as the server does: stale, not held, nobody named", () => {
    mockState().pipelineState = "running";
    mockState().lockStale = true;
    expect(call("GET", "/maintenance/locks").payload.pipelineLock)
      .toMatchObject({ held: false, stale: true, holder: null });
  });
});

/** The digest `readSettings` answers for one file. */
function digestOf(file: string): string {
  const topics = call("GET", "/config/schema").payload as { files: { name: string; digest: string }[] }[];
  return topics.flatMap((topic) => topic.files).find((one) => one.name === file)!.digest;
}

/** The value `readSettings` answers for one key. */
function rawOf(key: string): unknown {
  const topics = call("GET", "/config/schema").payload as { settings: { key: string; raw: unknown }[] }[];
  return topics.flatMap((topic) => topic.settings).find((one) => one.key === key)!.raw;
}

const FREE_SPACE = "thresholds.min_free_space_staging_gb";
const save = (file: string, body: unknown) => call("PUT", `/config/files/${file}`, "", body);

describe("a save is some keys over the version read (K8-G6)", () => {
  it("declares {edits, digest} and 404 configuration.file_unknown", () => {
    const put = CONTRACT.paths["/config/files/{name}"].put;
    const body = put.requestBody.content["application/json"].schema;
    expect(body.required).toEqual(["edits", "digest"]);
    expect(Object.keys(body.properties)).toEqual(["edits", "digest"]);
    expect(put.responses["404"]).toBeDefined();
  });

  it("writes the keys asked over the digest read, and answers a new digest", () => {
    const read = digestOf("thresholds");
    expect(save("thresholds", { edits: { [FREE_SPACE]: 41 }, digest: read }).payload).toMatchObject({ conflict: false });
    expect(rawOf(FREE_SPACE)).toBe(41);
    expect(digestOf("thresholds")).not.toBe(read);
  });

  it("writes nothing over a digest that moved, and says conflict", () => {
    const read = digestOf("thresholds");
    save("thresholds", { edits: { [FREE_SPACE]: 41 }, digest: read });
    expect(save("thresholds", { edits: { [FREE_SPACE]: 42 }, digest: read }).payload).toMatchObject({ conflict: true });
    expect(rawOf(FREE_SPACE)).toBe(41);
  });

  it("refuses a file this environment has none of, the master and the local override among them", () => {
    for (const file of ["nowhere", "config", "local"]) {
      expect(save(file, { edits: {}, digest: "" })).toMatchObject({ status: 404, payload: { code: "configuration.file_unknown" } });
    }
  });

  it("writes the ranking's criteria as one edit over the file's digest", () => {
    const file = call("GET", "/config/files/ranking.json5").payload;
    const criteria = file.values.ranking.criteria.map((one: object, index: number) => (index === 0 ? { ...one, weight: 9 } : one));
    expect(save("ranking.json5", { edits: { "ranking.criteria": criteria }, digest: file.digest }).payload)
      .toMatchObject({ conflict: false });
    expect(call("GET", "/config/files/ranking.json5").payload.values.ranking.criteria[0].weight).toBe(9);
  });

  it("answers a tracker still failing by code, naming it and why", () => {
    const answer = save("tracker", { edits: { "tracker.providers.digitalcore.club.enabled": true }, digest: digestOf("tracker") });
    expect(answer).toMatchObject({
      status: 422, payload: { code: "tracker.still_failing", params: { tracker: "digitalcore.club", reason: "key_refused" } },
    });
  });
});

describe("the settings are served without words (K8-G7)", () => {
  it("drops every sentence from the schemas", () => {
    expect(Object.keys(SCHEMAS.SettingsTopic.properties)).toEqual(["id", "fileNames", "files", "settings"]);
    // THE RULES ARE FIGURES, MARKS AND NAMES, not words: what a field takes, so a value is refused where it is typed.
    expect(Object.keys(SCHEMAS.Setting.properties).sort()).toEqual([
      "absolute", "choices", "defaultNumber", "exclusiveMaximum", "exclusiveMinimum", "fallback", "file", "integer", "key", "maximum", "minimum",
      "precision", "raw", "required", "type", "written",
    ]);
    expect(Object.keys(SCHEMAS.Secret.properties).sort()).toEqual(["defined", "key"]);
  });

  it("answers every topic and setting in that shape, each topic with its files' digests", () => {
    for (const topic of call("GET", "/config/schema").payload as any[]) {
      expect(Object.keys(topic).sort()).toEqual(["fileNames", "files", "id", "settings"]);
      expect(topic.files.map((one: { name: string }) => one.name)).toEqual(topic.fileNames);
      for (const setting of topic.settings) expect(["choices", "defaultNumber", "exclusiveMinimum", "fallback", "file", "key", "precision", "raw", "type"]).toEqual(expect.arrayContaining(Object.keys(setting)));
    }
    expect(shapes("/config/secrets")).toEqual(["defined,key"]);
  });

  it("files the scheduled passages in the `schedules` file, a cadence and a switch for each job", () => {
    const passes = (call("GET", "/config/schema").payload as any[]).find((topic) => topic.id === "passages");
    expect(passes.fileNames).toEqual(["schedules"]);
    const jobs = (call("GET", "/maintenance/schedulers").payload as { id: string }[]).map((one) => one.id);
    expect(passes.settings.map((one: { key: string }) => one.key).sort())
      .toEqual(["schedules.enabled", ...jobs.flatMap((job) => [`schedules.jobs.${job}.cron`, `schedules.jobs.${job}.enabled`])].sort());
  });
});

describe("the restart says which processes owe it (K8-G11)", () => {
  it("declares `processes` and answers none until a write", () => {
    const declared = CONTRACT.paths["/config/status"].get.responses["200"].content["application/json"].schema;
    expect(declared.required).toContain("processes");
    expect(call("GET", "/config/status").payload).toEqual({ restartRequired: false, processes: [], files: [], restartAvailable: true });
    save("thresholds", { edits: { [FREE_SPACE]: 41 }, digest: digestOf("thresholds") });
    expect(call("GET", "/config/status").payload).toEqual({
      restartRequired: true, processes: ["supervisor", "web"], files: ["thresholds"], restartAvailable: true });
  });
});
