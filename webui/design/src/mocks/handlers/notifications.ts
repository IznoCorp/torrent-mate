// The account's notification switches and its devices' push tokens (the operator,
// 2026-10-03: « couper les notifications FCM de certains types tout en gardant les autres »).
//
// THE CHOICE IS THE ACCOUNT'S, on all its devices (ruling Q1 A): it is held here, by the
// layer, keyed by the signed-in account — never by the device that made it — so a fresh read
// from any device answers it.
//
// THE READ IS FILTERED BY RIGHTS, server side: a type is offered only to an account holding the
// right that type asks (`x-rights` on the contract's `NotificationType`, held equal to
// `NOTIFICATION_RIGHTS` by `lib/notification-rights.test.ts`), so the page draws what it is answered.
import { DELETE, POST, PUT, GET, field, route, text } from "./shared";
import { refused, type MockRoute } from "../router";
import { signedIn, signedInId } from "../identity";
import { NOTIFICATION_RIGHTS, typesReceivedBy } from "../../lib/notification-rights";
import { mockState } from "../state";
import type { components } from "../../contract/types";

type Schemas = components["schemas"];
type NotificationType = Schemas["NotificationType"];
type Platform = components["schemas"]["PushDevice"]["platform"];

const INVALID = 400;
const FORBIDDEN = 403;
const NOT_FOUND = 404;
const PLATFORMS: readonly Platform[] = ["android", "ios", "desktop"];

// THE WEB CONFIGURATION THE LAYER SERVES (K5-G8): the prototype's stand-in, public-shaped and
// empty of anything real — against the mocks the device side obtains its token from a stand-in SDK.
const PROTOTYPE_WEB: Schemas["PushWebConfiguration"] = {
  firebase: {
    apiKey: "prototype-api-key", authDomain: null, projectId: "prototype-project",
    messagingSenderId: "000000000000", appId: "1:000000000000:web:prototype",
  },
  vapidKey: "prototype-vapid-key",
};

/**
 * The types the signed-in account may receive, in the contract's order.
 *
 * @returns The types whose right it holds.
 */
function receivable(): NotificationType[] {
  return typesReceivedBy(signedIn());
}

/**
 * The types the signed-in account turned off.
 *
 * @returns Its list, created empty on first use.
 */
function turnedOff(): NotificationType[] {
  const held = mockState().notificationsOff;
  return (held[signedInId()] ??= []);
}

/**
 * One type's switch for the signed-in account.
 *
 * @param type The type.
 * @returns The switch as the contract shapes it.
 */
function preference(type: NotificationType) {
  return { type, enabled: !turnedOff().includes(type) };
}

export function notificationRoutes(): MockRoute[] {
  return [
    route("readNotificationPreferences", GET, "/notifications/preferences", () => ({
      preferences: receivable().map(preference),
    })),
    route("updateNotificationPreference", PUT, "/notifications/preferences/{type}", (request) => {
      const type = request.parameters.type as NotificationType;
      if (!(type in NOTIFICATION_RIGHTS)) return refused(INVALID, "no notification type carries that id");
      if (!receivable().includes(type)) return refused(FORBIDDEN, "the account does not hold the right this type asks");
      const enabled = field(request.body, "enabled");
      if (typeof enabled !== "boolean") return refused(INVALID, "enabled is a boolean");
      const off = turnedOff().filter((one) => one !== type);
      if (!enabled) off.push(type);
      mockState().notificationsOff[signedInId()] = off;
      return preference(type);
    }),
    route("registerPushDevice", POST, "/notifications/devices", (request) => {
      const token = text(request.body, "token");
      const platform = text(request.body, "platform") as Platform;
      if (!token || !PLATFORMS.includes(platform)) return refused(INVALID, "a device carries a token and a platform");
      const devices = mockState().pushDevices;
      // THE SAME TOKEN POSTED TWICE IS ONE DEVICE: the start-up refresh posts it again.
      if (!devices.some((one) => one.token === token)) devices.push({ token, platform });
      return { ok: true };
    }),
    route("unregisterPushDevice", DELETE, "/notifications/devices/{token}", (request) => {
      // THE DEVICE IS FORGOTTEN: a token the layer does not hold is a 404, not a silent success.
      const devices = mockState().pushDevices;
      const index = devices.findIndex((one) => one.token === request.parameters.token);
      if (index < 0) return refused(NOT_FOUND, "no device of the account holds that token", "device.unknown");
      devices.splice(index, 1);
      return { ok: true };
    }),
    route("readPushConfiguration", GET, "/notifications/web-config", (): Schemas["PushConfiguration"] => ({
      web: PROTOTYPE_WEB,
    })),
  ];
}
