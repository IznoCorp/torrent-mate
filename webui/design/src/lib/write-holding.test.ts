// Every write operation of the contract says whether a silent network may keep it.
//
// WHAT MAKES THIS NON-VACUOUS. The table is read against `contract/openapi.json` itself: a write
// operation added to the contract and left out of the table fails here, so a new destroying
// operation can never be held by default (product-intent § 1). Each case below falls without the
// line of `write-holding.ts` it names.
import { describe, expect, it } from "vitest";
import contract from "../../../../contract/openapi.json";
import fr from "../i18n/fr.json";
import { gestureOf, holdingOf, operationOf, WRITE_HOLDING } from "./write-holding";

const WRITE_METHODS = ["post", "put", "patch", "delete"];

type Operation = { operationId: string; method: string; template: string };

/** Every write operation the contract declares. */
const WRITES: Operation[] = Object.entries(
  (contract as unknown as { paths: Record<string, Record<string, { operationId?: string }>> }).paths,
).flatMap(([template, item]) =>
  Object.entries(item)
    .filter(([method]) => WRITE_METHODS.includes(method))
    .map(([method, operation]) => ({ operationId: operation.operationId as string, method: method.toUpperCase(), template })));

/** What one dotted key of `fr.json` holds. */
function said(key: string): unknown {
  return key.split(".").reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], fr);
}

/** A path for a template, every parameter filled. */
function filled(template: string): string {
  return `/api/v1${template.replace(/\{[^}]+\}/g, "x")}`;
}

describe("the table of held and never-held writes", () => {
  it("declares every write operation of the contract", () => {
    const missing = WRITES.filter((one) => !(one.operationId in WRITE_HOLDING)).map((one) => one.operationId);
    expect(missing).toEqual([]);
  });

  it("declares nothing the contract does not", () => {
    const known = new Set(WRITES.map((one) => one.operationId));
    expect(Object.keys(WRITE_HOLDING).filter((id) => !known.has(id))).toEqual([]);
  });

  it("gives each operation the method and the path the contract gives it", () => {
    const wrong = WRITES
      .filter((one) => WRITE_HOLDING[one.operationId] !== undefined)
      .filter((one) => WRITE_HOLDING[one.operationId].method !== one.method
        || WRITE_HOLDING[one.operationId].template !== one.template)
      .map((one) => one.operationId);
    expect(wrong).toEqual([]);
  });

  it("recognises every address of the contract as its own operation", () => {
    const confused = WRITES
      .filter((one) => operationOf(one.method, filled(one.template))?.id !== one.operationId)
      .map((one) => one.operationId);
    expect(confused).toEqual([]);
  });

  it("holds a session's end and an account's access cut, as the validated maquette draws them", () => {
    expect(holdingOf("DELETE", "/api/v1/auth/sessions/3")).toBe("held");
    expect(holdingOf("PUT", "/api/v1/accounts/a1/access", { signInAllowed: false })).toBe("held");
    expect(WRITE_HOLDING.revokeOwnSession.why).toMatch(/\S/);
    expect(WRITE_HOLDING.setAccountAccess.why).toMatch(/\S/);
  });

  it("argues every DELETE held, in the table", () => {
    const unargued = WRITES
      .filter((one) => one.method === "DELETE")
      .filter((one) => holdingOf("DELETE", filled(one.template)) === "held")
      .filter((one) => !WRITE_HOLDING[one.operationId].why)
      .map((one) => one.operationId);
    expect(unargued).toEqual([]);
  });

  // THE ONE OPERATION WITH NO GESTURE STRING: no gesture of the interface sends a kill, so no `fr.json`
  // string names it. A kill dropped at a boot would be named by its address, which the notice already does
  // when no gesture is known. Adding a gesture that sends it removes it from this list.
  const WITHOUT_GESTURE = ["killPipeline"];

  it("names the gesture of every never-held operation `send()` carries, in a string that exists", () => {
    const unnamed = Object.entries(WRITE_HOLDING)
      .filter(([, one]) => one.holding !== "held" && one.door !== true)
      .filter(([id]) => !WITHOUT_GESTURE.includes(id))
      // A gesture named by what the write carries is read over each body it can carry.
      .filter(([, one]) => [{}, { KEY: "" }, { KEY: "value" }].some((body) => {
        const key = typeof one.gesture === "function" ? one.gesture(body) : one.gesture;
        return typeof said(key ?? "") !== "string";
      }))
      .map(([id]) => id);
    expect(unnamed).toEqual([]);
  });

  it("gives no gesture to the operations listed as without one, and only to them", () => {
    const gestureless = Object.entries(WRITE_HOLDING)
      .filter(([, one]) => one.holding !== "held" && one.door !== true && one.gesture === undefined)
      .map(([id]) => id);
    expect(gestureless).toEqual(WITHOUT_GESTURE);
  });

  it("names a secret's gesture by its value: replaced, or removed when empty", () => {
    const secrets = "/api/v1/config/secrets";
    expect(gestureOf("PUT", secrets, { TMDB_API_KEY: "abc" })).toBe("panels.secret.replace");
    expect(gestureOf("PUT", secrets, { TMDB_API_KEY: "" })).toBe("panels.secret.removeKey");
    expect(typeof said("panels.secret.replace")).toBe("string");
    expect(typeof said("panels.secret.removeKey")).toBe("string");
  });

  it("holds a secret's write never, and a pipeline kill never", () => {
    expect(holdingOf("PUT", "/api/v1/config/secrets", { TMDB_API_KEY: "abc" })).toBe("never");
    expect(holdingOf("POST", "/api/v1/pipeline/kill")).toBe("never");
    // The pipeline's other levers keep waiting for the network, as before.
    for (const lever of ["pause", "resume", "run", "watcher"]) {
      expect(holdingOf("POST", `/api/v1/pipeline/${lever}`, {})).toBe("held");
    }
    expect(holdingOf("POST", "/api/v1/config/restart-web", {})).toBe("held");
  });

  it.each([
    ["DELETE", "/api/v1/library/items", "deleteLibraryItems"],
    ["DELETE", "/api/v1/acquisition/downloads/abc", "removeDownload"],
    ["DELETE", "/api/v1/staging/media/m1", "deleteStagedMedia"],
    ["POST", "/api/v1/staging/media/m1/discard", "discardStagedMedia"],
    ["POST", "/api/v1/acquisition/journeys/j1/abandon", "abandonJourney"],
    ["DELETE", "/api/v1/roles/r1", "deleteRole"],
  ])("never holds the destroying gesture %s %s (%s)", (method, path, operationId) => {
    expect(operationOf(method, path)?.id).toBe(operationId);
    expect(holdingOf(method, path, {})).toBe("never");
    expect(typeof said(gestureOf(method, path) ?? "")).toBe("string");
  });

  it("holds a real maintenance run never, and its blank run as before", () => {
    const run = "/api/v1/maintenance/actions/library-retire-ghost-items/run";
    expect(holdingOf("POST", run, { dryRun: false })).toBe("never");
    expect(holdingOf("POST", run, undefined)).toBe("never");
    expect(holdingOf("POST", run, { dryRun: true })).toBe("held");
  });

  // ONE CASE PER OPERATION, BY NAME: removing any of them from the table fails by its id.
  it.each([
    "deleteLibraryItems",
    "removeDownload",
    "deleteStagedMedia",
    "discardStagedMedia",
    "abandonJourney",
    "deleteRole",
    "cutCrossSeed",
    "uploadCrossSeed",
    "settleCrossSeedUpload",
    "discardCrossSeedDraft",
    "updateSecrets",
    "killPipeline",
  ])("declares %s never held", (operationId) => {
    expect(WRITE_HOLDING[operationId]?.holding).toBe("never");
  });

  it("holds the publication's three gestures never, at their addresses", () => {
    const upload = "/api/v1/torrents/h/cross-seed/t/upload";
    expect(holdingOf("POST", upload, {})).toBe("never");
    expect(holdingOf("PUT", `${upload}/outcome`, {})).toBe("never");
    expect(holdingOf("DELETE", `${upload}/draft`)).toBe("never");
  });

  it("holds a cross-seed cut never, and an exclusion of a whole title; an exclusion of one tracker as before", () => {
    const exclusions = "/api/v1/torrents/h/cross-seed/exclusions";
    expect(holdingOf("POST", "/api/v1/torrents/h/cross-seed/t/cut")).toBe("never");
    expect(holdingOf("PUT", exclusions, { tracker: null })).toBe("never");
    expect(holdingOf("PUT", exclusions, {})).toBe("never");
    expect(holdingOf("PUT", exclusions, { tracker: "draupnirr.xyz" })).toBe("held");
  });

  it("keeps the unfollow held, as before, and says what it removes", () => {
    expect(holdingOf("DELETE", "/api/v1/acquisition/followed/tmdb%3A1")).toBe("held");
    expect(WRITE_HOLDING.deleteFollow.why).toMatch(/restoreFollow/);
  });

  it("keeps an ordinary write held, a query string and an encoded segment notwithstanding", () => {
    expect(holdingOf("PUT", "/api/v1/config/files/acquisition.json5?x=1", {})).toBe("held");
    expect(holdingOf("POST", "/api/v1/roles", {})).toBe("held");
  });

  it("never holds an address no operation names", () => {
    expect(holdingOf("DELETE", "/api/v1/nothing/here")).toBe("never");
    expect(holdingOf("POST", "/elsewhere")).toBe("never");
  });
});
