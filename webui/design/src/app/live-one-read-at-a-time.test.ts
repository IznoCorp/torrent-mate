// An event never cancels the read the one before it started: the answer lands, then what moved meanwhile is read.
import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { announce } from "../lib/relay-events";
import { installLiveUpdates } from "./live-updates";

const QUEUE = ["/api/v1/acquisition/to-handle"];

describe("the events of a climb, closer together than one read is long", () => {
  it("lets the read under way answer, then asks once more", async () => {
    const answers: ((value: number) => void)[] = [];
    const client = new QueryClient();
    client.setQueryData(QUEUE, 0);
    const observer = new QueryObserver<number>(client, {
      queryKey: QUEUE, staleTime: Infinity,
      queryFn: ({ signal }) => new Promise<number>((resolve, reject) => {
        signal.addEventListener("abort", () => reject(new Error("cancelled")));
        answers.push(resolve);
      }),
    });
    const stop = observer.subscribe(() => undefined);
    installLiveUpdates(client);

    for (let rung = 1; rung <= 4; rung += 1) announce({ id: `7-${rung}`, type: "TunnelProgressed", data: {} });
    await Promise.resolve();
    expect(answers).toHaveLength(1);

    answers[0](1);
    await expect.poll(() => client.getQueryData(QUEUE)).toBe(1);
    await expect.poll(() => answers.length, { timeout: 3_000 }).toBe(2);
    answers[1](2);
    await expect.poll(() => client.getQueryData(QUEUE)).toBe(2);
    expect(answers).toHaveLength(2);
    stop();
  });
});
