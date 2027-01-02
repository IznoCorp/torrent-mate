// The page opened is read before the menu's badges: they were asked first, twenty reads nobody was looking at, and every
// page waited behind them.
import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PAGE_FIRST_MS, afterThePage } from "./after-the-page";

/** A read that ends when it is told. */
function readOf(client: QueryClient, name: string): () => void {
  let end: () => void = () => undefined;
  void client.fetchQuery({ queryKey: [name], queryFn: () => new Promise<number>((resolve) => { end = () => resolve(1); }) });
  return () => end();
}

describe("what waits for the page", () => {
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });

  it("goes once the page's reads ended, the one an answer asks for included", async () => {
    const [client, served] = [new QueryClient(), vi.fn()];
    afterThePage(client, served);
    const list = readOf(client, "list");
    await vi.advanceTimersByTimeAsync(200);
    expect(served).not.toHaveBeenCalled();

    client.getQueryCache().find({ queryKey: ["list"] })!.promise!.then(() => { detail = readOf(client, "detail"); });
    let detail: () => void = () => undefined;
    list();
    await vi.advanceTimersByTimeAsync(200);
    expect(served).not.toHaveBeenCalled();

    detail();
    await vi.advanceTimersByTimeAsync(10);
    expect(served).toHaveBeenCalledTimes(1);
  });

  it("goes at once after a page that asks nothing, and after a slow one all the same", async () => {
    const [idle, slow] = [vi.fn(), vi.fn()];
    afterThePage(new QueryClient(), idle);
    const client = new QueryClient();
    afterThePage(client, slow);
    readOf(client, "slow");
    await vi.advanceTimersByTimeAsync(1);
    expect([idle.mock.calls.length, slow.mock.calls.length]).toEqual([1, 0]);

    await vi.advanceTimersByTimeAsync(PAGE_FIRST_MS);
    expect([idle.mock.calls.length, slow.mock.calls.length]).toEqual([1, 1]);
  });

  it("is told nothing once it stopped waiting", async () => {
    const served = vi.fn();
    afterThePage(new QueryClient(), served)();
    await vi.advanceTimersByTimeAsync(PAGE_FIRST_MS * 2);
    expect(served).not.toHaveBeenCalled();
  });
});
