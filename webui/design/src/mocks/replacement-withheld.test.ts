// Row 954: the layer serves a dead download's held-back replacement the way the contract declares it.
//
// WHAT MAKES THIS NON-VACUOUS. The CONTRACT says the field is required and nullable on a download, and the
// causes are the server's own fourteen; the LAYER serves it null on every entry at rest — never absent — and
// carries what a named state poses, on the entry and on the running rung of its acquisition's ladder, and on that
// rung alone.
import { beforeEach, describe, expect, it } from "vitest";
import contract from "../../../../contract/openapi.json";
import { routes } from "./handlers";
import { resolve, settled } from "./router";
import { resetMockState } from "./state";
import { poseReplacementWithheld } from "./handlers/posed-withheld";
import { trackerDials } from "./trackers-state";

type Answer = { status: number; payload: any };

const SCHEMAS = (contract as any).components.schemas;
const POSED = { reason: "all_stalled", since: 100, readAt: 300 } as const;

/** Calls one operation as the interface would, in the dense world when asked. */
function call(method: string, path: string, dense = false): Answer {
  const found = resolve(routes(), method, path);
  if (found === null) throw new Error(`no route ${method} ${path}`);
  const query = new URLSearchParams(dense ? { scenario: "loaded" } : {});
  return settled(200, found.route.handle({ path, parameters: found.parameters, query, body: undefined }) as never) as Answer;
}

beforeEach(() => resetMockState());

describe("the layer's held-back replacement", () => {
  it("is declared required and nullable on a download, the server's fourteen causes", () => {
    expect(SCHEMAS.Download.required).toContain("replacementWithheld");
    expect(SCHEMAS.ReplacementWithheld.properties.reason.enum).toHaveLength(17);
    expect(SCHEMAS.JourneyStage.required).not.toContain("replacementWithheld");
  });

  it("is served null on every entry at rest, never absent", () => {
    const downloads = call("GET", "/acquisition/downloads").payload.downloads as any[];
    expect(downloads.length).toBeGreaterThan(1);
    for (const entry of downloads) expect(entry.replacementWithheld).toBeNull();
  });

  it("is served on the entry a named state poses it on, and on that one alone", () => {
    const [first, second] = (call("GET", "/acquisition/downloads").payload.downloads as any[]).map((entry) => entry.infoHash);
    const dials = trackerDials;
    dials.poseEntry(first, { replacementWithheld: POSED });
    const served = call("GET", "/acquisition/downloads").payload.downloads as any[];
    expect(served.find((entry) => entry.infoHash === first).replacementWithheld).toEqual(POSED);
    expect(served.find((entry) => entry.infoHash === second).replacementWithheld).toBeNull();
  });

  it("is served on the running « téléchargement » rung of the invented acquisition posed, and on no other card", () => {
    poseReplacementWithheld("An Invented Show", POSED);
    const inFlight = call("GET", "/acquisition/to-handle", true).payload.inFlight as any[];
    const posed = inFlight.find((card) => card.title === "An Invented Show");
    const rungs = posed.ladder.filter((rung: any) => rung.replacementWithheld !== undefined);
    expect(rungs.map((rung: any) => [rung.rung, rung.state, rung.replacementWithheld])).toEqual([["downloading", "now", POSED]]);
    const others = inFlight.filter((card) => card !== posed).flatMap((card) => card.ladder ?? []);
    expect(others.some((rung: any) => rung.replacementWithheld !== undefined)).toBe(false);
  });
});
