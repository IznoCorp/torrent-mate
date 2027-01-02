// « Notifications », in Profil — the account's switches, one per type, under this device's line.
//
// The operator, 2026-10-03: « il faudra une gestion des canaux, des canaux de notification, de
// façon à pouvoir couper les notifications FCM de certains types tout en gardant les autres. »
// His rulings the same day: the switches are the ACCOUNT'S, on all its devices (Q1 A), and they
// live here, under the device's line, for every account that receives pushes (Q2 A).
//
// THE TYPES ARE THE SERVER'S ANSWER: it offers only those the account's rights receive, so the
// section draws what it reads — and an account offered none is shown no section at all.
//
// UNTIL IT ANSWERS, THE SECTION KEEPS ITS ROOM: « Se déconnecter » stands under it, and a thousand
// pixels landing as a finger came down took the button away from it. The rows awaited are the types the
// account's rights receive (`lib/notification-rights.ts`), as placeholders; nothing of them is claimed.
//
// A ROW'S LABEL LEADS AND ITS LINE FOLLOWS, MUTED — the weight of « Votre session »'s rows, not
// the key-value row's own, which mutes its first span.
//
// THE WRITES CARRY NO RIGHT (the operator, 2026-10-03: « tout le monde à le droit de changer les
// notifications de son propre compte, ça n'a pas de sens de mettre ça sous un droit »): every
// account offered a type has pressable switches and « Activer ». The read-only instance's server
// still refuses a write; a refusal is SAID, and the switch returns to the server's truth.
//
// THE DEVICE'S LINE COMES FIRST because it says whether the switches below reach THIS device;
// they are drawn whatever it says, since a choice holds on the account's other devices.
//
// IT WAITS FOR THE SERVED PUSH CONFIGURATION before it names a support or offers « Activer »: with
// none it says notifications are unavailable, and a read that fails is SAID. With one it waits for the
// account too, since a registration is the account's (`push-device.ts`). On a granted permission it also
// waits for the registration to be checked: it names no support from a memory not yet confirmed.
import { useEffect, useRef, useState, type ReactElement } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { useFlights } from "../../lib/acts-in-flight";
import { preferenceAct, togglePreference, type NotificationType } from "./preference-toggle";
import { typesReceivedBy } from "../../lib/notification-rights";
import { AwaitedRoom } from "../../ui/state-surfaces";
import { Switch } from "../../ui/switch";
import { actionButton, factsPanel, guidance, keyValueRow, qualityHint, section, sectionHeading, settingRow, toggleSwitch } from "../../ui/variants";
import { chipTone } from "../../ui/fact-rows";
import { Chip } from "../../ui/chip";
import {
  deviceSupport,
  enablePush,
  lineSupport,
  poseGeneration,
  refreshes,
  refreshRegistration,
  registeredHere,
  watchPermission,
  type DeviceSupport,
  type ServedPushConfiguration,
} from "./push-device";
import { usePreferences, usePushConfiguration } from "./push-queries";
import { useAccount } from "./queries";
import { actionRow } from "./variants";
import { onceAGesture } from "../../lib/one-gesture";

/**
 * The words key of one type, under `notifications.types`.
 *
 * @param type The type's id, `area.name`.
 * @returns The key of its words.
 */
function typeKey(type: NotificationType): string {
  return `notifications.types.${type}`;
}

/**
 * What a type's row says: its name, and what raises it.
 *
 * @param props.type The type.
 * @returns The row's words.
 */
function TypeWords({ type }: {
  /** The type. */
  type: NotificationType;
}): ReactElement {
  const { t } = useTranslation();
  return (
    <>
      <div className="font-semibold">{t(`${typeKey(type)}.label`)}</div>
      <div className={qualityHint()}>{t(`${typeKey(type)}.description`)}</div>
    </>
  );
}

/**
 * What the device's line says of a support, under its label.
 *
 * @param props.support The support.
 * @param props.said Its sentence, when it is not the support's own.
 * @returns The chip, where nothing is offered, and the sentence.
 */
function SupportWords({ support, said }: {
  /** The support, or null when none is known. */
  support: DeviceSupport | null;
  /** The sentence said in place of the support's own. */
  said?: string;
}): ReactElement {
  const { t } = useTranslation();
  const words = `screens.accountPage.notifications.device`;
  return (
    <>
      {/* THE SUPPORT UNDER THE LABEL, never beside it: its words are longer than a chip's
          room beside a phone's row, and the row's right side is the action's. */}
      {support === null || offersPress(support) ? null : (
        <div className="my-1 flex">
          <Chip tone={chipTone(support === "granted" ? "success" : "neutral")} label={t(`${words}.${support}.value`)} />
        </div>
      )}
      <div className={qualityHint()}>{said ?? (support ? t(`${words}.${support}.line`) : null)}</div>
    </>
  );
}

/**
 * Whether « Activer » is offered on a support: the device can still be asked.
 *
 * @param support The support, or null when none is known.
 * @returns True when it is.
 */
function offersPress(support: DeviceSupport | null): boolean {
  return support === "unasked" || support === "unregistered";
}

/**
 * This device's line: what it can do, and « Activer » where it can still be asked.
 *
 * @param props.onKnown Called once the line says what it will say: the support, or that it could not be read.
 * @returns The line.
 */
function DeviceLine({ onKnown }: { onKnown: () => void }): ReactElement {
  const { t } = useTranslation();
  const configuration = usePushConfiguration();
  const account = useAccount().data?.id;
  // THE DEVICE'S SUPPORT AS THE LINE OPENED, replaced by what a press ends on — never read again on a
  // draw: a press whose permission was granted and whose token failed leaves the line as it was, with
  // « Activer » to press again.
  const [device, setDevice] = useState<DeviceSupport>(() => deviceSupport());
  // A PRESS OF THIS LINE THAT SUCCEEDED, held beside the browser's own memory of it.
  const [confirmed, setConfirmed] = useState(false);
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  // WHETHER THE REGISTRATION HAS BEEN CHECKED since the line opened or the permission last moved.
  const [checked, setChecked] = useState(() => !refreshes());
  const [moves, setMoves] = useState(0);
  const pressing = useRef(false);
  const words = `screens.accountPage.notifications.device`;
  const web = configuration.data?.web;
  const unchecked = device === "granted" && !checked && !confirmed;
  const support = web === undefined || (web !== null && (account === undefined || unchecked))
    ? null
    : lineSupport(web, device, confirmed || (account !== undefined && registeredHere(account)));
  const offered = offersPress(support);
  // WHILE NOTHING IS KNOWN, THE ROOM OF WHAT THIS BROWSER ALREADY SAYS OF ITSELF: the answer usually says it too.
  const awaited = support === null && !failed && !configuration.isError
    ? device === "granted" && account !== undefined && !registeredHere(account) ? "unregistered" : device
    : null;

  const known = support !== null || configuration.isError;
  useEffect(() => {
    if (known) onKnown();
  }, [known, onKnown]);

  useEffect(() => {
    if (!refreshes()) return undefined;
    return watchPermission(() => {
      // The press's own prompt moves the permission too: the press says what it ends on.
      if (pressing.current) return;
      setDevice(deviceSupport());
      setConfirmed(false);
      setChecked(false);
      setMoves((count) => count + 1);
    });
  }, []);

  useEffect(() => {
    if (!web || account === undefined || !refreshes()) return undefined;
    let current = true;
    refreshRegistration(web, account)
      // Nothing to say here: the memory is cleared, and the line offers the press.
      .catch(() => undefined)
      .finally(() => {
        if (current) setChecked(true);
      });
    return () => {
      current = false;
    };
  }, [web, account, moves]);

  function enable(served: ServedPushConfiguration, holder: string): Promise<void> {
    pressing.current = true;
    setPending(true);
    setFailed(false);
    // CALLED FROM THE PRESS, before any await: iOS grants the permission only inside the gesture.
    return enablePush(served, holder)
      .then((outcome) => {
        setDevice(outcome);
        setConfirmed(outcome === "granted");
      })
      .catch(() => setFailed(true))
      .finally(() => {
        pressing.current = false;
        setPending(false);
      });
  }

  function said(): string | undefined {
    if (failed) return t(`${words}.failed`);
    return support === null && configuration.isError ? t(`${words}.unread`) : undefined;
  }

  return (
    <div className={`${keyValueRow()} ${settingRow()} ${actionRow()}`} data-part="profile/push-device" data-support={support ?? undefined}>
      <div className="min-w-0">
        <div className="font-semibold">{t(`${words}.label`)}</div>
        {awaited ? <AwaitedRoom><SupportWords support={awaited} /></AwaitedRoom> : <SupportWords support={support} said={said()} />}
      </div>
      {offersPress(awaited) ? (
        <AwaitedRoom><div className={actionButton({ kind: "panelAction" })}>{t(`${words}.enable`)}</div></AwaitedRoom>
      ) : null}
      {offered && web && account !== undefined ? (
        <button className={actionButton({ kind: "panelAction" })} data-part="profile/push-enable" disabled={pending}
          onClick={() => void onceAGesture("push-enable", () => enable(web, account))}>
          {t(pending ? `${words}.enabling` : `${words}.enable`)}
        </button>
      ) : null}
    </div>
  );
}

/**
 * The « Notifications » section, or nothing for an account offered no type.
 *
 * @param props.onDeviceKnown Called once the device's line says what it will say.
 * @returns The section.
 */
export function NotificationsSection({ onDeviceKnown }: { onDeviceKnown: () => void }): ReactElement | null {
  const { t } = useTranslation();
  const client = useQueryClient();
  const { data, isPending } = usePreferences();
  const account = useAccount().data;
  // THE SWITCHES WHOSE WRITE IS OUT: each waits for its own answer before it is tapped again.
  const flights = useFlights();
  const awaited = isPending && account ? typesReceivedBy(account) : [];
  const offered = data?.preferences ?? [];
  if (awaited.length + offered.length === 0) return null;

  function toggle(type: NotificationType, enabled: boolean): void {
    const named = { type: t(`${typeKey(type)}.label`) };
    void togglePreference(client, type, enabled, {
      refused: t("screens.accountPage.notifications.refused", named),
      changed: t(enabled ? "screens.accountPage.notifications.turnedOn" : "screens.accountPage.notifications.turnedOff", named),
    });
  }

  return (
    <section className={section()} data-part="profile/notifications" data-state={isPending ? "loading" : "list"}
      aria-busy={isPending || undefined}>
      <h2 className={sectionHeading()} data-part="heading">{t("screens.accountPage.notifications.heading")}</h2>
      <p className={guidance()} data-part="profile/notifications-guidance">
        {t("screens.accountPage.notifications.intro")}
      </p>
      {/* WHAT RINGS AT NIGHT IS SAID, NOT SET (the operator, 2027-01-02): three emergencies, the rest at 8:30. */}
      <p className={guidance()} data-part="profile/notifications-night">
        {t("screens.accountPage.notifications.night")}
      </p>
      <div className={factsPanel()} data-part="panel">
        <DeviceLine key={poseGeneration()} onKnown={onDeviceKnown} />
        {awaited.map((type) => (
          <div key={type} className={`${keyValueRow()} ${settingRow()}`} data-part="profile/notification-awaited">
            <div className="min-w-0"><AwaitedRoom><TypeWords type={type} /></AwaitedRoom></div>
            <AwaitedRoom><div className={toggleSwitch()} /></AwaitedRoom>
          </div>
        ))}
        {offered.map((one) => (
          <div key={one.type} className={`${keyValueRow()} ${settingRow()}`} data-part="key-value"
            data-notification-type={one.type}>
            <div className="min-w-0">
              <TypeWords type={one.type} />
            </div>
            <Switch checked={one.enabled} label={t(`${typeKey(one.type)}.label`)} data-part="switch"
              disabled={flights.has(preferenceAct(one.type))}
              onClick={() => toggle(one.type, !one.enabled)} />
          </div>
        ))}
      </div>
    </section>
  );
}
