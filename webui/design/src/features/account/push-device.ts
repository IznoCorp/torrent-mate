// This device and the push channel, as Profil's « Notifications » section says it (F-3).
//
// THE DEVICE'S LINE NAMES ONE OF SEVEN SUPPORTS. `unavailable` comes first and from the server: the
// deployment holds no Web push configuration, so no device can obtain a token here. `unregistered` is
// a granted permission with no registration behind it. The other five are read off `pushSupport`: granted here, not yet asked (`unasked` — the browser's `default`
// permission, renamed so no source reads like a comparison with the Default role; the one support
// « Activer » is offered on, since a browser never asks twice),
// refused, an iPhone that must install the application first, a browser with no push at all.
//
// A PERMISSION IS NOT A REGISTRATION. The browser grants before the token is obtained and posted, and
// either can fail: the line says « granted » only where a registration SUCCEEDED, remembered on this
// browser with the account it was made for — a token moves to the account that registers it last, so
// another account reads `unregistered` and is offered the press. Pressed with the permission held,
// it asks nothing and registers.
//
// « ACTIVER » IS THE PERMISSION FLOW OF `lib/push-registration.ts`, unchanged: the permission is
// asked first, inside the press (iOS), then the token is obtained and handed to
// `registerPushDevice`. The configuration is the one `readPushConfiguration` serves, read before the
// line offers the press — a read made inside it would lose the gesture — and the token is Firebase's.
// Where the mocks answer there is no Firebase project behind the configuration: the stand-in SDK
// obtains it there, and in no build that reaches a server.
//
// A NAMED STATE POSES THE DEVICE — its environment and the answer its permission prompt gives —
// because a headless browser has one device only, and its supports are as many devices.
import { HELD, send } from "../../lib/query-client";
import {
  applicationRegistration,
  currentEnvironment,
  firebaseSdk,
  pushSupport,
  registerPush,
  type FcmWebConfig,
  type MessagingSdk,
  type PushDeps,
  type PushEnvironment,
} from "../../lib/push-registration";
import type { components } from "../../contract/types";

/** What the device's line says. */
export type DeviceSupport =
  | "granted"
  | "unregistered"
  | "unasked"
  | "denied"
  | "needs-install"
  | "unsupported"
  | "unavailable";

type Platform = components["schemas"]["PushDevice"]["platform"];

/** The Web push configuration as `readPushConfiguration` serves it. */
export type ServedPushConfiguration = components["schemas"]["PushWebConfiguration"];

/** What obtains a device's token: the SDK, and the worker registration it is bound to. */
export type PushChannel = Pick<PushDeps, "sdk" | "registration">;

/**
 * A device a named state poses: its environment, what its permission prompt answers, and whether it
 * is registered — it is unless the pose says otherwise.
 */
export type PosedDevice = { environment: PushEnvironment; answer: NotificationPermission; registered?: boolean };

/** Where this browser remembers the account its last successful registration was made for. */
const REGISTERED_KEY = "tm-push-registered";

/** The line's word for each permission the browser reports. */
const SUPPORT_OF_PERMISSION: Readonly<Record<NotificationPermission, DeviceSupport>> = {
  default: "unasked",
  granted: "granted",
  denied: "denied",
};

let posed: PosedDevice | null = null;
let generation = 0;

/**
 * Poses the device a named state shows, until the next state clears it.
 *
 * @param device The device, or null for the browser's own.
 */
export function poseDevice(device: PosedDevice | null): void {
  posed = device;
  generation += 1;
}

/**
 * Which device is posed, as a number that moves at every pose — the line is keyed by it, so a
 * page left mounted between two states draws the second device rather than the first's flow.
 *
 * @returns The pose's generation.
 */
export function poseGeneration(): number {
  return generation;
}

/**
 * This device's environment — the posed one, else the browser's.
 *
 * @returns The environment `pushSupport` reads.
 */
function environment(): PushEnvironment {
  return posed?.environment ?? currentEnvironment();
}

/**
 * What the device's line says, from what the device can do.
 *
 * @param env The device's environment.
 * @returns Its support, in the line's five words.
 */
export function deviceSupport(env: PushEnvironment = environment()): DeviceSupport {
  const support = pushSupport(env);
  if (support.kind !== "available") return support.kind;
  return SUPPORT_OF_PERMISSION[support.permission];
}

/**
 * Whether this device holds a registration of the account's that succeeded.
 *
 * @param account The signed-in account's id.
 * @returns False too where the browser's storage cannot be read: the press is then offered again.
 */
export function registeredHere(account: string): boolean {
  if (posed) return posed.registered ?? true;
  try {
    return localStorage.getItem(REGISTERED_KEY) === account;
  } catch {
    return false;
  }
}

/**
 * Remembers that this device's token was taken for the account.
 *
 * @param account The signed-in account's id.
 */
function rememberRegistration(account: string): void {
  try {
    localStorage.setItem(REGISTERED_KEY, account);
  } catch {
    // Storage refused: the registration stands, and the line offers the press again next time.
  }
}

/**
 * What the device's line says under the served configuration: with none, notifications are
 * unavailable whatever the device can do — a permission granted here reaches no push — and a
 * granted permission is « granted » only on a registered device.
 *
 * @param web The served configuration, or null while the deployment holds none.
 * @param device What the device itself can do.
 * @param registered Whether a registration succeeded here for the account.
 * @returns The line's support.
 */
export function lineSupport(web: ServedPushConfiguration | null, device: DeviceSupport, registered: boolean): DeviceSupport {
  if (web === null) return "unavailable";
  return device === "granted" && !registered ? "unregistered" : device;
}

/**
 * The device's family, as the registration names it.
 *
 * @param env The device's environment.
 * @returns android, ios or desktop.
 */
export function platformOf(env: PushEnvironment): Platform {
  if (/iPhone|iPad|iPod/.test(env.userAgent) || (env.platform === "MacIntel" && env.maxTouchPoints > 1)) return "ios";
  if (/Android/.test(env.userAgent)) return "android";
  return "desktop";
}

// THE PROTOTYPE'S STAND-IN for the Firebase SDK, for the mocks alone: a token per device family,
// the same at every press, as the real SDK returns the token it already holds. Its registration is
// empty, because the harness's host serves no worker.
const PROTOTYPE_CHANNEL: PushChannel = {
  sdk: {
    token: async () => `prototype-token-${platformOf(environment())}`,
    forget: async () => undefined,
  } satisfies MessagingSdk,
  registration: async () => ({}) as ServiceWorkerRegistration,
};

/**
 * What obtains this build's token: Firebase through the application's own worker, or the
 * prototype's stand-in where the mocks answer the registration. The design host builds the mocks
 * in and still sends the registration to v1, so it is not one of them.
 *
 * @param mocked Whether the mocks answer the notification operations.
 * @returns The channel.
 */
export function pushChannel(mocked: boolean = !__DESIGN_HOST__): PushChannel {
  if (__MOCKS_BUILT_IN__ && mocked) return PROTOTYPE_CHANNEL;
  return { sdk: firebaseSdk, registration: applicationRegistration };
}

/**
 * The served configuration as the SDK reads it.
 *
 * @param served The configuration `readPushConfiguration` answered.
 * @returns The same, an absent `authDomain` left out.
 */
function sdkConfiguration(served: ServedPushConfiguration): FcmWebConfig {
  const { authDomain, ...firebase } = served.firebase;
  return { firebase: authDomain ? { ...firebase, authDomain } : firebase, vapidKey: served.vapidKey };
}

/**
 * « Activer sur cet appareil »: asks the permission — called from the press itself — and,
 * granted, registers the device's token for the account.
 *
 * @param web The served configuration, already read.
 * @param account The signed-in account's id, remembered once the registration succeeds.
 * @param channel What obtains the token.
 * @returns The device's support once the flow has ended.
 * @throws The SDK's failure to obtain a token, the server's refusal of it, or an Error when the
 *     request could not leave and was only held.
 */
export async function enablePush(
  web: ServedPushConfiguration,
  account: string,
  channel: PushChannel = pushChannel(),
): Promise<DeviceSupport> {
  const env = environment();
  const outcome = await registerPush(
    sdkConfiguration(web),
    async (token) => {
      const answer = await send("POST", "/api/v1/notifications/devices", { token, platform: platformOf(env) });
      if (answer === HELD) throw new Error("the registration is held, not yet taken by the server");
      rememberRegistration(account);
    },
    {
      ...channel,
      requestPermission: () => (posed ? Promise.resolve(posed.answer) : Notification.requestPermission()),
      permission: () => (posed ? posed.answer : Notification.permission),
      environment,
    },
  );
  return outcome === "on" ? "granted" : "denied";
}
