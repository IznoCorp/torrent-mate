// The device's line under a deployment with, and without, a Web push configuration; while that read has not
// answered or has failed; and on a device whose permission is granted with no registration.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it } from "vitest";
import i18next from "../../i18n";
import { NotificationsSection } from "./notifications-section";
import { poseDevice, type PosedDevice } from "./push-device";
import type { PushEnvironment } from "../../lib/push-registration";
import type { components } from "../../contract/types";

const ASKABLE: PushEnvironment = {
  userAgent: "Mozilla/5.0 (Linux; Android 15; Pixel 9) Mobile",
  platform: "Linux armv8l",
  maxTouchPoints: 5,
  standalone: true,
  hasNotification: true,
  hasPushManager: true,
  hasServiceWorker: true,
  permission: "default",
};

const SERVED: components["schemas"]["PushWebConfiguration"] = {
  firebase: { apiKey: "served-key", authDomain: null, projectId: "served-project", messagingSenderId: "42", appId: "served-app" },
  vapidKey: "served-vapid",
};

const CONFIGURATION_KEY = ["/api/v1/notifications/web-config"];

/**
 * A cache holding the account and its switches, and nothing of the web configuration.
 *
 * @returns The client; a failed read stays failed when the section mounts.
 */
function signedIn(): QueryClient {
  const client = new QueryClient({ defaultOptions: { queries: { retryOnMount: false } } });
  client.setQueryData(["/api/v1/auth/me"], { id: "account-1" });
  client.setQueryData(["/api/v1/notifications/preferences"], { preferences: [{ type: "account.sign_in", enabled: true }] });
  return client;
}

/**
 * The section's markup over a cache, on a posed device.
 *
 * @param client The cache the section reads.
 * @param device The device: by default one not asked yet.
 * @returns The rendered markup.
 */
function render(client: QueryClient, device: PosedDevice = { environment: ASKABLE, answer: "granted" }): string {
  void i18next.changeLanguage("fr");
  poseDevice(device);
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(NotificationsSection, { onDeviceKnown: () => undefined })));
}

/**
 * The section's markup over one answer of the web configuration.
 *
 * @param web The configuration the server answers, or null for none.
 * @param device The posed device, if not the one not asked yet.
 * @returns The rendered markup.
 */
function markup(web: components["schemas"]["PushWebConfiguration"] | null, device?: PosedDevice): string {
  const client = signedIn();
  client.setQueryData(CONFIGURATION_KEY, { web });
  return render(client, device);
}

describe("the device's line", () => {
  afterEach(() => poseDevice(null));

  it("says notifications are unavailable, and offers no press, while no configuration is served", () => {
    const html = markup(null);
    expect(html).toContain('data-support="unavailable"');
    expect(html).toContain("Indisponibles"); // french-ok: the chip the line must show
    expect(html).not.toContain('data-part="profile/push-enable"');
  });

  it("offers « Activer » once a configuration is served", () => {
    const html = markup(SERVED);
    expect(html).toContain('data-support="unasked"');
    expect(html).toContain('data-part="profile/push-enable"');
  });
});

describe("the device's line before the configuration is read", () => {
  afterEach(() => poseDevice(null));

  it("claims nothing while the read has not answered", () => {
    const html = render(signedIn());
    expect(html).toContain('data-part="profile/push-device"');
    expect(html).not.toContain("data-support");
    expect(html).not.toContain("Indisponibles"); // french-ok: the chip no unread configuration may claim
    expect(html).not.toContain('data-part="profile/push-enable"');
  });

  it("says the read failed", async () => {
    const client = signedIn();
    await client.prefetchQuery({ queryKey: CONFIGURATION_KEY, queryFn: () => Promise.reject(new Error("refused")), retry: false });
    const html = render(client);
    expect(html).toContain("La configuration des notifications n&#x27;a pas pu être lue"); // french-ok: the sentence of a failed read
    expect(html).not.toContain("data-support");
    expect(html).not.toContain('data-part="profile/push-enable"');
  });
});

describe("the device's line on a granted permission", () => {
  afterEach(() => poseDevice(null));
  const GRANTED: PushEnvironment = { ...ASKABLE, permission: "granted" };

  it("never reads as enabled without a registration, and offers the press", () => {
    const html = markup(SERVED, { environment: GRANTED, answer: "granted", registered: false });
    expect(html).toContain('data-support="unregistered"');
    expect(html).not.toContain("Notifications activées"); // french-ok: the chip an unregistered device must not show
    expect(html).toContain('data-part="profile/push-enable"');
  });

  it("reads as enabled once registered", () => {
    const html = markup(SERVED, { environment: GRANTED, answer: "granted", registered: true });
    expect(html).toContain('data-support="granted"');
    expect(html).not.toContain('data-part="profile/push-enable"');
  });
});

describe("the section while the switches are being read", () => {
  afterEach(() => poseDevice(null));

  /**
   * The section's markup for an account whose switches are not read yet.
   *
   * @param rights The rights its role carries.
   * @returns The rendered markup.
   */
  function awaiting(rights: string[]): string {
    const client = new QueryClient();
    client.setQueryData(["/api/v1/auth/me"], { id: "account-1", role: { id: "one", kind: "ordinary", rights }, forbiddenWrites: [] });
    return render(client);
  }

  it("keeps the room of each type the account's rights receive, as placeholders and never as switches", () => {
    const html = awaiting(["system.view"]);
    expect(html).toContain('data-state="loading"');
    // THE FOUR OF « Système », and the account's own sign-ins.
    expect(html.match(/data-part="profile\/notification-awaited"/g)).toHaveLength(5);
    expect(html).not.toContain('data-part="switch"');
    const read = html.replace(/<div class="invisible">.*?<\/div>(?=<\/div>)/gs, "");
    expect(read).not.toContain(i18next.t("notifications.types.account.sign_in.label"));
  });

  it("keeps one row where the role receives nothing but its own sign-ins", () => {
    expect(awaiting([]).match(/data-part="profile\/notification-awaited"/g)).toHaveLength(1);
  });

  it("draws no placeholder once the switches are read", () => {
    expect(render(signedIn())).not.toContain('data-part="profile/notification-awaited"');
  });
});

describe("the night, said on the page", () => {
  afterEach(() => poseDevice(null));

  it("says what waits and the three emergencies that do not, with nothing to set", () => {
    const html = markup(SERVED);
    const said = html.split('data-part="profile/notifications-night"')[1]?.split("</p>")[0] ?? "";
    for (const named of ["22\u00a0h", "8\u00a0h\u00a030", "moteur arrêté", "partage rompu", "connexion à votre compte"]) { // french-ok: the sentence's facts
      expect(said).toContain(named);
    }
    expect(said).not.toContain("<button");
  });
});
