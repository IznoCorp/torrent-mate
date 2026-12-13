// What the device's line says, from what the device can do, and which SDK obtains its token.
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  deviceSupport,
  enablePush,
  lineSupport,
  platformOf,
  poseDevice,
  pushChannel,
  refreshRegistration,
  registeredHere,
  rememberSignedOut,
  revokeThisDevice,
} from "./push-device";
import { onSessionLost, onSessionLostBecause } from "../../lib/query-client";
import { firebaseSdk, type MessagingSdk, type PushEnvironment } from "../../lib/push-registration";
import type { components } from "../../contract/types";

// THE OUTBOX KEEPS IN INDEXEDDB, which the suite does not have: a test that needs a request HELD says the
// envelope was kept, and every other call goes to the real `holdBack`.
const held = vi.hoisted(() => ({ holdBack: vi.fn() }));
vi.mock("../../app/outbox", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../app/outbox")>();
  held.holdBack.mockImplementation(actual.holdBack);
  return { ...actual, holdBack: held.holdBack };
});

const ANDROID: PushEnvironment = {
  userAgent: "Mozilla/5.0 (Linux; Android 15; Pixel 9) Mobile",
  platform: "Linux armv8l",
  maxTouchPoints: 5,
  standalone: true,
  hasNotification: true,
  hasPushManager: true,
  hasServiceWorker: true,
  permission: "default",
};
const IPHONE_TAB: PushEnvironment = {
  ...ANDROID,
  userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)",
  platform: "iPhone",
  standalone: false,
};

describe("deviceSupport", () => {
  it("says the permission where push is available", () => {
    expect(deviceSupport({ ...ANDROID, permission: "granted" })).toBe("granted");
    expect(deviceSupport(ANDROID)).toBe("unasked");
    expect(deviceSupport({ ...ANDROID, permission: "denied" })).toBe("denied");
  });

  it("tells an iPhone tab to install before telling it anything is unsupported", () => {
    expect(deviceSupport({ ...IPHONE_TAB, hasPushManager: false })).toBe("needs-install");
  });

  it("says unsupported where an API is missing", () => {
    expect(deviceSupport({ ...ANDROID, hasPushManager: false })).toBe("unsupported");
  });
});

describe("platformOf", () => {
  it("names the device's family", () => {
    expect(platformOf(ANDROID)).toBe("android");
    expect(platformOf(IPHONE_TAB)).toBe("ios");
    expect(platformOf({ ...ANDROID, userAgent: "Mozilla/5.0 (Macintosh)", platform: "MacIntel", maxTouchPoints: 5 }))
      .toBe("ios");
    expect(platformOf({ ...ANDROID, userAgent: "Mozilla/5.0 (X11; Linux x86_64)", maxTouchPoints: 0 })).toBe("desktop");
  });
});

const SERVED: components["schemas"]["PushWebConfiguration"] = {
  firebase: { apiKey: "served-key", authDomain: null, projectId: "served-project", messagingSenderId: "42", appId: "served-app" },
  vapidKey: "served-vapid",
};

describe("lineSupport", () => {
  it("says unavailable while the deployment holds no web configuration, whatever the device can do", () => {
    expect(lineSupport(null, "granted", true)).toBe("unavailable");
    expect(lineSupport(null, "unasked", false)).toBe("unavailable");
    expect(lineSupport(null, "needs-install", false)).toBe("unavailable");
  });

  it("says the device's own support once a configuration is served", () => {
    expect(lineSupport(SERVED, deviceSupport(ANDROID), false)).toBe("unasked");
    expect(lineSupport(SERVED, deviceSupport(IPHONE_TAB), false)).toBe("needs-install");
  });

  it("says a granted permission is enabled only once this device is registered", () => {
    expect(lineSupport(SERVED, "granted", false)).toBe("unregistered");
    expect(lineSupport(SERVED, "granted", true)).toBe("granted");
  });
});

describe("pushChannel", () => {
  it("is Firebase's own SDK outside the mocks", () => {
    expect(pushChannel(false).sdk).toBe(firebaseSdk);
  });

  it("is the stand-in where the mocks answer", () => {
    expect(pushChannel(true).sdk).not.toBe(firebaseSdk);
  });
});

describe("pushChannel by default", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("is Firebase's own SDK on the design host, which sends the registration to v1", () => {
    vi.stubGlobal("__DESIGN_HOST__", true);
    expect(pushChannel().sdk).toBe(firebaseSdk);
  });

  it("is the stand-in in the other builds holding the mocks", () => {
    vi.stubGlobal("__DESIGN_HOST__", false);
    expect(pushChannel().sdk).not.toBe(firebaseSdk);
  });
});

/** A `localStorage` of this test's own: the suite runs with no browser. */
function storage(): Storage {
  const held = new Map<string, string>();
  return {
    getItem: (key: string) => held.get(key) ?? null,
    setItem: (key: string, value: string) => void held.set(key, value),
    removeItem: (key: string) => void held.delete(key),
  } as Storage;
}

describe("registeredHere", () => {
  const channel = (token: MessagingSdk["token"]) => ({
    sdk: { token, forget: async () => undefined },
    registration: async () => ({}) as ServiceWorkerRegistration,
  });

  /**
   * One press on a device that grants, the server answering one status.
   *
   * @param status The status `registerPushDevice` answers.
   * @param token What the SDK does.
   * @returns The press's outcome.
   */
  function press(status: number, token: MessagingSdk["token"] = async () => "fcm-token") {
    poseDevice({ environment: ANDROID, answer: "granted" });
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ ok: status === 200 }), { status }));
    const pressed = enablePush(SERVED, "account-1", channel(token));
    return pressed.finally(() => poseDevice(null));
  }

  afterEach(() => {
    poseDevice(null);
    vi.unstubAllGlobals();
  });

  it("holds for the account whose registration succeeded, and for no other", async () => {
    vi.stubGlobal("localStorage", storage());
    expect(registeredHere("account-1")).toBe(false);
    await press(200);
    expect(registeredHere("account-1")).toBe(true);
    expect(registeredHere("account-2")).toBe(false);
  });

  it("does not hold when the SDK gives no token", async () => {
    vi.stubGlobal("localStorage", storage());
    await expect(press(200, async () => Promise.reject(new Error("no token")))).rejects.toThrow("no token");
    expect(registeredHere("account-1")).toBe(false);
  });

  it("does not hold when the server refuses the token", async () => {
    vi.stubGlobal("localStorage", storage());
    await expect(press(403)).rejects.toBeDefined();
    expect(registeredHere("account-1")).toBe(false);
  });

  it("does not hold while the request is only held for a later send", async () => {
    vi.stubGlobal("localStorage", storage());
    poseDevice({ environment: ANDROID, answer: "granted" });
    // A network that does not answer, and an outbox that keeps the envelope: `send` answers `HELD`.
    vi.stubGlobal("fetch", async () => Promise.reject(new TypeError("Failed to fetch")));
    held.holdBack.mockResolvedValueOnce(true);
    await expect(enablePush(SERVED, "account-1", channel(async () => "fcm-token"))).rejects.toThrow("held");
    expect(held.holdBack).toHaveBeenCalledOnce();
    poseDevice(null);
    expect(registeredHere("account-1")).toBe(false);
  });
});

describe("enablePush", () => {
  afterEach(() => {
    poseDevice(null);
    vi.unstubAllGlobals();
  });

  it("hands the served configuration to the SDK and registers the token it answers", async () => {
    poseDevice({ environment: ANDROID, answer: "granted" });
    const posted: unknown[] = [];
    vi.stubGlobal("fetch", async (_input: unknown, options?: RequestInit) => {
      posted.push(JSON.parse(String(options?.body)));
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    });
    const token = vi.fn<MessagingSdk["token"]>(async () => "fcm-token");
    const channel = { sdk: { token, forget: async () => undefined }, registration: async () => ({}) as ServiceWorkerRegistration };

    await expect(enablePush(SERVED, "account-1", channel)).resolves.toBe("granted");

    expect(token.mock.calls[0][0]).toEqual({
      firebase: { apiKey: "served-key", projectId: "served-project", messagingSenderId: "42", appId: "served-app" },
      vapidKey: "served-vapid",
    });
    expect(posted).toEqual([{ token: "fcm-token", platform: "android" }]);
  });
});

describe("refreshRegistration", () => {
  afterEach(() => vi.unstubAllGlobals());

  /**
   * One load's check, on a granted device already marked as registered.
   *
   * @param subscribed Whether the browser still holds a push subscription.
   * @param fetching What the network answers.
   * @returns The check.
   */
  function check(subscribed: boolean, fetching: () => Promise<Response>) {
    vi.stubGlobal("localStorage", storage());
    localStorage.setItem("tm-push-registered", "account-1");
    vi.stubGlobal("fetch", fetching);
    const registration = { pushManager: { getSubscription: async () => (subscribed ? {} : null) } };
    const channel = {
      sdk: { token: async () => "fcm-token", forget: async () => undefined },
      registration: async () => registration as unknown as ServiceWorkerRegistration,
    };
    return refreshRegistration(SERVED, "account-1", channel, () => ({ ...ANDROID, permission: "granted" }));
  }

  const taken = async () => new Response(JSON.stringify({ ok: true }), { status: 200 });

  it("keeps the memory once the server took the token again", async () => {
    await check(true, taken);
    expect(registeredHere("account-1")).toBe(true);
  });

  it("clears it where the subscription is gone", async () => {
    await check(false, taken);
    expect(registeredHere("account-1")).toBe(false);
  });

  it("clears it where the request is only held for a later send", async () => {
    held.holdBack.mockResolvedValueOnce(true);
    await expect(check(true, async () => Promise.reject(new TypeError("Failed to fetch")))).rejects.toThrow("held");
    expect(registeredHere("account-1")).toBe(false);
  });
});

describe("after a sign-out, which takes the push subscription with the worker", () => {
  afterEach(() => vi.unstubAllGlobals());

  const taken = async () => new Response(JSON.stringify({ ok: true }), { status: 200 });

  /**
   * A browser registered for `account-1`, signed out, then opened again by an account.
   *
   * @param account Who opens it.
   * @param permission What the browser says of the notifications.
   * @param registeredFirst Whether it held a registration when it signed out.
   * @returns The tokens obtained and the prompts made.
   */
  async function reopen(account: string, permission: NotificationPermission, registeredFirst = true) {
    vi.stubGlobal("localStorage", storage());
    if (registeredFirst) localStorage.setItem("tm-push-registered", "account-1");
    rememberSignedOut();
    vi.stubGlobal("fetch", taken);
    const prompted = vi.fn(async () => permission);
    vi.stubGlobal("Notification", { requestPermission: prompted });
    const token = vi.fn<MessagingSdk["token"]>(async () => "fcm-token");
    const registration = { pushManager: { getSubscription: async () => null } };
    const channel = {
      sdk: { token, forget: async () => undefined },
      registration: async () => registration as unknown as ServiceWorkerRegistration,
    };
    await refreshRegistration(SERVED, account, channel, () => ({ ...ANDROID, permission }));
    return { token, prompted };
  }

  it("registers the same account's device again, asking nothing", async () => {
    const { token, prompted } = await reopen("account-1", "granted");
    expect(token).toHaveBeenCalledOnce();
    expect(prompted).not.toHaveBeenCalled();
    expect(registeredHere("account-1")).toBe(true);
  });

  it.each(["default", "denied"] as const)("obtains nothing where the permission reads %s: the press asks", async (permission) => {
    const { token, prompted } = await reopen("account-1", permission);
    expect(token).not.toHaveBeenCalled();
    expect(prompted).not.toHaveBeenCalled();
    expect(registeredHere("account-1")).toBe(false);
  });

  it("registers it at a later opening when an attempt failed", async () => {
    vi.stubGlobal("localStorage", storage());
    localStorage.setItem("tm-push-registered", "account-1");
    rememberSignedOut();
    vi.stubGlobal("fetch", taken);
    const prompted = vi.fn(async () => "granted");
    vi.stubGlobal("Notification", { requestPermission: prompted });
    // The first attempt meets a worker the sign-out unregistered; the next opening has one again.
    const token = vi.fn<MessagingSdk["token"]>(async () => "fcm-token").mockRejectedValueOnce(new Error("no worker"));
    const registration = { pushManager: { getSubscription: async () => null } };
    const channel = {
      sdk: { token, forget: async () => undefined },
      registration: async () => registration as unknown as ServiceWorkerRegistration,
    };
    const opening = () =>
      refreshRegistration(SERVED, "account-1", channel, () => ({ ...ANDROID, permission: "granted" }));

    await expect(opening()).rejects.toThrow("no worker");
    expect(registeredHere("account-1")).toBe(false);
    await opening();

    expect(registeredHere("account-1")).toBe(true);
    expect(prompted).not.toHaveBeenCalled();
  });

  it("registers nothing for another account", async () => {
    const { token } = await reopen("account-2", "granted");
    expect(token).not.toHaveBeenCalled();
  });

  it("registers nothing on a browser that held no registration", async () => {
    const { token } = await reopen("account-1", "granted", false);
    expect(token).not.toHaveBeenCalled();
  });
});

describe("revokeThisDevice, as a sign-out begins", () => {
  afterEach(() => vi.unstubAllGlobals());

  /**
   * A granted device registered for `account-1`, signing out.
   *
   * @param subscribed Whether the browser still holds a push subscription.
   * @param registered Whether this browser remembers a registration.
   * @returns What the network was asked, and what the SDK did.
   */
  async function signOutOf(subscribed = true, registered = true) {
    vi.stubGlobal("localStorage", storage());
    if (registered) localStorage.setItem("tm-push-registered", "account-1");
    const asked: string[] = [];
    vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
      asked.push(`${init.method ?? "GET"} ${path}`);
      const body = path.endsWith("web-config") ? { web: SERVED } : { ok: true };
      return new Response(JSON.stringify(body), { status: 200 });
    });
    const forget = vi.fn<MessagingSdk["forget"]>(async () => undefined);
    const registration = { pushManager: { getSubscription: async () => (subscribed ? {} : null) } };
    const channel = {
      sdk: { token: async () => "fcm token/1", forget },
      registration: async () => registration as unknown as ServiceWorkerRegistration,
    };
    await revokeThisDevice(channel, () => ({ ...ANDROID, permission: "granted" }));
    return { asked, forget };
  }

  it("has the server forget this device's token, then the SDK delete it", async () => {
    const { asked, forget } = await signOutOf();
    expect(asked).toEqual(["GET /api/v1/notifications/web-config", "DELETE /api/v1/notifications/devices/fcm%20token%2F1"]);
    expect(forget).toHaveBeenCalledOnce();
  });

  it("asks nothing of a browser that holds no registration or no subscription: it would mint a token to delete it", async () => {
    expect((await signOutOf(true, false)).asked).toEqual([]);
    const unsubscribed = await signOutOf(false);
    expect(unsubscribed.asked).toEqual([]);
    expect(unsubscribed.forget).not.toHaveBeenCalled();
  });

  it("gives up after its budget when the SDK never answers", async () => {
    vi.stubGlobal("localStorage", storage());
    localStorage.setItem("tm-push-registered", "account-1");
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ web: SERVED }), { status: 200 }));
    const registration = { pushManager: { getSubscription: async () => ({}) } };
    const channel = {
      sdk: { token: () => new Promise<string>(() => undefined), forget: async () => undefined },
      registration: async () => registration as unknown as ServiceWorkerRegistration,
    };
    await expect(revokeThisDevice(channel, () => ({ ...ANDROID, permission: "granted" }), 20)).resolves.toBeUndefined();
  });

  describe("past its budget", () => {
    const lost = vi.fn();
    const because = vi.fn();
    afterEach(() => {
      onSessionLost(() => {});
      onSessionLostBecause(() => {});
      lost.mockClear();
      because.mockClear();
    });

    /**
     * A sign-out whose revoke outlives a 20 ms budget: the 401 a late DELETE meets must reach nobody.
     *
     * @param release Lets the stuck step go once the budget has lapsed.
     * @returns What the network was asked.
     */
    async function outlived(release: "token" | "delete") {
      onSessionLost(lost);
      onSessionLostBecause(because);
      vi.stubGlobal("localStorage", storage());
      localStorage.setItem("tm-push-registered", "account-1");
      const asked: string[] = [];
      let letGo: () => void = () => {};
      const stuck = new Promise<void>((resolve) => (letGo = resolve));
      // THE STUB IGNORES THE SIGNAL: the worst case, a request that answers after it was meant to stop.
      vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
        asked.push(`${init.method ?? "GET"} ${path}`);
        if (path.endsWith("web-config")) return new Response(JSON.stringify({ web: SERVED }), { status: 200 });
        if (release === "delete") await stuck;
        return new Response(JSON.stringify({ code: "auth.required" }), { status: 401 });
      });
      const registration = { pushManager: { getSubscription: async () => ({}) } };
      const channel = {
        sdk: {
          token: async () => {
            if (release === "token") await stuck;
            return "fcm-token";
          },
          forget: async () => undefined,
        },
        registration: async () => registration as unknown as ServiceWorkerRegistration,
      };
      await revokeThisDevice(channel, () => ({ ...ANDROID, permission: "granted" }), 20);
      letGo();
      await new Promise((resolve) => setTimeout(resolve, 30));
      return asked;
    }

    it("sends no DELETE once the sign-out has gone on", async () => {
      expect((await outlived("token")).filter((call) => call.startsWith("DELETE"))).toEqual([]);
      expect(lost).not.toHaveBeenCalled();
    });

    it("tells nobody of the 401 a DELETE in flight meets after the sign-out", async () => {
      await outlived("delete");
      expect(lost).not.toHaveBeenCalled();
      expect(because).not.toHaveBeenCalled();
    });
  });
});
