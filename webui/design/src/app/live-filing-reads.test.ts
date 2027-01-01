// What one filing step has an open page read again: a season filed says an event per file, and each page open read the
// disks, the services and the index's figures again at every one of them.
import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { announce } from "../lib/relay-events";
import { installLiveUpdates } from "./live-updates";

let asked: string[] = [];

// The rules over a cache that notes each address asked again, installed once: nothing uninstalls them.
const client = new QueryClient();
client.invalidateQueries = vi.fn((filters?: { queryKey?: readonly unknown[] }) => {
  asked.push(String(filters?.queryKey?.join(" ")));
  return Promise.resolve();
}) as typeof client.invalidateQueries;
installLiveUpdates(client);

const say = (type: string, data: Record<string, unknown> = {}): void =>
  announce({ id: `9-${Math.random()}`, type, data });

/** The two events of one file filed: it lands, then the index is told. */
async function fileOne(): Promise<void> {
  say("ItemDispatched", { action: "merged" });
  await vi.advanceTimersByTimeAsync(500);
  say("LibraryScanCompleted");
  await vi.advanceTimersByTimeAsync(2_500);
}

describe("what a filing step reads again", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(async () => {
    await vi.advanceTimersByTimeAsync(20_000);
    vi.useRealTimers();
  });

  it("leaves the services, the disks and the index's figures alone at the file after", async () => {
    await fileOne();
    asked = [];

    await fileOne();

    expect([...new Set(asked)].sort()).toEqual([
      "/api/v1/acquisition/followed",
      "/api/v1/acquisition/journeys",
      "/api/v1/acquisition/suggestions",
      "/api/v1/library/categories",
      "/api/v1/library/duplicates",
      "/api/v1/library/incomplete",
      "/api/v1/library/index",
      "/api/v1/library/items",
      "/api/v1/library/membership",
      "/api/v1/library/off-catalogue",
      "/api/v1/maintenance/destructive-log",
      "/api/v1/media",
      "/api/v1/media/seasons",
      "/api/v1/people",
      "/api/v1/sagas",
      "/api/v1/staging/media",
      "/api/v1/studios",
    ]);
  });

  it("reads the disks and the index's figures again within ten seconds of the last file", async () => {
    await fileOne();
    asked = [];
    await fileOne();

    await vi.advanceTimersByTimeAsync(10_000);

    expect(asked).toContain("/api/v1/maintenance/disks");
    expect(asked).toContain("/api/v1/maintenance/index-health");
    expect(asked).not.toContain("/api/v1/system/services");
  });

  it("asks an address two rules name once for one event", async () => {
    asked = [];

    say("RunQueued", { kind: "acquisition" });
    await vi.advanceTimersByTimeAsync(5_000);

    expect(asked.filter((one) => one === "/api/v1/acquisition/followed")).toEqual(["/api/v1/acquisition/followed"]);
  });
});
