// The reads the server's own events refresh, across features: the tunnels' moves,
// a cause lifted, and the reach of every rule that names one of them.
import type { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { announce } from "../lib/relay-events";
import { installLiveUpdates } from "./live-updates";

const QUEUE = "/api/v1/acquisition/to-handle";
const STAGING = "/api/v1/staging/media";
const DECISIONS = "/api/v1/decisions/";
const JOURNEYS = "/api/v1/acquisition/journeys";
const DEPENDENCIES = "/api/v1/system/dependencies";
const TRACKERS = "/api/v1/trackers";
const ACCOUNT = "/api/v1/auth/me";
const PIPELINE = "/api/v1/pipeline/status";
const LOCKS = "/api/v1/maintenance/locks";
const HISTORY = "/api/v1/pipeline/history";

const NOTICES = "/api/v1/notices";
const SESSIONS = "/api/v1/auth/sessions";
const SEARCH_HOURS = "/api/v1/acquisition/status";

const asked: string[] = [];
const forgotten: string[] = [];
installLiveUpdates({
  removeQueries: ({ queryKey }: { queryKey: readonly unknown[] }) => void forgotten.push(String(queryKey[0])),
  invalidateQueries: ({ queryKey }: { queryKey: readonly unknown[] }) => {
    asked.push(String(queryKey[0]));
    return Promise.resolve();
  },
} as unknown as QueryClient);

let sequence = 0;

/**
 * What one event of the stream refreshes.
 *
 * @param type The backend's event class name.
 * @param data The payload the relay carries, none by default.
 * @returns The addresses asked again, sorted, each once.
 */
function refreshedBy(type: string, data: Record<string, unknown> = {}): string[] {
  asked.length = 0;
  sequence += 1;
  announce({ id: `1-${sequence}`, type, data });
  return [...new Set(asked)].sort();
}

describe("the tunnels' events", () => {
  it.each(["TunnelQueued", "TunnelAdmitted"])("%s moves the queue, the staging area and the journeys", (type) => {
    expect(refreshedBy(type)).toEqual([JOURNEYS, QUEUE, STAGING].sort());
  });

  // A FILED MEDIUM'S CORRECTION is applied, or refused, by its tunnel: its decision says which.
  it.each(["TunnelBlocked", "TunnelClosed", "TunnelDone"])("%s moves them too, and what the decisions came to", (type) => {
    expect(refreshedBy(type)).toEqual([DECISIONS, JOURNEYS, QUEUE, STAGING].sort());
  });

  it("TunnelProgressed moves them too, and the history whose running line says the rung (row 414 D22)", () => {
    expect(refreshedBy("TunnelProgressed")).toEqual([DECISIONS, HISTORY, JOURNEYS, QUEUE, STAGING].sort());
  });

  it("FilingProgressed moves them too, and the runs: the four places a copy under way is said", () => {
    expect(refreshedBy("FilingProgressed")).toEqual([HISTORY, JOURNEYS, QUEUE, STAGING].sort());
  });

  it("TunnelResumed moves them too, and where the lifted cause was said", () => {
    expect(refreshedBy("TunnelResumed")).toEqual([DECISIONS, DEPENDENCIES, JOURNEYS, QUEUE, STAGING, TRACKERS].sort());
  });
});

describe("the signed-in account", () => {
  // A MEMBER GIVEN « see everyone's » saw nothing more until the page was loaded again, and kept it all once withdrawn.
  it("AccountRightsChanged reads it again, with every read the server cuts by right, and forgets the undrawn ones", () => {
    const cut = [
      "/api/v1/acquisition/followed", "/api/v1/acquisition/rules", "/api/v1/acquisition/suggestions", "/api/v1/acts",
      DECISIONS, JOURNEYS, QUEUE, STAGING,
    ].sort();
    forgotten.length = 0;
    expect(refreshedBy("AccountRightsChanged")).toEqual([ACCOUNT, ...cut].sort());
    expect([...forgotten].sort()).toEqual(cut);
  });

  it("OwnAccountMoved reads its devices and its notices again, and nothing else", () => {
    expect(refreshedBy("OwnAccountMoved")).toEqual([SESSIONS, NOTICES].sort());
  });
});

describe("the pipeline's levers", () => {
  it("PipelineStateChanged moves the pipeline's status, the pause the lock read says, and what the pause holds", () => {
    expect(refreshedBy("PipelineStateChanged")).toEqual([JOURNEYS, LOCKS, PIPELINE, QUEUE, STAGING].sort());
  });
});

describe("the search's hours", () => {
  it.each([["ConfigurationChanged", {}], ["RunSettled", { kind: "acquisition" }]])("%s reads them again", (type, data) => {
    expect(refreshedBy(type, data)).toContain(SEARCH_HOURS);
  });

  it("the end of another run leaves them alone", () => {
    expect(refreshedBy("RunSettled", { kind: "pipeline" })).not.toContain(SEARCH_HOURS);
  });
});

describe("the engine's queue", () => {
  it.each(["RunAdmitted", "RunSettled"])("%s moves the pipeline's status: a worker started, or one exited", (type) => {
    expect(refreshedBy(type)).toContain(PIPELINE);
  });
});

// THE OPERATOR, 2026-12-26: the three figures of a check fill in while it goes, with no reload and no clock.
describe("a check that moves on", () => {
  it("reads the passages again, the check's own among them, and nothing else", () => {
    expect(refreshedBy("RunProgressed", { kind: "acquisition" })).toEqual(["/api/v1/pipeline/history"]);
  });

  it("reads the acts again when an act says its end, its run still telling Plex", () => {
    expect(refreshedBy("RunProgressed", { kind: "act" })).toContain("/api/v1/acts");
  });
});

describe("a re-scrape's settlement (row 534, D16)", () => {
  const SHEETS = "/api/v1/media";

  it("reads the media sheets again when the run that settled was a re-scrape", () => {
    expect(refreshedBy("RunSettled", { kind: "rescrape" })).toContain(SHEETS);
  });

  // Kept rows merged, a ghost retired, a sheet rewritten: a maintenance command says nothing else.
  it.each(["rescrape", "maintenance"])("reads the sheets and the whole library again when it was a %s", (kind) => {
    const library = ["items", "index", "categories", "incomplete", "membership", "duplicates"];
    expect(refreshedBy("RunSettled", { kind }))
      .toEqual(expect.arrayContaining([SHEETS, ...library.map((one) => `/api/v1/library/${one}`)]));
  });

  it.each(["pipeline", "job"])("leaves the sheets alone when the run that settled was a %s", (kind) => {
    expect(refreshedBy("RunSettled", { kind })).not.toContain(SHEETS);
  });
});

// Journeys of 2026-12-25: a follow's first detection settles after the follow was read, and emits nothing else
// when it wants nothing — the card kept « verifying » until the page was loaded again.
describe("an acquisition run's settlement", () => {
  const FOLLOWED = "/api/v1/acquisition/followed";

  it("reads the follows and the queue again", () => {
    const refreshed = refreshedBy("RunSettled", { kind: "acquisition" });
    expect(refreshed).toContain(FOLLOWED);
    expect(refreshed).toContain(QUEUE);
  });

  it.each(["pipeline", "maintenance", "rescrape"])("leaves the follows alone when the run that settled was a %s", (kind) => {
    expect(refreshedBy("RunSettled", { kind })).not.toContain(FOLLOWED);
  });
});
