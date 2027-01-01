// A write made elsewhere moves the reads it changed, and those alone: the writes no earlier event named.
import type { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { announce } from "../lib/relay-events";
import { installLiveUpdates } from "./live-updates";

const asked: string[] = [];
installLiveUpdates({
  invalidateQueries: ({ queryKey }: { queryKey: readonly unknown[] }) => {
    asked.push(String(queryKey[0]));
    return Promise.resolve();
  },
} as unknown as QueryClient);

const LIBRARY = ["items", "index", "categories", "incomplete", "membership"].map((one) => `/api/v1/library/${one}`);
const JOURNEYS = "/api/v1/acquisition/journeys";
const INDEX = "/api/v1/maintenance/index-health";
const JOURNAL = "/api/v1/maintenance/destructive-log";
// A person's and a studio's pages mark each title as held or followed.
const EXPLORE = ["/api/v1/people", "/api/v1/studios"];

describe("what each of these events refreshes", () => {
  // Each event long after the one before: two reads of the library are held apart (`LIBRARY_EVERY_MS`).
  let now = Date.now();
  beforeEach(() => { now += 60_000; vi.useFakeTimers({ now }); });
  afterEach(() => { vi.useRealTimers(); });

  it.each([
    ["AcquisitionChanged", ["/api/v1/acquisition/followed", "/api/v1/acquisition/suggestions", "/api/v1/acquisition/to-handle", JOURNEYS, "/api/v1/library/incomplete", "/api/v1/media/seasons", ...EXPLORE]],
    ["SeriesUnfollowed",
      ["/api/v1/acquisition/followed", "/api/v1/acquisition/suggestions", "/api/v1/acquisition/to-handle", "/api/v1/acquisition/rules", JOURNEYS, "/api/v1/library/incomplete", "/api/v1/media/seasons", ...EXPLORE]],
    ["SuggestionsChanged", ["/api/v1/acquisition/suggestions", "/api/v1/acquisition/rules"]],
    ["DecisionsChanged", ["/api/v1/decisions/"]],
    ["StagingChanged", ["/api/v1/staging/media", "/api/v1/acquisition/to-handle", JOURNEYS, "/api/v1/staging/quarantine", "/api/v1/maintenance/disks", JOURNAL]],
    ["TrailerDownloaded", ["/api/v1/media", "/api/v1/maintenance/owed"]],
    ["OwedTried", ["/api/v1/media", "/api/v1/maintenance/owed"]],
    ["OffCatalogueAnswered", ["/api/v1/library/off-catalogue"]],
    ["LibraryEpisodesCorrected",
      [...LIBRARY, "/api/v1/library/duplicates", "/api/v1/library/off-catalogue", "/api/v1/media", "/api/v1/media/seasons", INDEX, "/api/v1/acquisition/followed", JOURNAL]],
    ["LibraryItemsDeleted",
      [...LIBRARY, "/api/v1/library/duplicates", "/api/v1/library/off-catalogue", "/api/v1/maintenance/owed", "/api/v1/media", "/api/v1/media/seasons", INDEX, "/api/v1/maintenance/disks", JOURNAL, "/api/v1/acquisition/followed", "/api/v1/acquisition/suggestions", ...EXPLORE]],
    ["ConfigurationChanged", ["/api/v1/config/schema", "/api/v1/config/status", "/api/v1/config/secrets",
      "/api/v1/config/files/ranking.json5", "/api/v1/acquisition/status", "/api/v1/acquisition/followed", "/api/v1/acquisition/to-handle", "/api/v1/maintenance/schedulers", "/api/v1/trackers",
      "/api/v1/trackers/ratio-keeper"]],
    ["RosterChanged", ["/api/v1/accounts"]],
    ["BrokenObligationSeen", ["/api/v1/trackers"]],
    ["CrossSeedExclusionChanged", ["/api/v1/trackers", "/api/v1/acquisition/downloads", "/api/v1/media/cross-seed"]],
  ])("%s", (type, addresses) => {
    asked.length = 0;
    announce({ id: `1-${type}`, type, data: {} });
    expect([...new Set(asked)].sort()).toEqual([...addresses].sort());
  });
});
