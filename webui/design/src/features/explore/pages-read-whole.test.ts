// A list wanted whole reads every page, however fast each one is answered.
//
// WHAT MAKES THIS NON-VACUOUS. « Reading » turned true then false between two drawings when an answer came at once: what
// asks the next page saw nothing change and stopped, so the figures of a person's page never came (WebKit, 2027-01-02).
// Effects are run here as React runs them: when one of their dependencies differs from the last drawing's.
import { beforeEach, describe, expect, it, vi } from "vitest";

const world = vi.hoisted(() => ({
  answer: {} as Record<string, unknown>, slots: [] as (readonly unknown[])[], at: 0, asked: 0,
}));

vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useEffect: (run: () => void, deps: readonly unknown[]) => {
    const last = world.slots[world.at];
    world.slots[world.at] = deps;
    world.at += 1;
    if (last === undefined || deps.some((one, place) => !Object.is(one, last[place]))) run();
  },
}));
vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useInfiniteQuery: ({ enabled }: { enabled: boolean }) =>
    enabled ? world.answer : { data: undefined, hasNextPage: false, isFetching: false, isError: false, fetchNextPage },
}));

const { useBothKinds } = await import("./pages");

/** Counts the pages asked. */
function fetchNextPage(): void {
  world.asked += 1;
}

/** One drawing, with this many of three pages held and nothing under way. */
function drawWith(pages: number, more: object = {}): void {
  world.at = 0;
  world.answer = {
    data: { pages: Array.from({ length: pages }, (_, place) => ({ kind: "movie", page: place + 1, pageCount: 3, total: 3, items: [] })) },
    hasNextPage: pages < 3, isFetching: false, isError: false, fetchNextPage, ...more,
  };
  useBothKinds((() => ({})) as never, ["movie"], true);
}

describe("a list wanted whole", () => {
  beforeEach(() => Object.assign(world, { slots: [], asked: 0 }));

  it("asks its third page when the second came between two drawings", () => {
    drawWith(1);
    drawWith(2);
    drawWith(3);
    expect(world.asked).toBe(2);
  });

  it("asks nothing while a page is read, nor after one failed", () => {
    drawWith(1, { isFetching: true });
    drawWith(1, { isError: true });
    expect(world.asked).toBe(0);
  });
});
