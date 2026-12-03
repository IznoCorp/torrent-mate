// What the device's line says, from what the device can do, and which SDK obtains its token.
import { afterEach, describe, expect, it, vi } from "vitest";
import { deviceSupport, enablePush, lineSupport, platformOf, poseDevice, pushChannel } from "./push-device";
import { firebaseSdk, type MessagingSdk, type PushEnvironment } from "../../lib/push-registration";
import type { components } from "../../contract/types";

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
    expect(lineSupport(null, "granted")).toBe("unavailable");
    expect(lineSupport(null, "unasked")).toBe("unavailable");
    expect(lineSupport(null, "needs-install")).toBe("unavailable");
  });

  it("says the device's own support once a configuration is served", () => {
    expect(lineSupport(SERVED, deviceSupport(ANDROID))).toBe("unasked");
    expect(lineSupport(SERVED, deviceSupport(IPHONE_TAB))).toBe("needs-install");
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

    await expect(enablePush(SERVED, channel)).resolves.toBe("granted");

    expect(token.mock.calls[0][0]).toEqual({
      firebase: { apiKey: "served-key", projectId: "served-project", messagingSenderId: "42", appId: "served-app" },
      vapidKey: "served-vapid",
    });
    expect(posted).toEqual([{ token: "fcm-token", platform: "android" }]);
  });
});
