// The reads the server's own events refresh, across features: the tunnels' moves,
// a cause lifted, and the reach of every rule that names one of them.
import type { QueryClient } from "@tanstack/react-query";
import { afterAll, beforeEach, describe, expect, it, vi } from "vitest";
import { FIGURES_EVERY_MS, LIVE_EVERY_MS } from "../lib/live-rule";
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
const ACCESSES = "/api/v1/auth/assistant-accesses";
const SEARCH_HOURS = "/api/v1/acquisition/status";
const DOWNLOADS = "/api/v1/acquisition/downloads";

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
// EACH CASE STANDS A MINUTE AFTER THE LAST: a rule that spaces its reads (`everyMs`) holds nothing back from one to the
// next.
vi.useFakeTimers();
beforeEach(async () => {
  await vi.advanceTimersByTimeAsync(60_000);
});
afterAll(() => vi.useRealTimers());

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
  it("TunnelAdmitted moves the queue, the staging area and the journeys", () => {
    expect(refreshedBy("TunnelAdmitted")).toEqual([JOURNEYS, QUEUE, STAGING].sort());
  });

  // A FILED MEDIUM'S CORRECTION is applied, or refused, by its tunnel: its decision says which.
  it("TunnelBlocked moves them too, and what the decisions came to", () => {
    expect(refreshedBy("TunnelBlocked")).toEqual([DECISIONS, JOURNEYS, QUEUE, STAGING].sort());
  });

  it("TunnelProgressed moves them too, and the history whose running line says the rung (row 414 D22)", () => {
    expect(refreshedBy("TunnelProgressed")).toEqual(expect.arrayContaining([DECISIONS, HISTORY, JOURNEYS, QUEUE, STAGING]));
  });

  it("FilingProgressed moves them too, and the runs: the four places a copy under way is said", () => {
    expect(refreshedBy("FilingProgressed")).toEqual([HISTORY, JOURNEYS, QUEUE, STAGING].sort());
  });

  it("TunnelResumed moves them too, and where the lifted cause was said", () => {
    expect(refreshedBy("TunnelResumed")).toEqual([DECISIONS, DEPENDENCIES, JOURNEYS, QUEUE, STAGING, TRACKERS].sort());
  });
});

// THE THREE FIGURES OF A SHOW, held, on its way, missing: a follow's list, « Incomplets » and the sheet say one count
// (preprod, 2026-12-30: « 10 sur 46 » in one screen, « 36 sur 46 » in another).
describe("a show's figures", () => {
  const FIGURES = ["/api/v1/acquisition/followed", "/api/v1/library/incomplete", "/api/v1/media/seasons"];

  it.each([
    "GrabSucceeded", "GrabFailed", "GrabReswitched", "TorrentRemoved", "TunnelQueued", "TunnelProgressed",
    "TunnelClosed", "TunnelDone", "LibraryScanCompleted", "LibraryEpisodesCorrected",
    // WHAT THREE LISTS WRITTEN APART HAD EACH FORGOTTEN: asked, given up, regrouped, followed, acquired.
    "WantedEnqueued", "WantedAbandoned", "SeasonAbsorbedEpisodes", "SeasonEscalatedAfterEpisodeFailures",
    "SeasonFellBackToEpisodes", "AcquisitionChanged", "SeriesFollowed", "SeriesUnfollowed", "FilmAcquired",
    "BackfillCompleted", "LibraryItemsDeleted",
  ])("%s has every place that says them read again", (type) => {
    expect(refreshedBy(type)).toEqual(expect.arrayContaining(FIGURES));
  });

  it.each(["acquisition", "rescrape", "maintenance"])("the end of a run of kind %s has them read again too", (kind) => {
    expect(refreshedBy("RunSettled", { kind })).toEqual(expect.arrayContaining(FIGURES));
  });

  // A TORRENT REMOVED IN QBITTORRENT, or back in it: the panel left open went on saying « 18 en cours » (2026-12-31). // french-ok: the interface's words
  it("DownloadsMoved has them read again when what comes changed, and at no percent of a download", async () => {
    expect(refreshedBy("DownloadsMoved", { coming: true })).toEqual([...FIGURES, DOWNLOADS, JOURNEYS, QUEUE].sort());
    await vi.advanceTimersByTimeAsync(10_000);
    expect(refreshedBy("DownloadsMoved", { coming: false })).toEqual([DOWNLOADS, JOURNEYS, QUEUE].sort());
  });

  // THE OPEN SHEET, in a burst: its seasons once per 2 s, and never its files, whose read walks the folder on disk.
  it("costs the open sheet one read of its seasons per 2 s while a season is taken and filed, and no other", async () => {
    const reads: { address: string; at: number }[] = [];
    const note = (addresses: string[]) => addresses.filter((one) => one.startsWith("/api/v1/media"))
      .forEach((address) => reads.push({ address, at: Date.now() }));
    for (let step = 0; step < 100; step += 1) {
      note(refreshedBy(["GrabSucceeded", "TunnelProgressed", "TunnelQueued", "WantedEnqueued", "TunnelClosed"][step % 5]));
      asked.length = 0;
      await vi.advanceTimersByTimeAsync(100);
      note(asked);
    }
    asked.length = 0;
    await vi.advanceTimersByTimeAsync(FIGURES_EVERY_MS);
    note(asked);

    expect([...new Set(reads.map(({ address }) => address))]).toEqual(["/api/v1/media/seasons"]);
    // Ten seconds of events: at once, at 2, 4, 6, 8 and 10 s.
    expect(reads).toHaveLength(6);
    const gaps = reads.slice(1).map(({ at }, index) => at - reads[index].at);
    expect(Math.min(...gaps)).toBeGreaterThanOrEqual(FIGURES_EVERY_MS);
  });

  // A PERSON'S GESTURE comes alone: behind the filing's 2 s it reached the other open screens 2.8 to 3 s late.
  it.each(["SeriesFollowed", "SeriesUnfollowed", "AcquisitionChanged", "WantedAbandoned"])(
    "%s waits 1 s at most behind a read the filing has just made", async (type) => {
      refreshedBy("TunnelClosed");
      await vi.advanceTimersByTimeAsync(100);
      refreshedBy(type);
      await vi.advanceTimersByTimeAsync(LIVE_EVERY_MS - 100);

      expect(asked).toEqual(expect.arrayContaining(FIGURES));
    });

  it("reads a gesture made on a quiet screen at once", () => {
    expect(refreshedBy("SeriesUnfollowed")).toEqual(expect.arrayContaining(FIGURES));
  });

  it("reads the follows once a second at most through a burst of gestures", async () => {
    let reads = 0;
    for (let step = 0; step < 100; step += 1) {
      reads += refreshedBy("SeriesFollowed").filter((key) => key === FIGURES[0]).length;
      asked.length = 0;
      await vi.advanceTimersByTimeAsync(100);
      reads += asked.filter((key) => key === FIGURES[0]).length;
    }

    expect(reads).toBeLessThanOrEqual(11);
  });

  it("reads them once for the events of one moment, then once more after the last", async () => {
    const events = ["TunnelClosed", "LibraryScanCompleted", "TunnelDone", "GrabSucceeded", "LibraryScanCompleted"];
    const read = events.flatMap((type) => refreshedBy(type)).filter((key) => key === FIGURES[0]);
    asked.length = 0;
    await vi.advanceTimersByTimeAsync(FIGURES_EVERY_MS);

    expect(read).toHaveLength(1);
    expect(asked.filter((key) => key === FIGURES[0])).toHaveLength(1);
  });
});

// EIGHT READS OF THE FOLLOWS IN ONE SECOND, six of the queue, five of the decisions, while a season was filed (preprod,
// 2026-12-30): no feature need say it, a key is asked at most once a second, and the last event is always read.
describe("a medium that says ten things in a second", () => {
  it.each([QUEUE, DECISIONS, JOURNEYS])("has %s read at once, then once after them", async (address) => {
    let reads = 0;
    for (let one = 0; one < 10; one += 1) {
      reads += refreshedBy("TunnelProgressed").filter((key) => key === address).length;
      asked.length = 0;
      await vi.advanceTimersByTimeAsync(90);
      reads += asked.filter((key) => key === address).length;
    }
    asked.length = 0;
    await vi.advanceTimersByTimeAsync(5_000);
    expect(reads).toBe(1);
    expect(asked.filter((key) => key === address)).toHaveLength(1);
  });
});

describe("the signed-in account", () => {
  it("AccountRightsChanged reads at once what an event has just had read: what was withdrawn is not left drawn", async () => {
    refreshedBy("TunnelProgressed");
    await vi.advanceTimersByTimeAsync(10);
    expect(refreshedBy("AccountRightsChanged")).toContain(QUEUE);
  });

  // A MEMBER GIVEN « see everyone's » saw nothing more until the page was loaded again, and kept it all once withdrawn.
  it("AccountRightsChanged reads it again, with every read the server cuts by right, and forgets the undrawn ones", () => {
    const cut = [
      "/api/v1/acquisition/followed", "/api/v1/acquisition/releases", "/api/v1/acquisition/suggestions", "/api/v1/acts",
      DECISIONS, JOURNEYS, QUEUE, STAGING,
    ].sort();
    forgotten.length = 0;
    expect(refreshedBy("AccountRightsChanged")).toEqual([ACCOUNT, ...cut].sort());
    expect([...forgotten].sort()).toEqual(cut);
  });

  it("OwnAccountMoved reads its devices, its notices, its language and its notifications again, and nothing else", () => {
    expect(refreshedBy("OwnAccountMoved"))
      .toEqual([ACCOUNT, "/api/v1/notifications/preferences", SESSIONS, NOTICES, ACCESSES].sort());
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

  it.each(["pipeline", "job"])("leaves the follows alone when the run that settled was a %s", (kind) => {
    expect(refreshedBy("RunSettled", { kind })).not.toContain(FOLLOWED);
  });
});
