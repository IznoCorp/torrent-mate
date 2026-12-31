// What twenty media filed in a row cost the library listing: each filing tells the index in three steps, and a scrolled
// listing reads every page it holds again.
import { InfiniteQueryObserver, QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { announce } from "../lib/relay-events";
import { installLiveUpdates } from "./live-updates";

const LISTING = ["/api/v1/library/items", "", "all", "", false];
const PAGES = 5;
let filed = 0;
let read = 0;
let shown: unknown;

const client = new QueryClient();
installLiveUpdates(client);

/**
 * What the server emits for one filing, in its order: the copy ends, the index is told, then the files are read.
 *
 * @returns Nothing, once the last one is out.
 */
async function file(): Promise<void> {
  const say = (type: string): void => announce({ id: `9-${Math.random()}`, type, data: {} });
  say("ItemDispatched");
  await vi.advanceTimersByTimeAsync(500);
  say("LibraryScanCompleted");
  await vi.advanceTimersByTimeAsync(500);
  filed += 1;
  say("LibraryEpisodesCorrected");
  await vi.advanceTimersByTimeAsync(1_000);
  say("LibraryEpisodesCorrected");
}

describe("twenty media filed while the listing is open", () => {
  let stop = (): void => undefined;

  beforeEach(async () => {
    vi.useFakeTimers();
    filed = 0;
    const observer = new InfiniteQueryObserver(client, {
      queryKey: LISTING, staleTime: Infinity, initialPageParam: 0,
      queryFn: async ({ pageParam }) => {
        read += 1;
        await new Promise((resolve) => setTimeout(resolve, 50));
        return { page: pageParam, filed };
      },
      getNextPageParam: (_last, pages) => pages.length,
    });
    stop = observer.subscribe((result) => { shown = result.data?.pages[0].filed; });
    await vi.advanceTimersByTimeAsync(100);
    for (let page = 1; page < PAGES; page += 1) {
      void observer.fetchNextPage();
      await vi.advanceTimersByTimeAsync(100);
    }
    await vi.advanceTimersByTimeAsync(20_000);
    read = 0;
  });

  afterEach(() => {
    stop();
    client.clear();
    vi.useRealTimers();
  });

  it("reads the listing once every two seconds at most, and ends on the last one filed", async () => {
    for (let one = 0; one < 20; one += 1) await file();
    await vi.advanceTimersByTimeAsync(20_000);

    expect(shown).toBe(20);
    // Forty seconds of filings, three events each: at once, then every two seconds.
    expect(read / PAGES).toBeLessThanOrEqual(22);
  });

  it("shows one filed just after another within two seconds", async () => {
    await file();
    await vi.advanceTimersByTimeAsync(2_100);

    expect(shown).toBe(1);
  });

  it("reads it at once for a single one, before the two seconds", async () => {
    announce({ id: "9-one", type: "LibraryEpisodesCorrected", data: {} });
    filed = 1;
    await vi.advanceTimersByTimeAsync(300);

    expect(shown).toBe(1);
  });
});
