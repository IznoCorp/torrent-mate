// The device's line under a deployment with, and without, a Web push configuration.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it } from "vitest";
import i18next from "../../i18n";
import { NotificationsSection } from "./notifications-section";
import { poseDevice } from "./push-device";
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

/**
 * The section's markup over one answer of the web configuration, on a device not asked yet.
 *
 * @param web The configuration the server answers, or null for none.
 * @returns The rendered markup.
 */
function markup(web: components["schemas"]["PushWebConfiguration"] | null): string {
  void i18next.changeLanguage("fr");
  poseDevice({ environment: ASKABLE, answer: "granted" });
  const client = new QueryClient();
  client.setQueryData(["/api/v1/notifications/preferences"], { preferences: [{ type: "account.sign_in", enabled: true }] });
  client.setQueryData(["/api/v1/notifications/web-config"], { web });
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(NotificationsSection)));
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
