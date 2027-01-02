// An installed application is updated on demand; a tab still updates itself.
//
// WHAT MAKES THIS NON-VACUOUS. The discipline is driven over a stand-in service worker container whose
// registration holds a WAITING worker (or none), a host that answers `/build.json`, and a display mode
// the way a browser reports it. What is read is what LEFT: whether the waiting worker was asked to take
// over, whether the page reloaded, and what the install state says waits — for the same inputs, once as
// a tab (the control: it applies by itself) and once installed (it does not, until it is asked).
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

declare const __BUILD_ID__: string;

type Registration = {
  waiting: { postMessage: ReturnType<typeof vi.fn> } | null;
  update: () => Promise<void>;
  addEventListener: (type: string, listener: () => void) => void;
};

let reload: ReturnType<typeof vi.fn>;
let waiting: { postMessage: ReturnType<typeof vi.fn> };
let registration: Registration;
let containerListeners: Record<string, () => void>;
/** The build the host answers now: a test moves it under an open page. */
let servedNow: string;

/**
 * Stands up one browser, one worker container and one host answering `served` as its build.
 *
 * @param options The display mode, the served build, whether a worker waits, and the build this session
 *     already reloaded for (`remembered`), if any.
 */
function world(options: { standalone: boolean; served: string; hasWaiting: boolean; remembered?: string }): void {
  reload = vi.fn();
  servedNow = options.served;
  containerListeners = {};
  waiting = { postMessage: vi.fn() };
  registration = {
    waiting: options.hasWaiting ? waiting : null,
    update: async () => {},
    addEventListener: () => {},
  };
  const container = {
    controller: { postMessage: vi.fn() },
    getRegistration: async () => registration,
    addEventListener: (type: string, listener: () => void) => {
      containerListeners[type] = listener;
    },
  };
  vi.stubGlobal("navigator", { serviceWorker: container, userAgent: "x", platform: "x", maxTouchPoints: 0 });
  vi.stubGlobal("window", { matchMedia: () => ({ matches: options.standalone }), name: "" });
  vi.stubGlobal("document", { addEventListener: () => {}, visibilityState: "visible", querySelector: () => null, querySelectorAll: () => [] });
  vi.stubGlobal("location", { reload });
  vi.stubGlobal("sessionStorage", { getItem: () => options.remembered ?? null, setItem: () => {} });
  vi.stubGlobal("setInterval", () => 0);
  vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ build: servedNow }), { status: 200 }));
}

/** Boots the discipline and lets its first check settle. */
async function boot() {
  const discipline = await import("./worker-registration");
  const install = await import("./install-state");
  discipline.installUpdateDiscipline();
  await new Promise((settle) => setTimeout(settle, 20));
  return install;
}

beforeEach(() => vi.resetModules());
afterEach(() => vi.unstubAllGlobals());

describe("a tab", () => {
  it("asks the waiting worker to take over by itself — the control", async () => {
    world({ standalone: false, served: __BUILD_ID__, hasWaiting: true });
    const install = await boot();
    expect(waiting.postMessage).toHaveBeenCalledWith("skip-waiting");
    expect(install.installFace()).not.toBe("update");
  });

  it("reloads by itself on a swap — the control", async () => {
    world({ standalone: false, served: __BUILD_ID__, hasWaiting: true });
    await boot();
    containerListeners.controllerchange();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("reloads by itself into a newer build when no worker waits", async () => {
    world({ standalone: false, served: "a-newer-build", hasWaiting: false });
    await boot();
    expect(reload).toHaveBeenCalledTimes(1);
  });
});

describe("a server that changed under an open page", () => {
  /** Says what the live stream's hello says: the commit the server runs. */
  async function hello(commit: string): Promise<void> {
    const { reportCondition } = await import("../lib/relay-condition");
    reportCondition({ condition: "connected", buildCommit: commit });
    await new Promise((settle) => setTimeout(settle, 20));
  }

  it("is checked at the reconnection that says it, and the tab reloads into it", async () => {
    world({ standalone: false, served: __BUILD_ID__, hasWaiting: false });
    await boot();
    await hello("before");
    servedNow = "a-newer-build";
    const { reportCondition } = await import("../lib/relay-condition");
    reportCondition({ condition: "reconnecting" });
    expect(reload).not.toHaveBeenCalled();
    await hello("after");
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("checks nothing at a reconnection to the same version — the control", async () => {
    world({ standalone: false, served: __BUILD_ID__, hasWaiting: false });
    await boot();
    await hello("before");
    const asked = vi.spyOn(registration, "update");
    await hello("before");
    expect(asked).not.toHaveBeenCalled();
  });

  it("reloads nothing when the interface served is the one that runs", async () => {
    world({ standalone: false, served: __BUILD_ID__, hasWaiting: false });
    await boot();
    await hello("before");
    await hello("after");
    expect(reload).not.toHaveBeenCalled();
  });

  it("only says so in an installed application", async () => {
    world({ standalone: true, served: __BUILD_ID__, hasWaiting: false });
    const install = await boot();
    await hello("before");
    servedNow = "a-newer-build";
    await hello("after");
    expect(reload).not.toHaveBeenCalled();
    expect(install.installFace()).toBe("update");
  });
});

// The former version put back at this address answers every page with its own, `/build.json` included, and nothing under
// `/api/v1`: the page left open said for good that it was no longer up to date (played with the two builds, 2027-01-02).
describe("another application served at this address", () => {
  /** What the host answers from now on: a page at every address, and the given status for this application's health. */
  function anotherPage(health: number): void {
    vi.stubGlobal("fetch", async (address: string) => (address === "/api/v1/health"
      ? new Response(null, { status: health })
      : new Response("<!doctype html>", { status: 200, headers: { "Content-Type": "text/html" } })));
  }

  it.each([["a tab", false], ["an installed application", true]])("reloads %s into it, once", async (_name, standalone) => {
    world({ standalone, served: __BUILD_ID__, hasWaiting: true });
    anotherPage(404);
    await boot();
    expect(reload).toHaveBeenCalledTimes(1);
    containerListeners.controllerchange();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("is followed again when it is put back a second time in the same page's life", async () => {
    const kept = new Map<string, string>();
    /** One document of the tab: a reload begins another, over the same memory. */
    async function opened(former: boolean): Promise<void> {
      vi.resetModules();
      world({ standalone: false, served: __BUILD_ID__, hasWaiting: false });
      vi.stubGlobal("sessionStorage", {
        getItem: (key: string) => kept.get(key) ?? null,
        setItem: (key: string, value: string) => void kept.set(key, value),
        removeItem: (key: string) => void kept.delete(key),
      });
      if (former) anotherPage(404);
      await boot();
    }
    await opened(true);
    expect(reload).toHaveBeenCalledTimes(1);
    await opened(true);
    expect(reload, "not twice for the same change").not.toHaveBeenCalled();
    await opened(false);
    await opened(true);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("is not one where this application's server still answers, or nobody does", async () => {
    for (const health of [200, 502]) {
      vi.resetModules();
      world({ standalone: true, served: __BUILD_ID__, hasWaiting: false });
      anotherPage(health);
      await boot();
      expect(reload, `health ${health}`).not.toHaveBeenCalled();
    }
  });
});

describe("a tab under a person's hand", () => {
  it("neither swaps nor reloads while a field is being typed in", async () => {
    world({ standalone: false, served: "a-newer-build", hasWaiting: true });
    vi.stubGlobal("document", {
      addEventListener: () => {}, visibilityState: "visible", activeElement: { tagName: "INPUT", type: "text" },
    });
    await boot();
    containerListeners.controllerchange();
    expect(waiting.postMessage).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();
  });
});

describe("an installed application", () => {
  it("leaves a waiting worker waiting, and says an update is there", async () => {
    world({ standalone: true, served: __BUILD_ID__, hasWaiting: true });
    const install = await boot();
    expect(waiting.postMessage).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();
    expect(install.installFace()).toBe("update");
  });

  it("activates the waiting worker when it is asked to", async () => {
    world({ standalone: true, served: __BUILD_ID__, hasWaiting: true });
    const install = await boot();
    install.applyUpdate();
    expect(waiting.postMessage).toHaveBeenCalledWith("skip-waiting");
  });

  it("says an update is there when the host serves a newer build, and reloads only when asked", async () => {
    world({ standalone: true, served: "a-newer-build", hasWaiting: false });
    const install = await boot();
    expect(reload).not.toHaveBeenCalled();
    expect(install.installFace()).toBe("update");
    install.applyUpdate();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("reloads on the person's word even when this session already reloaded for that build", async () => {
    world({ standalone: true, served: "a-newer-build", hasWaiting: false, remembered: "a-newer-build" });
    const install = await boot();
    expect(install.installFace()).toBe("update");
    install.applyUpdate();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("does not reload under the person's hands when a worker swaps without being asked", async () => {
    world({ standalone: true, served: __BUILD_ID__, hasWaiting: true });
    await boot();
    containerListeners.controllerchange();
    expect(reload).not.toHaveBeenCalled();
  });

  it("reloads on the swap the person asked for", async () => {
    world({ standalone: true, served: __BUILD_ID__, hasWaiting: true });
    const install = await boot();
    install.applyUpdate();
    containerListeners.controllerchange();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("still offers the update when the person keeps the page at the browser's question", async () => {
    world({ standalone: true, served: __BUILD_ID__, hasWaiting: true });
    const install = await boot();
    install.applyUpdate();
    // THE BROWSER ASKS ABOUT UNSAVED CHANGES and the person stays: the reload asked never happens.
    containerListeners.controllerchange();
    expect(install.installFace()).toBe("update");
    install.applyUpdate();
    expect(reload).toHaveBeenCalledTimes(2);
  });

  it("says nothing waits when the running build is the served one", async () => {
    world({ standalone: true, served: __BUILD_ID__, hasWaiting: false });
    const install = await boot();
    expect(install.installFace()).toBe("none");
  });
});
