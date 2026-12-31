// The layer answers the trackers' and the notifications' gaps as the contract closes them (K5-G1 to K5-G8).
//
// WHAT MAKES THIS NON-VACUOUS. Each correction is held two ways: the CONTRACT says it (the field is
// declared, required, and its enum is the engine's own), and the LAYER answers it the way the
// interface will read it — every download and every tracker, never the first one alone. A tracker
// the engine cannot read is UNKNOWN, `figures: null`, and the old flat fields are gone, so no page
// can keep reading a zero where it was told nothing.
import { beforeEach, describe, expect, it } from "vitest";
import contract from "../../../../contract/openapi.json";
import { routes } from "./handlers";
import { resolve, settled } from "./router";
import { resetMockState } from "./state";
import { trackerDials, trackersState } from "./trackers-state";

type Answer = { status: number; payload: any };

const CONTRACT = contract as any;
const SCHEMAS = CONTRACT.components.schemas;

/**
 * Calls one operation as the interface would.
 *
 * @param method The method.
 * @param path The path, its identifier already encoded.
 * @param body The request body, if any.
 * @returns The answer.
 */
function call(method: string, path: string, body?: unknown): Answer {
  const found = resolve(routes(), method, path);
  if (found === null) throw new Error(`no route ${method} ${path}`);
  const answer = found.route.handle({ path, parameters: found.parameters, query: new URLSearchParams(), body });
  return settled(200, answer as never) as Answer;
}

beforeEach(() => resetMockState());

describe("a download says why it is deferred (K5-G1)", () => {
  it("declares `deferral` required, its reason one of the three the engine defers on", () => {
    expect(SCHEMAS.Download.required).toContain("deferral");
    const reasons = SCHEMAS.DownloadDeferral.properties.reason.enum as string[];
    expect(reasons).toEqual(["ratio_below_threshold", "insufficient_space", "content_missing"]);
    // THE SAME TOKENS AS THE JOURNEY'S LADDER: the interface words one set of causes.
    for (const reason of reasons) expect(SCHEMAS.BlockReason.enum).toContain(reason);
    expect(SCHEMAS.DownloadDeferral.required.sort()).toEqual(["minimumRatio", "reason", "tracker"]);
  });

  it("serves a deferral on every entry: null, or a cause with its tracker's own floor", () => {
    const downloads = call("GET", "/acquisition/downloads").payload.downloads as any[];
    expect(downloads.length).toBeGreaterThan(1);
    for (const entry of downloads) expect(entry).toHaveProperty("deferral");
    const deferred = downloads.filter((entry) => entry.deferral !== null);
    expect(deferred.length).toBeGreaterThan(0);
    expect(downloads.some((entry) => entry.deferral === null)).toBe(true);
    for (const { deferral } of deferred) {
      expect(Object.keys(deferral).sort()).toEqual(["minimumRatio", "reason", "tracker"]);
      expect(SCHEMAS.DownloadDeferral.properties.reason.enum).toContain(deferral.reason);
      if (deferral.reason === "ratio_below_threshold") {
        expect(typeof deferral.tracker).toBe("string");
        expect(typeof deferral.minimumRatio).toBe("number");
      }
    }
  });
});

describe("a removal says what it did (K5-G2)", () => {
  const answerProps = () =>
    CONTRACT.paths["/acquisition/downloads/{infoHash}"].delete.responses["200"].content["application/json"].schema;

  it("declares the four lists, all required", () => {
    expect(Object.keys(answerProps().properties).sort())
      .toEqual(["filesKept", "filesKeptBecause", "releasedOn", "removed"]);
    expect(answerProps().required.sort()).toEqual(["filesKept", "filesKeptBecause", "releasedOn", "removed"]);
  });

  it("says why it kept the files: the library's for an entry filed there, none when nothing was kept", () => {
    const held = trackersState();
    const target = held.downloads[0]!;
    for (const o of held.obligations) if (o.infoHash === target.infoHash) o.dispatchedPath = "/library/Show";
    expect(call("DELETE", `/acquisition/downloads/${target.infoHash}`, { deleteFiles: true }).payload.filesKeptBecause)
      .toEqual(["library"]);
    const other = held.downloads[0]!;
    expect(call("DELETE", `/acquisition/downloads/${other.infoHash}`, { deleteFiles: false }).payload.filesKeptBecause)
      .toEqual([]);
  });

  it("names the trackers whose running obligation it closed, each once", () => {
    const held = trackersState();
    const target = held.downloads[0]!;
    const siblings = held.downloads.filter((entry) => entry.name === target.name).map((entry) => entry.infoHash);
    const owed = held.obligations.filter((o) => siblings.includes(o.infoHash) && o.releasedAt === null)
      .map((o) => o.sourceTracker);
    expect(owed.length).toBeGreaterThan(0);
    const answer = call("DELETE", `/acquisition/downloads/${target.infoHash}`, { deleteFiles: false }).payload;
    expect(answer.removed.sort()).toEqual([...siblings].sort());
    expect(answer.releasedOn.sort()).toEqual([...new Set(owed)].sort());
    expect(answer.filesKept).toEqual([]);
  });

  it("names no tracker for an entry that owed nothing", () => {
    const held = trackersState();
    const target = held.downloads.find((entry) => !held.obligations.some((o) => o.infoHash === entry.infoHash))!;
    expect(target).toBeDefined();
    const answer = call("DELETE", `/acquisition/downloads/${target.infoHash}`, { deleteFiles: true }).payload;
    expect(answer.releasedOn).toEqual([]);
  });

  it("keeps the files of an entry already filed into the library, whatever was asked (O-14)", () => {
    const held = trackersState();
    const target = held.downloads[0]!;
    for (const o of held.obligations) if (o.infoHash === target.infoHash) o.dispatchedPath = "/library/Show";
    const kept = call("DELETE", `/acquisition/downloads/${target.infoHash}`, { deleteFiles: true }).payload;
    expect(kept.filesKept).toEqual([target.infoHash]);
    expect(kept.removed).toContain(target.infoHash);
  });

  it("keeps nothing back when the files were not asked to go", () => {
    const held = trackersState();
    const target = held.downloads[1]!;
    for (const o of held.obligations) if (o.infoHash === target.infoHash) o.dispatchedPath = "/library/Show";
    expect(call("DELETE", `/acquisition/downloads/${target.infoHash}`, { deleteFiles: false }).payload.filesKept)
      .toEqual([]);
  });
});

describe("an obligation's observed figures are the torrent's own (K5-G3)", () => {
  it("says so in the contract, and keeps the hit-and-run count the account's", () => {
    const props = SCHEMAS.Obligation.properties;
    expect(props.observedRatio.description).toMatch(/TORRENT'S OWN/);
    expect(props.accumulatedSeedTimeSeconds.description).toMatch(/TORRENT'S OWN/);
    expect(props.observedRatio.description).not.toMatch(/the tracker's ratio as last observed/);
    expect(props.hitAndRunCount.description).toMatch(/tracker ACCOUNT/);
  });
});

describe("`tracker.disabled` is raised by the switch-off, not by every refused grab (K5-G4)", () => {
  it("names TrackerDisabled and refuses TrackerAuthFailed as the raiser", () => {
    const line = (SCHEMAS.NotificationType.description as string).split("\n").find((one) => one.startsWith("- `tracker.disabled`"))!;
    expect(line).toMatch(/raised by `TrackerDisabled`/);
    expect(line).not.toMatch(/raised by `TrackerAuthFailed`/);
  });
});

describe("a device can be forgotten (K5-G5)", () => {
  it("declares the operation, the account's own act with no right", () => {
    const operation = CONTRACT.paths["/notifications/devices/{token}"].delete;
    expect(operation.operationId).toBe("unregisterPushDevice");
    expect(operation["x-rights"]).toBeNull();
  });

  it("forgets a registered token, and refuses one it does not hold", () => {
    call("POST", "/notifications/devices", { token: "tok-1", platform: "android" });
    call("POST", "/notifications/devices", { token: "tok-2", platform: "ios" });
    expect(call("DELETE", "/notifications/devices/tok-1").payload).toEqual({ ok: true });
    expect(call("DELETE", "/notifications/devices/tok-1").status).toBe(404);
    // ANOTHER DEVICE IS UNTOUCHED, and registering again is a fresh device.
    expect(call("DELETE", "/notifications/devices/tok-2").payload).toEqual({ ok: true });
    expect(call("POST", "/notifications/devices", { token: "tok-1", platform: "android" }).payload).toEqual({ ok: true });
  });
});

describe("a signed-in device reads the public Web push configuration (K5-G8)", () => {
  it("serves exactly the shape the contract declares, and no secret", () => {
    const answer = call("GET", "/notifications/web-config").payload;
    const declared = SCHEMAS.PushWebConfiguration;
    expect(Object.keys(answer.web).sort()).toEqual(Object.keys(declared.properties).sort());
    expect(Object.keys(answer.web.firebase).sort()).toEqual(Object.keys(declared.properties.firebase.properties).sort());
    // PUBLIC BY FIREBASE'S OWN STATEMENT: never a server key nor a service account.
    expect(JSON.stringify(answer)).not.toMatch(/private|secret|service.?account|server.?key/i);
  });
});

describe("an account the engine cannot read is UNKNOWN, never a zero (K5-G6)", () => {
  it("declares `figures` nullable and required, and the flat fields gone", () => {
    const tracker = SCHEMAS.Tracker;
    expect(tracker.required).toContain("figures");
    for (const gone of ["ratio", "downloadedBytes", "uploadedBytes"]) {
      expect(tracker.properties).not.toHaveProperty(gone);
      expect(tracker.required).not.toContain(gone);
    }
    expect(tracker.properties.figures.oneOf).toContainEqual({ type: "null" });
    expect(tracker.properties.trend.type).toContain("null");
    expect(tracker.properties.trend.enum).toContain(null);
    expect(SCHEMAS.TrackerFigures.required.sort())
      .toEqual(["downloadedBytes", "observedAt", "points", "ratio", "ratioInfinite", "uploadedBytes"]);
  });

  it("serves UNKNOWN as null figures and a null trend, and the others whole", () => {
    const trackers = call("GET", "/trackers").payload as any[];
    const unknown = trackers.filter((tracker) => tracker.figures === null);
    expect(unknown.length).toBeGreaterThan(0);
    for (const tracker of trackers) {
      expect(tracker).not.toHaveProperty("ratio");
      expect(tracker).not.toHaveProperty("downloadedBytes");
      expect(tracker).not.toHaveProperty("uploadedBytes");
      if (tracker.figures === null) {
        expect(tracker.trend).toBeNull();
      } else {
        expect(Object.keys(tracker.figures).sort()).toEqual(Object.keys(SCHEMAS.TrackerFigures.properties).sort());
      }
    }
    expect(trackers.some((tracker) => tracker.figures !== null)).toBe(true);
  });

  it("says why a ratio is unknown, and says nothing of a known one (row 535, DOIT-2)", () => {
    expect(SCHEMAS.Tracker.required).toContain("ratioUnknownReason");
    expect(SCHEMAS.Tracker.properties.ratioUnknownReason.enum).toEqual([
      "notPublished", "keyLacksScope", "keyRefused", "unreachable", "error", "switchedOff", "notReadYet", null,
    ]);
    const trackers = call("GET", "/trackers").payload as any[];
    for (const tracker of trackers) {
      const unknown = tracker.figures === null || (tracker.figures.ratio === null && !tracker.figures.ratioInfinite);
      expect(tracker.ratioUnknownReason === null, tracker.name).toBe(!unknown);
    }
  });

  it("serves the reason a state posed, until a measure lands", () => {
    trackerDials.poseRatioUnknown("c411", "keyLacksScope");
    const posed = (call("GET", "/trackers").payload as any[]).find((tracker) => tracker.name === "c411");
    expect(posed).toMatchObject({ figures: null, trend: null, ratioUnknownReason: "keyLacksScope" });
    trackerDials.poseTrackerRatio("c411", 1.1);
    const measured = (call("GET", "/trackers").payload as any[]).find((tracker) => tracker.name === "c411");
    expect(measured.ratioUnknownReason).toBeNull();
  });

  it("gives an UNKNOWN account figures when a measure lands, never before", () => {
    const unknown = (call("GET", "/trackers").payload as any[]).find((tracker) => tracker.figures === null)!;
    trackerDials.poseTrackerRatio(unknown.name, 1.5);
    const measured = (call("GET", "/trackers").payload as any[]).find((tracker) => tracker.name === unknown.name);
    expect(measured.figures).toMatchObject({ ratio: 1.5, ratioInfinite: false });
    expect(measured.ratioUnknownReason).toBeNull();
  });
});
