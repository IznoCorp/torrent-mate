// « Reprendre » draws a follow being checked, never the verdict of the status it sends: « À jour » stood on the row
// until the server had answered, over a series nobody had looked at yet.
import { QueryClient } from "@tanstack/react-query";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const sent: unknown[] = [];
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  // THE SERVER HAS NOT ANSWERED: the wait is what is drawn here.
  send: (_method: string, _path: string, body: unknown) => {
    sent.push(body);
    return new Promise(() => undefined);
  },
}));
vi.mock("../../lib/store-access", () => ({ store: { read: () => ({ state: { scen: "" } }), touch: () => undefined } }));

const { followKeyOf } = await import("../../lib/follow-key");
const queries = await import("./queries");
const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
const KEY = queries.followsQuery().queryKey;

/** Puts one follow in the cache, sets its status as its act does, and answers the status then drawn. */
function drawnAfter(kind: string, status: string, asked: string): string | undefined {
  const follow = { title: "Glass Harbour", kind, status, ids: { tmdb: 900200 } };
  client.setQueryData<unknown>(KEY, [follow]);
  void queries.followActions?.setStatus(followKeyOf(follow) as string, asked);
  return client.getQueryData<{ status: string }[]>(KEY)?.[0]?.status;
}

describe("the status a follow is drawn with while its act is out", () => {
  beforeAll(() => queries.installFollowActions(client));
  beforeEach(() => {
    sent.length = 0;
  });

  it("is « being checked » for a resumed one", () => {
    expect(drawnAfter("show", "disabled", "up_to_date")).toBe("verifying");
    expect(sent).toEqual([{ status: "up_to_date" }]);
    expect(drawnAfter("movie", "disabled", "pending")).toBe("verifying");
  });

  it("is « paused » for a paused one", () => {
    expect(drawnAfter("show", "up_to_date", "disabled")).toBe("disabled");
  });
});
