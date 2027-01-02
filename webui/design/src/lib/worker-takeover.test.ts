// The worker's takeover of v0's, run for real: the SOURCE `sw.js`, its placeholders
// substituted as the build does, over a fake cache storage and fake windows. No test
// runs the two builds in a browser.
import { describe, expect, it, vi } from "vitest";

import catalogue from "../i18n/fr.json";
import english from "../i18n/en.json";
import workerSource from "../../sw.js?raw";
import { pushCatalogues, substituteWorker } from "../../worker-source.mjs";

type Listener = (event: { waitUntil: (p: Promise<unknown>) => void }) => void;
/** One request the worker made: its address, and what it lets the browser's own HTTP cache answer. */
type Asked = { url: string; cache: string };

// Workbox's own naming: the prefix, its version, the registration's scope.
const V0_PRECACHE = "workbox-precache-v2-https://app.example/";
const NEIGHBOUR = "somebody-else-v1";

function bootWorker(names: string[]) {
  const held = new Set(names);
  const listeners: Record<string, Listener> = {};
  const steps: string[] = [];
  const added: Asked[] = [];
  // A navigation the worker asked for is answered by the worker once it is ACTIVE:
  // its promise never settles while `activate` is still being waited for.
  const windows = ["https://app.example/", "https://app.example/library"].map((url) => ({
    url,
    navigate: vi.fn((to: string) => {
      steps.push(`navigate ${to}`);
      return new Promise<never>(() => undefined);
    }),
  }));
  const caches = {
    keys: () => Promise.resolve([...held]),
    delete: (name: string) => {
      steps.push(`delete ${name}`);
      return Promise.resolve(held.delete(name));
    },
    open: () => Promise.resolve({
      add: (asset: string | Asked) => {
        added.push(typeof asset === "string" ? { url: asset, cache: "default" } : asset);
        return Promise.resolve();
      },
    }),
  };
  const self = {
    location: { origin: "https://app.example" },
    addEventListener: (type: string, listener: Listener) => { listeners[type] = listener; },
    skipWaiting: vi.fn(() => Promise.resolve()),
    clients: {
      claim: vi.fn(() => {
        steps.push("claim");
        return Promise.resolve();
      }),
      matchAll: () => Promise.resolve(windows),
    },
  };
  const source = substituteWorker(workerSource, {
    build: "new", shell: ["/", "/vite/index-hash.js"], extras: ["/offline.html"], push: pushCatalogues({ fr: catalogue, en: english }),
  });
  const fetched = vi.fn((_request: unknown, _how?: RequestInit) => Promise.resolve("the server's answer"));
  const request = function (this: Asked, url: string, how?: RequestInit) {
    this.url = url;
    this.cache = how?.cache ?? "default";
  };
  new Function("self", "caches", "fetch", "Request", source)(self, caches, fetched, request);
  const navigate = async (url: string) => {
    let answer: unknown;
    const event = { request: { url, mode: "navigate", method: "GET" }, respondWith: (given: unknown) => { answer = given; } };
    (listeners.fetch as unknown as (event: unknown) => void)(event);
    return await answer;
  };
  const fire = async (type: string) => {
    const pending: Promise<unknown>[] = [];
    listeners[type]!({ waitUntil: (p) => pending.push(p) });
    await Promise.all(pending);
  };
  return { self, held, windows, steps, added, fetched, navigate, install: () => fire("install"), activate: () => fire("activate") };
}

describe("a worker installed over v0's", () => {
  it("does not wait for the page to ask", async () => {
    const worker = bootWorker([V0_PRECACHE]);
    await worker.install();
    expect(worker.self.skipWaiting).toHaveBeenCalled();
  });

  it("deletes v0's caches, claims, then reloads each open page once", async () => {
    const worker = bootWorker([V0_PRECACHE, "tm-shell-old", "tm-shell-new", NEIGHBOUR]);
    await worker.install();
    await worker.activate();

    expect([...worker.held].sort()).toEqual([NEIGHBOUR, "tm-shell-new"]);
    for (const page of worker.windows) {
      expect(page.navigate).toHaveBeenCalledTimes(1);
      expect(page.navigate).toHaveBeenCalledWith(page.url);
    }
    // The reload comes last: a page reloaded before v0's cache is gone could still be answered by it.
    expect(worker.steps.indexOf(`delete ${V0_PRECACHE}`)).toBeLessThan(worker.steps.indexOf("claim"));
    expect(worker.steps.indexOf("claim")).toBeLessThan(worker.steps.indexOf(`navigate ${worker.windows[0]!.url}`));
  });
});

describe("a worker installed without v0's cache", () => {
  it("waits for the reader, and reloads no page", async () => {
    const worker = bootWorker(["tm-shell-old", NEIGHBOUR]);
    await worker.install();
    await worker.activate();

    expect(worker.self.skipWaiting).not.toHaveBeenCalled();
    for (const page of worker.windows) expect(page.navigate).not.toHaveBeenCalled();
    expect(worker.self.clients.claim).toHaveBeenCalled();
    expect([...worker.held]).toEqual([NEIGHBOUR]);
  });
});

// v0's server dates its pages and says nothing of how long they hold: a browser then keeps one for a tenth of its age,
// days for a build of a month. Asked again through that cache, the page v1 had just reloaded was v0's own sign-in page,
// over a server that answers none of its requests (played with the two real builds, 2027-01-02).
describe("what the browser kept of v0's pages over HTTP", () => {
  it("never answers a page: the server is asked", async () => {
    const worker = bootWorker([]);
    await expect(worker.navigate("https://app.example/acquisition")).resolves.toBe("the server's answer");
    expect(worker.fetched).toHaveBeenCalledWith(expect.objectContaining({ mode: "navigate" }), { cache: "reload" });
  });

  it("never becomes the shell kept for offline, the bundles alone being the same bytes for good", async () => {
    const worker = bootWorker([V0_PRECACHE]);
    await worker.install();
    expect(worker.added).toEqual([
      { url: "/", cache: "reload" },
      { url: "/vite/index-hash.js", cache: "default" },
      { url: "/offline.html", cache: "reload" },
    ]);
  });
});
