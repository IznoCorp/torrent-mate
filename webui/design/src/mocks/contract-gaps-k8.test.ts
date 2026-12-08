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
import { mockState, resetMockState } from "./state";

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
    ["/maintenance/disks", "freeBytes,id,state,totalBytes"],
    ["/maintenance/index-health", "at,count,id,mode,parts,state"],
    ["/maintenance/schedulers", "cron,enabled,id,lastAt,lastOutcome,lastRunUid,nextAt,state"],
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

describe("the lock names its holder (K8-G10)", () => {
  it("declares holder, command and runUid", () => {
    for (const field of ["holder", "command", "runUid"]) expect(SCHEMAS.LockState.required).toContain(field);
  });

  it("answers the pipeline while it runs, and nobody when free", () => {
    expect(call("GET", "/maintenance/locks").payload.pipelineLock.holder).toBeNull();
    mockState().pipelineState = "running";
    expect(call("GET", "/maintenance/locks").payload.pipelineLock.holder).toBe("pipeline");
  });
});
