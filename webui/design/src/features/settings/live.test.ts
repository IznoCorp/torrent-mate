// A save written elsewhere reaches this interface: the settings, the ranking file and the status are
// read again. The pinned versions rest on it — a file another operator wrote is read anew.
import type { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { installLiveUpdates } from "../../app/live-updates";
import { announce } from "../../lib/relay-events";

const asked: string[] = [];
installLiveUpdates({
  invalidateQueries: ({ queryKey }: { queryKey: readonly unknown[] }) => {
    asked.push(String(queryKey[0]));
    return Promise.resolve();
  },
} as unknown as QueryClient);

describe("ConfigurationChanged", () => {
  it("reads the settings, the ranking file and the status again, and the hours that follow them", () => {
    announce({ id: "1-1", type: "ConfigurationChanged", data: {} });

    expect([...asked].sort()).toEqual(
      ["/api/v1/acquisition/followed", "/api/v1/acquisition/general-profile", "/api/v1/acquisition/status", "/api/v1/acquisition/to-handle", "/api/v1/config/files/ranking.json5", "/api/v1/config/schema", "/api/v1/config/secrets", "/api/v1/config/status", "/api/v1/maintenance/schedulers", "/api/v1/trackers", "/api/v1/trackers/ratio-keeper"]);
  });
});
