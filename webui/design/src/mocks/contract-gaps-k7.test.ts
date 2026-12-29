// The contract and the layer answer the publication: the sheet, its eight
// refusals, the engine off, and a publication pending, listed or left without an
// answer (K7-G1 to G6, G11, G12). And the DRAFT beside it: kept, no longer
// found, published on the site or deleted (K7-G13 to G18).
//
// Each is held two ways: the CONTRACT says it, and the LAYER answers it the way
// the interface will read it from the server.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import contract from "../../../../contract/openapi.json";
import fr from "../i18n/fr.json";
import en from "../i18n/en.json";
import { crossSeedDials, crossSeedState, trackerCrossSeed } from "./cross-seed-state";
import { SEARCH_MILLISECONDS } from "./handlers/cross-seed";
import { publicationDials, publishedHash } from "./publication-state";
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
const upload = (sheet: string = readSheet().payload.digest) => call("POST", UPLOAD, { sheet, act: "publication" });
const search = () => call("POST", `/torrents/${UPLOADABLE}/cross-seed/search`, { tracker: TRACKER });
const saveDraft = () => call("POST", UPLOAD, { sheet: readSheet().payload.digest, act: "draft" });
const discard = () => call("DELETE", `${UPLOAD}/draft`);
const settle = (published: boolean) => call("PUT", `${UPLOAD}/outcome`, { published });
const pair = () => crossSeedState().torrents[UPLOADABLE].pairs.find((one) => one.tracker === TRACKER)!;
const refusal = (answer: Answer) => [answer.status, answer.payload.code];
const entriesOnTracker = () => trackersState().downloads.filter((one) => one.tracker === TRACKER && one.provenance === "published");
const builtEntry = () => trackersState().downloads.find((one) => one.infoHash === publishedHash(UPLOADABLE, TRACKER));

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
    expect(operation("uploadCrossSeed").requestBody.content["application/json"].schema.required).toEqual(["sheet", "act"]);
    expect(operation("settleCrossSeedUpload")["x-rights"]).toBe("trackers.upload");
  });

  it("says a search runs first, and that a match found is used instead", () => {
    const said = operation("uploadCrossSeed").description as string;
    expect(said).toContain("A SEARCH RUNS FIRST");
    expect(said).toContain("`via: search`, and nothing is published");
  });

  it("gives every upload issue a sentence in both languages", () => {
    const issues = SCHEMAS.UploadIssue.enum as string[];
    expect(issues).toHaveLength(22);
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
    expect(refusal(call("POST", UPLOAD, { act: "publication" }))).toEqual([409, "cross_seed.sheet_changed"]);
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
    expect(refusal(call("POST", UPLOAD, { sheet: "x", act: "publication" }))).toEqual([404, "download.not_found"]);
    trackersState().clientAvailable = false;
    expect(refusal(call("POST", UPLOAD, { sheet: "x", act: "publication" })))
      .toEqual([503, "download.client_unavailable"]);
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
    // NOT KNOWN TAKEN: its entry is the cross-seed it is, never « publié par vous » (K7 DESIGN § 2.10).
    expect(builtEntry()?.provenance).toBe("crossSeed");
  });

  it("refused by TorrentMate says why, and nothing is published", () => {
    crossSeedDials.poseUploadOutcome(UPLOADABLE, TRACKER, "creation_failed");
    upload();
    vi.advanceTimersByTime(SEARCH_MILLISECONDS);

    expect(pair()).toMatchObject({ state: "error", reason: "creation_failed", publication: null });
    expect(pair().uploadIssue).not.toBeNull();
  });

  it("refused, then found by a search: found, no longer an upload's", () => {
    crossSeedDials.poseUploadOutcome(UPLOADABLE, TRACKER, "publish_failed");
    upload();
    vi.advanceTimersByTime(SEARCH_MILLISECONDS);
    expect(pair()).toMatchObject({ state: "error", via: "upload" });

    expect(search().status).toBe(200);
    vi.advanceTimersByTime(SEARCH_MILLISECONDS);

    expect(pair()).toMatchObject({
      state: "active", via: "search", reason: null, trackerReason: null, uploadIssue: null, publication: null,
    });
  });

  it("refused, then searched in vain: no match, nothing of the refusal left", () => {
    crossSeedDials.poseUploadOutcome(UPLOADABLE, TRACKER, "publish_failed");
    upload();
    vi.advanceTimersByTime(SEARCH_MILLISECONDS);
    // A pair that never matched anything: what the seed's « sans correspondance » pairs search as.
    crossSeedDials.poseCrossSeedPair(UPLOADABLE, TRACKER, { state: "noMatch" });

    expect(search().status).toBe(200);
    vi.advanceTimersByTime(SEARCH_MILLISECONDS);

    expect(pair()).toMatchObject({ state: "noMatch", via: null, trackerReason: null, uploadIssue: null });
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
    expect(builtEntry()).toBeUndefined();
    expect(upload().status).toBe(200);
  });
});

/** Every refusal a draft's gestures add, the operation that names it, and its status. */
const DRAFT_CODES: [string, string, string][] = [
  ["uploadCrossSeed", "cross_seed.draft_exists", "409"],
  ["discardCrossSeedDraft", "download.not_found", "404"],
  ["discardCrossSeedDraft", "cross_seed.no_draft", "409"],
  ["discardCrossSeedDraft", "cross_seed.draft_missing", "409"],
  ["discardCrossSeedDraft", "cross_seed.duplicate", "409"],
  ["discardCrossSeedDraft", "cross_seed.tracker_unavailable", "503"],
  ["discardCrossSeedDraft", "download.client_unavailable", "503"],
];

const NO_DRAFTS = "draupnirr.xyz";
const draftEntries = () => trackersState().downloads.filter((one) => one.provenance === "draft");

/** Saves a draft and lets the engine keep it. */
function kept(): void {
  expect(saveDraft().status).toBe(200);
  vi.advanceTimersByTime(SEARCH_MILLISECONDS);
}

describe("what the contract says of a draft (K7-G13 to G18)", () => {
  it.each(DRAFT_CODES)("%s names %s, declared and worded in both languages", (operationId, code, status) => {
    const { description, responses } = operation(operationId);
    expect(description).toContain(`\`${code}\``);
    expect(SCHEMAS.RefusalCode.enum).toContain(code);
    expect(Object.keys(responses)).toContain(status);
    const [subject, reason] = code.split(".");
    for (const words of [fr.refusals, en.refusals] as unknown as Record<string, Record<string, string>>[]) {
      expect(typeof words[subject]?.[reason], code).toBe("string");
    }
  });

  it("asks the act with no default, says whether drafts are kept, and deletes one under trackers.upload", () => {
    const body = operation("uploadCrossSeed").requestBody.content["application/json"].schema;
    expect(body.properties.act.enum).toEqual(["publication", "draft"]);
    expect(body.properties.act.default).toBeUndefined();
    expect(SCHEMAS.PublicationSheet.required).toEqual(expect.arrayContaining(["drafts", "draftIssues"]));
    expect(operation("discardCrossSeedDraft")["x-rights"]).toBe("trackers.upload");
  });

  it("describes a draft on the pair and on its entry", () => {
    const publication = SCHEMAS.CrossSeedPublication;
    expect(publication.properties.status.enum).toEqual(["pending", "listed", "unanswered", "draft", "draft_missing"]);
    expect(publication.required).toEqual(["status", "sentAt", "draftAt", "draftUrl", "discardable", "correctedSince"]);
    expect(publication.properties.sentAt.type).toContain("null");
    expect(SCHEMAS.Download.properties.provenance.enum).toContain("draft");
    expect(SCHEMAS.UploadIssue.enum).toEqual(expect.arrayContaining(["drafts_full", "draft_there"]));
  });
});

describe("the layer says which tracker keeps drafts (K7-G14)", () => {
  it("one keeps them, another does not", () => {
    expect(readSheet().payload).toMatchObject({ drafts: true, draftIssues: [] });
    expect(call("GET", `/torrents/${UPLOADABLE}/cross-seed/${NO_DRAFTS}/upload`).payload.drafts).toBe(false);
  });

  it("a missing language stops a publication and no draft; an archive stops both", () => {
    crossSeedDials.poseSheetIssues(UPLOADABLE, TRACKER, ["category_unknown", "language_unknown", "quality_unknown"]);
    expect(readSheet().payload.draftIssues).toEqual([]);

    crossSeedDials.poseSheetIssues(UPLOADABLE, TRACKER, ["language_unknown", "archive_files"]);
    expect(readSheet().payload.draftIssues).toEqual(["archive_files"]);
  });

  it("a name without its audio codec stops a publication and no draft, its quality kept", () => {
    crossSeedDials.poseSheetIssues(UPLOADABLE, TRACKER, ["audio_codec_unknown"]);
    const sheet = readSheet().payload;
    expect(sheet.issues).toEqual(["audio_codec_unknown"]);
    expect(sheet.draftIssues).toEqual([]);
    expect(sheet.quality).not.toBeNull();
  });
});

describe("how a draft ends in the layer", () => {
  it("refuses a request that does not say its act, and queues nothing", () => {
    expect(refusal(call("POST", UPLOAD, { sheet: readSheet().payload.digest }))).toEqual([400, "request.invalid"]);
    expect(crossSeedState().uploads).toEqual([]);
  });

  it("refuses a draft on a tracker that keeps none", () => {
    const path = `/torrents/${UPLOADABLE}/cross-seed/${NO_DRAFTS}/upload`;
    Object.assign(crossSeedState().torrents[UPLOADABLE].pairs.find((one) => one.tracker === NO_DRAFTS)!,
      { state: "noMatch", stoppedAt: null, stopCause: null });

    expect(refusal(call("POST", path, { sheet: call("GET", path).payload.digest, act: "draft" })))
      .toEqual([409, "cross_seed.not_uploadable"]);
  });

  it("kept: no match, a draft dated and linked, its torrent shared and marked, nothing counted", () => {
    const counted = () => trackerCrossSeed(TRACKER, trackersState().downloads);
    // The seed's pair is in error: once a draft is kept, it counts neither as a failure nor as running.
    const before = counted();
    kept();

    expect(pair()).toMatchObject({ state: "noMatch", reason: null, uploading: false, entryHash: null });
    expect(pair().publication).toMatchObject({ status: "draft", sentAt: null });
    expect(pair().publication!.draftAt).toEqual(expect.any(Number));
    expect(pair().publication!.draftUrl).toMatch(/^https:/);
    expect(draftEntries()).toHaveLength(1);
    expect(counted().active).toBe(before.active);
    expect(counted().failed).toBeLessThanOrEqual(before.failed);
  });

  it("silent with the list unread: not found, never refused", () => {
    crossSeedDials.poseUploadOutcome(UPLOADABLE, TRACKER, "unanswered");
    kept();

    expect(pair()).toMatchObject({ state: "noMatch", publication: { status: "draft_missing" } });
  });

  it("refused by the tracker: its words, no draft and no entry", () => {
    crossSeedDials.poseUploadOutcome(UPLOADABLE, TRACKER, "publish_failed");
    kept();

    expect(pair()).toMatchObject({ state: "error", reason: "publish_failed", publication: null });
    expect(draftEntries()).toHaveLength(0);
  });

  it.each(["draft", "draft_missing"] as const)("over a %s, neither act is queued, nor a search", (status) => {
    publicationDials.posePublication(UPLOADABLE, TRACKER, status);

    expect(refusal(upload())).toEqual([409, "cross_seed.draft_exists"]);
    expect(refusal(saveDraft())).toEqual([409, "cross_seed.draft_exists"]);
    expect(refusal(search())).toEqual([409, "cross_seed.not_searchable"]);
  });

  it.each(["draft", "draft_missing"] as const)("« published » from a %s: active, its entry yours", (status) => {
    publicationDials.posePublication(UPLOADABLE, TRACKER, status);

    expect(settle(true).status).toBe(200);

    expect(pair()).toMatchObject({ state: "active", via: "upload", publication: { status: "pending" } });
    expect(draftEntries()).toHaveLength(0);
    expect(entriesOnTracker()).toHaveLength(1);
  });

  it("« deleted » from a draft not found: its torrent gone, both acts possible again", () => {
    publicationDials.posePublication(UPLOADABLE, TRACKER, "draft_missing");

    expect(settle(false).status).toBe(200);

    expect(pair()).toMatchObject({ state: "noMatch", publication: null });
    expect(draftEntries()).toHaveLength(0);
    expect(saveDraft().status).toBe(200);
  });

  it("« deleted » from a draft still there is refused", () => {
    publicationDials.posePublication(UPLOADABLE, TRACKER, "draft");

    expect(refusal(settle(false))).toEqual([409, "cross_seed.not_uploadable"]);
    expect(draftEntries()).toHaveLength(1);
  });

  it("deleted from here: its torrent gone, both acts possible again, the engine off or not", () => {
    kept();
    crossSeedDials.poseCrossSeedEngineOff();

    expect(discard()).toMatchObject({ status: 200, payload: { tracker: TRACKER } });

    expect(pair()).toMatchObject({ state: "noMatch", publication: null });
    expect(draftEntries()).toHaveLength(0);
  });

  it("refuses to delete what is no draft, what is not found, and while the client is away", () => {
    expect(refusal(discard())).toEqual([409, "cross_seed.no_draft"]);

    publicationDials.posePublication(UPLOADABLE, TRACKER, "draft_missing");
    expect(refusal(discard())).toEqual([409, "cross_seed.draft_missing"]);
    expect(draftEntries()).toHaveLength(1);

    trackersState().clientAvailable = false;
    expect(refusal(discard())).toEqual([503, "download.client_unavailable"]);
  });

  it("deletes nothing while the tracker does not answer", () => {
    publicationDials.posePublication(UPLOADABLE, TRACKER, "draft");
    trackersState().trackers.find((one) => one.name === TRACKER)!.disabled = { by: "failure" } as never;

    expect(refusal(discard())).toEqual([503, "cross_seed.tracker_unavailable"]);
    expect(draftEntries()).toHaveLength(1);
  });
});
