// The contract and the layer answer the publication: the sheet, its eight
// refusals, the engine off, and a publication pending, listed or left without an
// answer (K7-G1 to G6, G11, G12).
//
// Each is held two ways: the CONTRACT says it, and the LAYER answers it the way
// the interface will read it from the server.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import contract from "../../../../contract/openapi.json";
import fr from "../i18n/fr.json";
import en from "../i18n/en.json";
import { crossSeedDials, crossSeedState } from "./cross-seed-state";
import { SEARCH_MILLISECONDS } from "./handlers/cross-seed";
import { publicationDials } from "./publication-state";
import { routes } from "./handlers";
import { resolve, settled } from "./router";
import { resetMockState } from "./state";
import { trackersState } from "./trackers-state";

type Answer = { status: number; payload: any };

const CONTRACT = contract as any;
const SCHEMAS = CONTRACT.components.schemas;

// The seeded origin, complete and seeding, whose `v3x.club` pair has no match.
const UPLOADABLE = "e5c6f4e9bc5d619c15aa476ec0e278f2267bf0bb";
const TRACKER = "v3x.club";

/** Every refusal `uploadCrossSeed` names (K7 DESIGN § 2.11), and its status. */
const CODES: [string, string][] = [
  ["download.not_found", "404"],
  ["cross_seed.duplicate", "409"],
  ["cross_seed.engine_off", "409"],
  ["cross_seed.not_uploadable", "409"],
  ["cross_seed.already_published", "409"],
  ["cross_seed.unanswered", "409"],
  ["cross_seed.sheet_changed", "409"],
  ["download.client_unavailable", "503"],
];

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

const UPLOAD = `/torrents/${UPLOADABLE}/cross-seed/${TRACKER}/upload`;
const readSheet = () => call("GET", UPLOAD);
const upload = (sheet: string = readSheet().payload.digest) => call("POST", UPLOAD, { sheet });
const search = () => call("POST", `/torrents/${UPLOADABLE}/cross-seed/search`, { tracker: TRACKER });
const settle = (published: boolean) => call("PUT", `${UPLOAD}/outcome`, { published });
const pair = () => crossSeedState().torrents[UPLOADABLE].pairs.find((one) => one.tracker === TRACKER)!;
const refusal = (answer: Answer) => [answer.status, answer.payload.code];
const entriesOnTracker = () => trackersState().downloads.filter((one) => one.tracker === TRACKER && one.provenance === "published");

beforeEach(() => {
  resetMockState();
  vi.useFakeTimers();
});
afterEach(() => vi.useRealTimers());

describe("uploadCrossSeed names its refusals (K7-G1)", () => {
  it.each(CODES)("%s is named, declared and worded in both languages", (code, status) => {
    const { description, responses } = operation("uploadCrossSeed");
    expect(description).toContain(`\`${code}\``);
    expect(SCHEMAS.RefusalCode.enum).toContain(code);
    expect(Object.keys(responses)).toContain(status);
    const [subject, reason] = code.split(".");
    for (const words of [fr.refusals, en.refusals] as unknown as Record<string, Record<string, string>>[]) {
      expect(typeof words[subject]?.[reason], code).toBe("string");
    }
  });
});

describe("what the contract says of a publication (K7-G2 to G6, G11, G12)", () => {
  it("answers the sheet under trackers.upload, and takes its digest back", () => {
    expect(operation("readCrossSeedUpload")["x-rights"]).toBe("trackers.upload");
    expect(operation("uploadCrossSeed").requestBody.content["application/json"].schema.required).toEqual(["sheet"]);
    expect(operation("settleCrossSeedUpload")["x-rights"]).toBe("trackers.upload");
  });

  it("says a search runs first, and that a match found is used instead", () => {
    const said = operation("uploadCrossSeed").description as string;
    expect(said).toContain("A SEARCH RUNS FIRST");
    expect(said).toContain("`via: search`, and nothing is published");
  });

  it("gives every upload issue a sentence in both languages", () => {
    const issues = SCHEMAS.UploadIssue.enum as string[];
    expect(issues).toHaveLength(17);
    for (const words of [fr.screens.crossSeed, en.screens.crossSeed] as unknown as { issues: Record<string, string> }[]) {
      expect(Object.keys(words.issues).sort()).toEqual([...issues].sort());
    }
  });

  it("raises the push on a publication's rejection too", () => {
    const line = (SCHEMAS.NotificationType.description as string).split("\n")
      .find((one) => one.startsWith("- `crossseed.failed`"))!;
    expect(line).toContain("by `CrossSeedRejected` with `creation_failed` or `publish_failed`");
  });
});

describe("the layer answers the sheet", () => {
  it("everything that would be sent, with a digest and no issue", () => {
    const { status, payload } = readSheet();

    expect(status).toBe(200);
    for (const field of SCHEMAS.PublicationSheet.required) expect(payload).toHaveProperty(field);
    expect(payload.issues).toEqual([]);
    expect(payload.files.length).toBeGreaterThan(0);
    expect(payload.totalSize).toBe(payload.files.reduce((sum: number, file: { size: number }) => sum + file.size, 0));
    expect(payload.digest).toBe(readSheet().payload.digest);
  });

  it("its issues, which change the digest", () => {
    const before = readSheet().payload.digest;
    crossSeedDials.poseSheetIssues(UPLOADABLE, TRACKER, ["language_unknown"]);

    const { payload } = readSheet();

    expect(payload.issues).toEqual(["language_unknown"]);
    expect(payload.language).toBeNull();
    expect(payload.digest).not.toBe(before);
  });

  it("an unknown origin and a client away", () => {
    expect(refusal(call("GET", `/torrents/${"0".repeat(40)}/cross-seed/${TRACKER}/upload`)))
      .toEqual([404, "download.not_found"]);
    trackersState().clientAvailable = false;
    expect(refusal(readSheet())).toEqual([503, "download.client_unavailable"]);
  });
});

describe("the layer refuses an upload by its code", () => {
  it("sheet_changed on another digest, nothing queued", () => {
    expect(refusal(upload("another"))).toEqual([409, "cross_seed.sheet_changed"]);
    expect(refusal(call("POST", UPLOAD))).toEqual([409, "cross_seed.sheet_changed"]);
    expect(crossSeedState().uploads).toEqual([]);
  });

  it("engine_off, duplicate, not_uploadable", () => {
    crossSeedDials.poseCrossSeedEngineOff();
    expect(refusal(upload())).toEqual([409, "cross_seed.engine_off"]);

    resetMockState();
    expect(upload().status).toBe(200);
    expect(refusal(upload())).toEqual([409, "cross_seed.duplicate"]);

    resetMockState();
    crossSeedDials.poseUploadsOff(TRACKER);
    expect(refusal(upload())).toEqual([409, "cross_seed.not_uploadable"]);
  });

  it("already_published and unanswered", () => {
    publicationDials.posePublication(UPLOADABLE, TRACKER, "pending");
    expect(refusal(upload())).toEqual([409, "cross_seed.already_published"]);

    resetMockState();
    publicationDials.posePublication(UPLOADABLE, TRACKER, "unanswered");
    expect(refusal(upload())).toEqual([409, "cross_seed.unanswered"]);
  });

  it("download.not_found and download.client_unavailable", () => {
    trackersState().downloads = trackersState().downloads.filter((one) => one.infoHash !== UPLOADABLE);
    expect(refusal(call("POST", UPLOAD, { sheet: "x" }))).toEqual([404, "download.not_found"]);
    trackersState().clientAvailable = false;
    expect(refusal(call("POST", UPLOAD, { sheet: "x" }))).toEqual([503, "download.client_unavailable"]);
  });
});

describe("how a publication ends in the layer", () => {
  it("taken by default: active, via upload, waiting for the tracker", () => {
    upload();
    vi.advanceTimersByTime(SEARCH_MILLISECONDS);

    expect(pair()).toMatchObject({ state: "active", via: "upload", publication: { status: "pending" } });
  });

  it("listed, as a named scenario", () => {
    publicationDials.posePublication(UPLOADABLE, TRACKER, "listed");

    expect(pair()).toMatchObject({ state: "active", publication: { status: "listed" } });
    expect(entriesOnTracker()).toHaveLength(1);
  });

  it("left without an answer: in error, unanswered, its torrent still sharing", () => {
    crossSeedDials.poseUploadOutcome(UPLOADABLE, TRACKER, "unanswered");
    upload();
    vi.advanceTimersByTime(SEARCH_MILLISECONDS);

    expect(pair()).toMatchObject({
      state: "error", reason: "publish_failed", trackerReason: null, publication: { status: "unanswered" },
    });
    expect(entriesOnTracker()).toHaveLength(1);
  });

  it("refused by TorrentMate says why, and nothing is published", () => {
    crossSeedDials.poseUploadOutcome(UPLOADABLE, TRACKER, "creation_failed");
    upload();
    vi.advanceTimersByTime(SEARCH_MILLISECONDS);

    expect(pair()).toMatchObject({ state: "error", reason: "creation_failed", publication: null });
    expect(pair().uploadIssue).not.toBeNull();
  });

  it("found by a search: finished as listed, with nothing asked of the person (K7 DESIGN § 2.9)", () => {
    publicationDials.posePublication(UPLOADABLE, TRACKER, "unanswered");

    expect(search().status).toBe(200);
    vi.advanceTimersByTime(SEARCH_MILLISECONDS);

    expect(pair()).toMatchObject({
      state: "active", via: "upload", reason: null, searching: false, publication: { status: "listed" },
    });
  });

  it("not found by a search: left unanswered, as it was", () => {
    publicationDials.posePublication(UPLOADABLE, TRACKER, "unanswered");
    // The layer's search finds nothing on a pair with no match.
    pair().state = "noMatch";

    expect(search().status).toBe(200);
    vi.advanceTimersByTime(SEARCH_MILLISECONDS);

    expect(pair()).toMatchObject({ reason: "publish_failed", searching: false, publication: { status: "unanswered" } });
  });

  it("settled « there »: active, waiting, not asked twice", () => {
    publicationDials.posePublication(UPLOADABLE, TRACKER, "unanswered");

    expect(settle(true)).toMatchObject({ status: 200, payload: { tracker: TRACKER, published: true } });
    expect(pair()).toMatchObject({ state: "active", via: "upload", reason: null, publication: { status: "pending" } });
    expect(refusal(settle(true))).toEqual([409, "cross_seed.not_uploadable"]);
  });

  it("settled « not there »: its torrent gone, the act possible again", () => {
    publicationDials.posePublication(UPLOADABLE, TRACKER, "unanswered");

    expect(settle(false).status).toBe(200);

    expect(pair()).toMatchObject({ state: "error", reason: "publish_failed", publication: null, entryHash: null });
    expect(entriesOnTracker()).toHaveLength(0);
    expect(upload().status).toBe(200);
  });
});
