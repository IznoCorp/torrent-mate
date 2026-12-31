import type { QueryClient } from "@tanstack/react-query";
import { afterAll, beforeEach, describe, expect, it, vi } from "vitest";
import { installLiveUpdates } from "../../app/live-updates";
import { announce } from "../../lib/relay-events";

// The reads the « Trackers » page and the media sheet's block make.
const TRACKERS = "/api/v1/trackers";
const RATIO_KEEPER = "/api/v1/trackers/ratio-keeper";
const DOWNLOADS = "/api/v1/acquisition/downloads";
const OBLIGATIONS = "/api/v1/acquisition/obligations";
const MEDIA_CROSS_SEED = "/api/v1/media/cross-seed";
const QUEUE = "/api/v1/acquisition/to-handle";
// The three reads that count a show's episodes held, on their way and missing.
const FOLLOWS = "/api/v1/acquisition/followed";
const INCOMPLETE = "/api/v1/library/incomplete";
const SHEETS = "/api/v1/media/seasons";
const RELEASES = "/api/v1/acquisition/releases";
const JOURNEYS = "/api/v1/acquisition/journeys";
const DISKS = "/api/v1/maintenance/disks";

const asked: string[] = [];
installLiveUpdates({
  invalidateQueries: ({ queryKey }: { queryKey: readonly unknown[] }) => {
    asked.push(String(queryKey[0]));
    return Promise.resolve();
  },
} as unknown as QueryClient);

let sequence = 0;
// EACH CASE STANDS A MINUTE AFTER THE LAST: the reads of one are spaced from the other's by nothing (`LIVE_EVERY_MS`).
vi.useFakeTimers();
beforeEach(async () => {
  await vi.advanceTimersByTimeAsync(60_000);
});
afterAll(() => vi.useRealTimers());

/**
 * What one event of the stream refreshes.
 *
 * @param type The backend's event class name.
 * @returns The addresses asked again, sorted, each once.
 */
function refreshedBy(type: string): string[] {
  asked.length = 0;
  sequence += 1;
  announce({ id: `1-${sequence}`, type, data: {} });
  return [...new Set(asked)].sort();
}

describe("the events of a download client and its trackers", () => {
  // AND THE THREE FIGURES OF A SHOW: a download given up brings nothing any more, so its episodes are missing again on
  // the follows, on « Incomplets » and on the sheet.
  it("TorrentRemoved moves the entries, what was owed, each tracker's summary and the show's figures", () => {
    expect(refreshedBy("TorrentRemoved"))
      .toEqual([DOWNLOADS, MEDIA_CROSS_SEED, OBLIGATIONS, TRACKERS, RATIO_KEEPER, FOLLOWS, INCOMPLETE, SHEETS, DISKS, RELEASES].sort());
  });

  it("DownloadRates moves the entries alone", () => {
    expect(refreshedBy("DownloadRates")).toEqual([DOWNLOADS]);
  });

  it("SeedObligationReleased moves the obligations, and the blocked list a lost seed stood in", () => {
    expect(refreshedBy("SeedObligationReleased")).toEqual([QUEUE, JOURNEYS, OBLIGATIONS].sort());
  });

  it.each(["TrackerDisabled", "TrackerReenabled"])("%s moves the trackers", (type) => {
    expect(refreshedBy(type)).toEqual([TRACKERS]);
  });
});

describe("the events of a cross-seed", () => {
  it("CrossSeedDraftChanged moves what a rejection does: the trackers, the entries and the media's block", async () => {
    expect(refreshedBy("CrossSeedRejected")).toEqual([DOWNLOADS, MEDIA_CROSS_SEED, TRACKERS].sort());
    // SPACED: the second event's reads are asked at once only past the time between two reads of a key.
    await vi.advanceTimersByTimeAsync(60_000);
    expect(refreshedBy("CrossSeedDraftChanged")).toEqual([DOWNLOADS, MEDIA_CROSS_SEED, TRACKERS].sort());
  });
});
