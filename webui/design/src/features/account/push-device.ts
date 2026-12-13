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
// another account reads `unregistered` until its own registration is taken: by the press, or by the
// check below on a browser still subscribed. Pressed with the permission held, it asks nothing and
// registers.
//
// THE MEMORY IS CHECKED, NOT TRUSTED. A subscribed device's token is re-sent at the application's start
// (`installPushRefresh`), and by Profil when it loads and when the permission moves
// (`refreshRegistration`): taken, the mark is written again; with no subscription, no token or no answer
// from the server, it is cleared and the press is offered.
//
// A SIGN-OUT SILENCES THE DEVICE, AND THE NEXT SIGN-IN GIVES IT BACK. The server stops sending to a
// device whose session ended. A sign-out also unregisters the worker, which takes the push subscription
// with it, so the sign-out keeps which account's device this browser was (`rememberSignedOut`): at that
// account's next opening, and only with the permission still held, the device is registered again with
// nothing asked. A browser that lost the permission too is left to « Activer ».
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
import type { QueryClient } from "@tanstack/react-query";
import { HELD, read, send, sharedQueryClient } from "../../lib/query-client";
import {
  applicationRegistration,
  currentEnvironment,
  firebaseSdk,
  pushSupport,
  refreshPush,
  registerPush,
  unregisterPush,
  type FcmWebConfig,
  type MessagingSdk,
  type PushDeps,
  type PushEnvironment,
} from "../../lib/push-registration";
import type { components } from "../../contract/types";
import { accountQuery } from "./queries";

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

/** Where this browser remembers the account whose registered device a sign-out silenced. */
const SIGNED_OUT_KEY = "tm-push-signed-out";

/** How long a sign-out waits for this device's push to be taken away before it goes on without. */
const REVOKE_BUDGET_MS = 3000;

/** The line's word for each permission the browser reports. */
const SUPPORT_OF_PERMISSION: Readonly<Record<NotificationPermission, DeviceSupport>> = {
  default: "unasked",
  granted: "granted",
  denied: "denied",
};

let posed: PosedDevice | null = null;
let generation = 0;
// The re-sends under way, by account and permission: the start's and Profil's meet when the application
// opens on Profil, and two of them could leave the memory saying what the later one did not.
const resending = new Map<string, Promise<void>>();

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
    localStorage.removeItem(SIGNED_OUT_KEY);
  } catch {
    // Storage refused: the registration stands, and the line offers the press again next time.
  }
}

/** Forgets the registration: nothing says any more that the server holds this device's token. */
function forgetRegistration(): void {
  try {
    localStorage.removeItem(REGISTERED_KEY);
  } catch {
    // Storage refused: nothing could be read back from it either.
  }
}

/** Keeps, as a sign-out begins, which account's registered device this browser was. */
export function rememberSignedOut(): void {
  try {
    const account = localStorage.getItem(REGISTERED_KEY);
    if (account !== null) localStorage.setItem(SIGNED_OUT_KEY, account);
  } catch {
    // Storage refused: no registration was remembered either, and Profil offers the press.
  }
}

/**
 * Whether a sign-out silenced this browser's device for the account, and nothing has registered it since.
 *
 * @param account The signed-in account's id.
 * @returns False too where the browser's storage cannot be read.
 */
function silencedBySignOut(account: string): boolean {
  try {
    return localStorage.getItem(SIGNED_OUT_KEY) === account;
  } catch {
    return false;
  }
}

/**
 * Hands one token to the server for the account, and remembers it once taken.
 *
 * @param token The device's token.
 * @param account The signed-in account's id.
 * @param env The device's environment.
 * @throws The server's refusal, or an Error when the request could not leave and was only held.
 */
async function submitToken(token: string, account: string, env: PushEnvironment): Promise<void> {
  const answer = await send("POST", "/api/v1/notifications/devices", { token, platform: platformOf(env) });
  if (answer === HELD) throw new Error("the registration is held, not yet taken by the server");
  rememberRegistration(account);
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
    (token) => submitToken(token, account, env),
    {
      ...channel,
      requestPermission: () => (posed ? Promise.resolve(posed.answer) : Notification.requestPermission()),
      permission: () => (posed ? posed.answer : Notification.permission),
      environment,
    },
  );
  return outcome === "on" ? "granted" : "denied";
}

/**
 * Whether there is a registration to check: a posed device is what its state says, and the
 * prototype's stand-in holds no subscription.
 *
 * @param channel What obtains the token.
 * @returns True on a real device with a real channel.
 */
export function refreshes(channel: PushChannel = pushChannel()): boolean {
  return posed === null && channel !== PROTOTYPE_CHANNEL;
}

/**
 * Re-sends a subscribed device's token for the account, never asking the permission — and registers
 * again the device a sign-out silenced, while the permission is held. Anything short of the server
 * taking it clears the memory of the registration. Asked again for the same account and
 * permission while under way, it answers with the one re-send.
 *
 * @param web The served configuration.
 * @param account The signed-in account's id.
 * @param channel What obtains the token.
 * @param device Reads the device's environment.
 * @throws The SDK's failure to obtain a token, the server's refusal of it, or an Error when the
 *     request could not leave and was only held.
 */
export function refreshRegistration(
  web: ServedPushConfiguration,
  account: string,
  channel: PushChannel = pushChannel(),
  device: () => PushEnvironment = environment,
): Promise<void> {
  if (!refreshes(channel)) return Promise.resolve();
  const key = `${account} ${device().permission}`;
  let done = resending.get(key);
  if (!done) {
    done = resend(web, account, channel, device).finally(() => resending.delete(key));
    resending.set(key, done);
  }
  return done;
}

/**
 * One re-send, as `refreshRegistration` describes it.
 *
 * @param web The served configuration.
 * @param account The signed-in account's id.
 * @param channel What obtains the token.
 * @param device Reads the device's environment.
 */
async function resend(
  web: ServedPushConfiguration,
  account: string,
  channel: PushChannel,
  device: () => PushEnvironment,
): Promise<void> {
  let taken = false;
  const submit = async (token: string): Promise<void> => {
    await submitToken(token, account, device());
    taken = true;
  };
  // THE PERMISSION IS ANSWERED FROM WHAT THE BROWSER HOLDS, never prompted for: neither path below is a
  // gesture.
  const deps: PushDeps = {
    ...channel,
    requestPermission: () => Promise.resolve(device().permission),
    permission: () => device().permission,
    environment: device,
  };
  try {
    // A SILENCED DEVICE HAS NO SUBSCRIPTION LEFT, which `refreshPush` reads as turned off: it is
    // registered anew, which subscribes it.
    if (silencedBySignOut(account) && device().permission === "granted") {
      await registerPush(sdkConfiguration(web), submit, deps);
    } else {
      await refreshPush(sdkConfiguration(web), submit, deps);
    }
  } finally {
    if (!taken) forgetRegistration();
  }
}

/**
 * Re-sends this device's token at the application's start, whichever page it opens on (fcm-push
 * DESIGN § 3.6), and at a sign-in the gate lands without a new start — the server holds the device for
 * the session that sent it: for the signed-in account, under a served Web configuration, never asking.
 *
 * @param client The shared cache.
 */
export function installPushRefresh(client: QueryClient): void {
  if (!refreshes()) return;
  void client
    .fetchQuery(accountQuery)
    .then(async (account) => {
      const { web } = await read<components["schemas"]["PushConfiguration"]>("/api/v1/notifications/web-config");
      if (web) await refreshRegistration(web, account.id);
    })
    // Nothing to say at a start: a failed check has cleared the memory, and Profil offers the press.
    .catch(() => undefined);
}

/**
 * Takes this device's push away as a sign-out begins: the server forgets the token (the device's own
 * `DELETE /notifications/devices/{token}`), then the SDK deletes it.
 *
 * A SIGN-OUT MUST NOT DEPEND ON IT. v1's logout revokes the session's devices too, but a logout that
 * never reaches v1 leaves the subscription live (row 459), so this goes first, while the session still
 * answers. Best-effort — nothing here throws — and bounded: a push service that does not answer
 * (an iPhone in the background) is waited on for `budgetMs` and no longer. Asks nothing of a browser
 * with no remembered registration or no push subscription: the SDK would mint a token only to delete it.
 *
 * @param channel What obtains the token.
 * @param device Reads the device's environment.
 * @param budgetMs How long the sign-out waits for it.
 */
export async function revokeThisDevice(
  channel: PushChannel = pushChannel(),
  device: () => PushEnvironment = environment,
  budgetMs: number = REVOKE_BUDGET_MS,
): Promise<void> {
  if (!refreshes(channel) || !remembersRegistration()) return;
  // WHAT OUTLIVES THE BUDGET MUST NOT ACT: the sign-out has gone on, the session is ending or gone, and a
  // request leaving then would meet a 401 and put « Session expirée » over the sign-in page. The abort
  // stops the requests, and none of them goes through `noticeSession`, so an answer that still arrives
  // tells nobody.
  const lapsed = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const budget = new Promise<void>((resolve) => {
    timer = setTimeout(() => {
      lapsed.abort();
      resolve();
    }, budgetMs);
  });
  await Promise.race([revoke(channel, device, lapsed.signal).catch(() => undefined), budget]);
  clearTimeout(timer);
}

/** Whether this browser remembers a registration that succeeded, for whichever account. */
function remembersRegistration(): boolean {
  try {
    return localStorage.getItem(REGISTERED_KEY) !== null;
  } catch {
    return false;
  }
}

/**
 * The revocation itself, as `revokeThisDevice` describes it.
 *
 * Its requests are plain ones, not `read` and `send`: those hand a 401 to the entry as a lost session,
 * which a sign-out already ends by itself.
 *
 * @param channel What obtains the token.
 * @param device Reads the device's environment.
 * @param signal Aborted once the sign-out stops waiting: nothing is sent after it.
 */
async function revoke(channel: PushChannel, device: () => PushEnvironment, signal: AbortSignal): Promise<void> {
  const registration = await channel.registration();
  if ((await registration.pushManager.getSubscription()) === null) return;
  signal.throwIfAborted();
  const web =
    sharedQueryClient?.getQueryData<components["schemas"]["PushConfiguration"]>(["/api/v1/notifications/web-config"])?.web ??
    (await servedWebConfiguration(signal));
  if (!web) return;
  const deps: PushDeps = {
    ...channel,
    requestPermission: () => Promise.resolve(device().permission),
    permission: () => device().permission,
    environment: device,
  };
  await unregisterPush(
    sdkConfiguration(web),
    async (token) => {
      signal.throwIfAborted();
      const answer = await fetch(`/api/v1/notifications/devices/${encodeURIComponent(token)}`, { method: "DELETE", signal });
      // 404: the server no longer holds the token — what was wanted. The SDK still deletes its own.
      if (!answer.ok && answer.status !== 404) throw new Error(`the device's token was not forgotten: ${answer.status}`);
    },
    deps,
  );
}

/**
 * The served Web push configuration, read without telling the entry of a lost session.
 *
 * @param signal Aborts the read.
 * @returns The configuration, or null while the deployment holds none.
 * @throws An Error when the server does not answer with it.
 */
async function servedWebConfiguration(signal: AbortSignal): Promise<ServedPushConfiguration | null> {
  const answer = await fetch("/api/v1/notifications/web-config", { signal });
  if (!answer.ok) throw new Error(`the Web push configuration was not served: ${answer.status}`);
  return ((await answer.json()) as components["schemas"]["PushConfiguration"]).web ?? null;
}

/**
 * Calls back whenever the browser says the notification permission moved.
 *
 * @param changed Called at each change.
 * @returns Stops listening. A browser that reports no change is never called back.
 */
export function watchPermission(changed: () => void): () => void {
  let status: PermissionStatus | undefined;
  let stopped = false;
  navigator.permissions
    ?.query({ name: "notifications" })
    .then((found) => {
      if (stopped) return;
      status = found;
      status.addEventListener("change", changed);
    })
    .catch(() => undefined);
  return () => {
    stopped = true;
    status?.removeEventListener("change", changed);
  };
}
