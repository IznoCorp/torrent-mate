// The contract and the layer close the cross-seed's gaps (K6-G2, G5, G6, G7, G10, G11).
//
// Each is held two ways: the CONTRACT says it, and the LAYER answers it the way the
// interface will read it from the server.
import { beforeEach, describe, expect, it } from "vitest";
import contract from "../../../../contract/openapi.json";
import fr from "../i18n/fr.json";
import { crossSeedDials, crossSeedState } from "./cross-seed-state";
import { routes } from "./handlers";
import { resolve, settled } from "./router";
import { resetMockState } from "./state";
import { trackersState } from "./trackers-state";

type Answer = { status: number; payload: any };

const CONTRACT = contract as any;
const SCHEMAS = CONTRACT.components.schemas;

// The seeded origin whose `draupnirr.xyz` and `v3x.club` pairs run.
const RUNNING = "66e23ab395c438b7db4f7c855bd451d8bb1f0046";
// The seeded origin with two pairs to search and one cut, excluded.
const REFUSED = "8d51568b1a4f46e1fb7e7b535b52a5203312fc28";

/** Every refusal code each of the five operations names (DESIGN § 2.7, § 2.8). */
const CODES: Record<string, string[]> = {
  readMediaCrossSeed: ["download.client_unavailable"],
  cutCrossSeed: ["download.not_found", "cross_seed.not_running", "download.client_unavailable"],
  searchCrossSeed: [
    "download.not_found", "cross_seed.duplicate", "cross_seed.engine_off", "cross_seed.not_searchable",
    "download.client_unavailable",
  ],
  writeCrossSeedExclusion: ["download.not_found", "download.client_unavailable"],
  undoCrossSeedExclusion: ["download.not_found", "download.client_unavailable"],
};

/** The status each code is answered with; a `cross_seed.*` one is a 409. */
const STATUS: Record<string, string> = { "download.not_found": "404", "download.client_unavailable": "503" };

/**
 * One operation of the contract, by its identifier.
 *
 * @param operationId The identifier.
 * @returns The operation.
 */
function operation(operationId: string): any {
  return Object.values(CONTRACT.paths as Record<string, Record<string, any>>)
    .flatMap((methods) => Object.values(methods)).find((one) => one.operationId === operationId);
}

/**
 * Calls one operation as the interface would.
 *
 * @param method The method.
 * @param path The path, its identifiers already encoded.
 * @param body The request body, if any.
 * @returns The answer.
 */
function call(method: string, path: string, body?: unknown): Answer {
  const found = resolve(routes(), method, path);
  if (found === null) throw new Error(`no route ${method} ${path}`);
  const answer = found.route.handle({ path, parameters: found.parameters, query: new URLSearchParams(), body });
  return settled(200, answer as never) as Answer;
}

const cut = (hash: string, tracker: string) => call("POST", `/torrents/${hash}/cross-seed/${tracker}/cut`);
const search = (hash: string, tracker: string | null) =>
  call("POST", `/torrents/${hash}/cross-seed/search`, { tracker });
const exclude = (hash: string) => call("PUT", `/torrents/${hash}/cross-seed/exclusions`, { tracker: null });
const include = (hash: string) => call("DELETE", `/torrents/${hash}/cross-seed/exclusions`, { tracker: null });

/** The refusal an answer carries, as its status and code. */
const refusal = (answer: Answer) => [answer.status, answer.payload.code];

beforeEach(() => resetMockState());

describe("the five operations name their refusals (K6-G2)", () => {
  it.each(Object.entries(CODES))("%s names each of its codes, declared and worded", (operationId, codes) => {
    const { description, responses } = operation(operationId);
    const words = fr.refusals as unknown as Record<string, Record<string, string>>;
    for (const code of codes) {
      expect(description).toContain(`\`${code}\``);
      expect(SCHEMAS.RefusalCode.enum).toContain(code);
      const [subject, reason] = code.split(".");
      expect(typeof words[subject]?.[reason], code).toBe("string");
      expect(Object.keys(responses), code).toContain(STATUS[code] ?? "409");
    }
  });
});

describe("what the contract says (K6-G5, G6, G7, G10, G11)", () => {
  it("gives a stop three causes, one of them outside the application", () => {
    expect(SCHEMAS.CrossSeedPair.properties.stopCause.oneOf[0].enum).toEqual(["switch", "removed", "gone"]);
  });

  it("says an obligation closed here covers a cut and a switch", () => {
    const said = SCHEMAS.Obligation.properties.releasedBy.description;
    expect(said).toContain("cutCrossSeed");
    expect(said).toContain("stopRunningCrossSeeds");
  });

  it("lets a medium's origin be on no tracker", () => {
    expect(SCHEMAS.MediaCrossSeedOrigin.properties.tracker.type).toEqual(["string", "null"]);
  });

  it("says when a queued search starts", () => {
    const answered = operation("searchCrossSeed").responses["202"].content["application/json"].schema;
    expect(answered.properties.startsAt.description).toContain("null when it may start now");
    expect(answered.properties.startsAt.description).toContain("quota opens again");
  });

  it("raises the cross-seed's push on a pair entering a failure", () => {
    const line = (SCHEMAS.NotificationType.description as string).split("\n")
      .find((one) => one.startsWith("- `crossseed.failed`"))!;
    expect(line).toContain("raised by `CrossSeedSearched`");
    expect(line).toContain("CrossSeedRejected");
  });
});

describe("the layer answers the new codes", () => {
  it("refuses a cut of a pair that does not run", () => {
    expect(refusal(cut(REFUSED, "v3x.club"))).toEqual([409, "cross_seed.not_running"]);
    expect(refusal(cut(RUNNING, "nowhere"))).toEqual([409, "cross_seed.not_running"]);
  });

  it("knows no origin the client no longer holds", () => {
    trackersState().downloads = trackersState().downloads.filter((entry) => entry.infoHash !== RUNNING);
    for (const answer of [
      cut(RUNNING, "v3x.club"), search(RUNNING, null), exclude(RUNNING), include(RUNNING),
    ]) expect(refusal(answer)).toEqual([404, "download.not_found"]);
  });

  it("answers 503 while the client is away, the sheet's read included", () => {
    trackersState().clientAvailable = false;
    for (const answer of [
      cut(RUNNING, "v3x.club"), search(RUNNING, null), exclude(RUNNING), include(RUNNING),
      call("GET", "/media/tmdb/296756/cross-seed"),
    ]) expect(refusal(answer)).toEqual([503, "download.client_unavailable"]);
  });

  it("refuses a hand search while the engine is off", () => {
    crossSeedDials.poseCrossSeedEngineOff();
    expect(refusal(search(REFUSED, "v3x.club"))).toEqual([409, "cross_seed.engine_off"]);
  });

  it("refuses a pair already asked as a duplicate, by name and by the whole origin", () => {
    expect(search(REFUSED, null).status).toBe(200);
    expect(refusal(search(REFUSED, "v3x.club"))).toEqual([409, "cross_seed.duplicate"]);
    expect(refusal(search(REFUSED, null))).toEqual([409, "cross_seed.duplicate"]);
  });

  it("refuses a search on a tracker nothing holds 400 request.invalid, engine off or not", () => {
    expect(refusal(search(REFUSED, "nowhere.example"))).toEqual([400, "request.invalid"]);
    crossSeedDials.poseCrossSeedEngineOff();
    expect(refusal(search(REFUSED, "nowhere.example"))).toEqual([400, "request.invalid"]);
  });

  it("refuses an excluded or a running pair as not searchable", () => {
    expect(refusal(search(REFUSED, "draupnirr.xyz"))).toEqual([409, "cross_seed.not_searchable"]);
    expect(refusal(search(RUNNING, "v3x.club"))).toEqual([409, "cross_seed.not_searchable"]);
  });

  it("closes a cut's obligation as removed here", () => {
    const entry = crossSeedState().torrents[RUNNING].pairs.find((one) => one.tracker === "draupnirr.xyz")!.entryHash;
    cut(RUNNING, "draupnirr.xyz");
    const owed = trackersState().obligations.filter((one) => one.infoHash === entry);
    expect(owed.length).toBeGreaterThan(0);
    for (const one of owed) expect(one.releasedBy).toBe("removedHere");
  });

  it.each(["adopted", "entryShared"] as const)("cuts an %s pair, its torrent and its obligation left", (kept) => {
    const pair = crossSeedState().torrents[RUNNING].pairs.find((one) => one.tracker === "draupnirr.xyz")!;
    const entry = pair.entryHash;
    pair[kept] = true;

    expect(cut(RUNNING, "draupnirr.xyz").payload).toMatchObject({ removed: [], released: [] });

    expect(trackersState().downloads.some((one) => one.infoHash === entry)).toBe(true);
    expect(trackersState().obligations.some((one) => one.infoHash === entry && one.releasedAt === null)).toBe(true);
    expect(pair).toMatchObject({ state: "stopped", adopted: false, entryShared: false });
  });

  it("holds one pair stopped outside the application, excluded as a cut is (O-1 A)", () => {
    const gone = Object.values(crossSeedState().torrents).flatMap((torrent) => torrent.pairs)
      .filter((pair) => (pair.stopCause as string) === "gone");
    expect(gone).toHaveLength(1);
    expect(gone[0]).toMatchObject({ state: "stopped", excluded: true, entryHash: null });
    expect(typeof gone[0].stoppedAt).toBe("number");
  });

  it("gives an origin on no tracker its pairs, on its row and on the sheet (O-2 A)", () => {
    trackersState().downloads.find((entry) => entry.infoHash === RUNNING)!.tracker = null;
    const row = call("GET", "/acquisition/downloads").payload.downloads.find((one: any) => one.infoHash === RUNNING);
    expect(row.crossSeed.pairs.length).toBeGreaterThan(0);
    const [origin] = call("GET", "/media/tmdb/296756/cross-seed").payload.torrents;
    expect(origin).toMatchObject({ infoHash: RUNNING, tracker: null });
  });
});

describe("an exclusion on a tracker with no pair, answered as the server does", () => {
  const written = (tracker: string) => call("PUT", `/torrents/${RUNNING}/cross-seed/exclusions`, { tracker });

  it("refuses a tracker nothing names 400 request.invalid", () => {
    expect(refusal(written("nowhere.example"))).toEqual([400, "request.invalid"]);
  });

  it("takes a configured tracker the torrent has no pair on", () => {
    const own = trackersState().downloads.find((entry) => entry.infoHash === RUNNING)!.tracker!;

    expect(written(own)).toMatchObject({ status: 200, payload: { tracker: own, excluded: true } });
  });

  it("lifts nothing, and refuses nothing, on a tracker nothing names", () => {
    const lifted = call("DELETE", `/torrents/${RUNNING}/cross-seed/exclusions`, { tracker: "nowhere.example" });

    expect(lifted).toMatchObject({ status: 200, payload: { excluded: false } });
  });
});
