// The page is redrawn when a request lands, never when it starts: a re-read of
// a held answer starts with data in the cache and nothing new to draw.
import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { installLandingRedraw } from "./landing-redraw";

const redraw = vi.hoisted(() => vi.fn());

vi.mock("../lib/shell-doors", () => ({ redraw }));

// The cache tells its listeners on a later task.
const told = () => new Promise((resolve) => setTimeout(resolve, 0));

const KEY = ["/api/v1/system/disks"];

describe("the landing redraw", () => {
  it("redraws on an answer or a refusal, not on a request's start", async () => {
    const client = new QueryClient();
    installLandingRedraw(client);
    client.setQueryData(KEY, 1);
    await told();
    redraw.mockClear();

    let answer: (value: number) => void = () => {};
    const read = client.fetchQuery({
      queryKey: KEY,
      queryFn: () => new Promise<number>((resolve) => { answer = resolve; }),
    });
    await told();
    expect(redraw).not.toHaveBeenCalled();

    answer(2);
    await read;
    await told();
    expect(redraw).toHaveBeenCalledTimes(1);

    // A REFUSED RE-READ LANDS TOO: the held answer is then drawn as unreadable.
    await client
      .fetchQuery({ queryKey: KEY, queryFn: () => Promise.reject(new Error("refused")), retry: false })
      .catch(() => {});
    await told();
    expect(redraw).toHaveBeenCalledTimes(2);
  });
});
