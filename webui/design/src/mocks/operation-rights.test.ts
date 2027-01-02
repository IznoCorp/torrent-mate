// The refusal side's table is WHOLE: every operation the layer answers names
// what it asks for, and every write names one right the ceiling can subtract.
import { describe, expect, it } from "vitest";
import { routes } from "./handlers";
import { OPERATION_RIGHTS, subjectOf } from "./operation-rights";
import { closedKey, journeyIdOf } from "./held-card";
import CONTRACT from "../../../../contract/openapi.json";

// The session's own acts: every identity, under any ceiling (F28). The account's own state
// joins them (the operator, 2026-10-03) — its notification writes, its « × » seen-marks, a local
// account's own password: an account's own settings, not a delegable capability.
const SESSION = new Set([
  "signIn", "signOut", "startPlexSignIn", "signInWithPlex", "changeOwnPassword", "setOwnLanguage", "revokeOwnSession", "markNoticesRead",
  "updateNotificationPreference", "registerPushDevice", "unregisterPushDevice", "dismissClosure",
  // An act the account asked itself, taken back while it waits.
  "cancelQueuedAct",
  // An access the account gives its own assistant, and takes back.
  "createAssistantAccess", "revokeAssistantAccess",
]);

describe("every operation names the right it asks for", () => {
  const table = routes();

  it("names every route the layer answers", () => {
    const unnamed = table.map((route) => route.operationId).filter((id) => !(id in OPERATION_RIGHTS));
    expect(unnamed).toEqual([]);
  });

  it("names no operation the layer does not answer", () => {
    const answered = new Set(table.map((route) => route.operationId));
    expect(Object.keys(OPERATION_RIGHTS).filter((id) => !answered.has(id))).toEqual([]);
  });

  it("gates every write but the session's own acts", () => {
    const loose = table
      .filter((route) => route.method !== "GET" && !SESSION.has(route.operationId))
      .filter((route) => OPERATION_RIGHTS[route.operationId] === null)
      .map((route) => route.operationId);
    expect(loose).toEqual([]);
  });
});

// THE CONTRACT CARRIES THE SAME TABLE, as `x-rights` on every operation: it is what
// the backend builds its refusals on, and what the layer reads. Written by
// `npm run stamp-operation-rights` from `OPERATION_RIGHTS`; this guard refuses an
// operation that carries none and one that says something the table does not.
describe("the contract's x-rights", () => {
  const everyOperation = Object.values(CONTRACT.paths)
    .flatMap((methods) => Object.values(methods)) as unknown as Array<Record<string, unknown>>;

  it("is carried by every operation", () => {
    const bare = everyOperation.filter((operation) => !("x-rights" in operation))
      .map((operation) => operation.operationId);
    expect(bare).toEqual([]);
  });

  it("says, for every operation, what the table says", () => {
    const wrong = everyOperation
      .filter((operation) => JSON.stringify(operation["x-rights"])
        !== JSON.stringify(OPERATION_RIGHTS[operation.operationId as string]))
      .map((operation) => operation.operationId);
    expect(wrong).toEqual([]);
  });

  it("names only rights the contract declares", () => {
    const declared = new Set(CONTRACT.components.schemas.Right.enum);
    const unknown = everyOperation
      .flatMap((operation) => [operation["x-rights"] ?? []].flat() as string[])
      .filter((right) => !declared.has(right));
    expect(unknown).toEqual([]);
  });
});

// AN OWN-SCOPED JOURNEY VERB IS ASKED BY THE JOURNEY'S KEY (K4b-G1): the acquisition it acts on, by
// which the requesters are found, is read off that key — never left empty, which no account owns.
describe("the subject of a journey verb", () => {
  it("is the title its journey key names, a closed tunnel's included", () => {
    const none = new URLSearchParams();

    expect(subjectOf({ journeyId: journeyIdOf("Silo|S03E07") }, none)).toBe("Silo");
    expect(subjectOf({ journeyId: journeyIdOf(closedKey("Silo|S03E07")) }, none)).toBe("Silo");
    expect(subjectOf({ journeyId: journeyIdOf("Furious") }, none)).toBe("Furious");
  });
});
