// A surface that draws by rights follows the account's entry alone: another
// read landing is no reason to draw it again, and the cache emptied is — the
// observer behind it would go on reading an entry the cache no longer holds.
//
// No renderer that can update is installed, so what the hook subscribes to is
// taken from React and exercised against a real cache.
import { createElement, type useSyncExternalStore } from "react";
import { renderToString } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { accountQuery, useRights } from "./account";

type Store = Parameters<typeof useSyncExternalStore>;

const followed = vi.hoisted(() => [] as unknown[]);

vi.mock("react", async (original) => {
  const react = await original<typeof import("react")>();
  return {
    ...react,
    useSyncExternalStore: (subscribe: Store[0], read: Store[1], onServer?: Store[2]) => {
      followed.push([subscribe, read]);
      return react.useSyncExternalStore(subscribe, read, onServer ?? read);
    },
  };
});

// The cache tells its listeners on a later task.
const told = () => new Promise((resolve) => setTimeout(resolve, 0));

/** Draws nothing, by rights. */
function Surface(): null {
  useRights();
  return null;
}

describe("a surface that draws by rights", () => {
  it("is told of the account's entry alone, the cache emptied included", async () => {
    const client = new QueryClient();
    client.setQueryData(accountQuery.queryKey, { id: "a", role: { kind: "ordinary", rights: [] }, forbidden: [] });
    renderToString(createElement(QueryClientProvider, { client }, createElement(Surface)));
    expect(followed).toHaveLength(1);
    const [subscribe, read] = followed[0] as [Store[0], Store[1]];
    const changed = vi.fn();
    const stop = subscribe(changed);
    await told();
    changed.mockClear();
    const entry = read();

    client.setQueryData(["/api/v1/system/disks"], []);
    await told();
    expect(changed).not.toHaveBeenCalled();

    client.clear();
    await told();
    expect(changed).toHaveBeenCalled();
    expect(read()).not.toBe(entry);
    stop();
  });
});
