// The two pieces drawn BESIDE Configuration's own flow: the banners, and the
// save bar — which the frame draws since C1, over every page with edits waiting.
//
// THEY ARE ON EVERY BRANCH OF THE PAGE. All three banners were written inline
// in the RUBRIC LIST alone, so a read-only instance said so on the list and
// said nothing once a rubric was open — while the save bar, which raises the
// third of them, exists everywhere. B-299's banner would have been invisible
// exactly where « Enregistrer » is tapped.
//
// A FILE OF THEIR OWN since the settings micro-wave, and the reason is a
// ceiling rather than taste: `page.tsx` stands against a 400-line hard block a
// wave may only move DOWNWARD, and what this wave added to that page — a way
// out of a rubric, on two branches — is the page's own subject. These two are
// not: one is a strip drawn over whatever branch is showing, the other a part of
// the frame's bottom slot.
import { useRights } from "../../lib/account";
import { useTranslation } from "react-i18next";
import { useStoreContent } from "../../lib/store-access";
import type { ReactElement } from "react";
import { SETTINGS_STATE, changedFiles, fileName } from "./state";
import { heldDigest, useConfigurationStatus, useSettings, type ConfigurationStatus } from "./queries";
import { flattenSettings, settingIdentifier } from "./catalog";
import { changedElsewhere } from "./pending-edits";
import { saidWithUnit, settingLabel, settingSaid } from "./labels";
import { writeRefusalWords } from "../../lib/refusal";
import { actionButton, loadErrorAction } from "../../ui/variants";
import { SurfaceError } from "../../ui/state-surfaces";
import { saveBar, saveBarNotice } from "./variants";

/** The page that draws the settings' own notices. */
const SETTINGS_PAGE = "cfg";

// The conflict, in its words and with its way out — the page's notice and the bar's.
function ConflictNotice(): ReactElement {
  const { t } = useTranslation();
  return (
    <SurfaceError tone="warning" part="notice">
      <b>{t("screens.settings.conflictLead")}</b>
      {SETTINGS_STATE.conflictFiles.length === 0
        ? t("screens.settings.conflictRest")
        : t("screens.settings.conflictFiles", {
            count: SETTINGS_STATE.conflictFiles.length,
            files: SETTINGS_STATE.conflictFiles.map(fileName).join(", "),
          })}{" "}
      <button className={loadErrorAction()} data-reloadsettings="1">
        {t("screens.settings.conflictReload")}
      </button>
    </SurfaceError>
  );
}

// WHAT BOTH CHANGED, each with the value now in place, and what « Enregistrer » then does, said first.
function ChangedElsewhere(): ReactElement | null {
  const { t } = useTranslation();
  const both = changedElsewhere();
  if (both.length === 0) return null;
  // A FILE THAT MOVED SINCE THE EDIT is not written over: the save is a conflict until the settings are read again.
  const reloadFirst = both.some((setting) => {
    const pinned = SETTINGS_STATE.digests.get(setting.file);
    return pinned !== undefined && pinned !== heldDigest(setting.file);
  });
  return (
    <SurfaceError tone="warning" part="notice">
      <b>{t("screens.settings.changedElsewhereLead")}</b>{" "}
      {both.map((setting) => t("screens.settings.changedElsewhereItem", {
        setting: settingLabel(setting),
        value: saidWithUnit(setting, setting.raw, settingSaid(setting, setting.raw, true)),
      })).join(" ")}{" "}
      <span data-part="settings/changed-elsewhere" data-save-writes={reloadFirst ? "after-reload" : "now"}>
        {t(reloadFirst ? "screens.settings.changedElsewhereReloadFirst" : "screens.settings.changedElsewhereRest")}
      </span>
    </SurfaceError>
  );
}

// THE THREE BANNERS THE COPY NAMES, in one place and drawn on every branch of
// this page.
//
// They were written inline in the RUBRIC LIST alone, so a read-only instance
// said so on the list and said nothing once a rubric was open — and the save
// bar, which is what raises the third of them, exists on every branch. B-299's
// banner would have been invisible exactly where the operator taps « Enregistrer ».
export function SettingsBanners(): ReactElement {
  const { t } = useTranslation();
  // THE RESTART IS THE LAYER'S FACT, and the banner is a reader of it (B-343).
  // It used to be raised on `SETTINGS_STATE` — an engine object nothing
  // re-renders — so it appeared at the next render something else caused, or
  // never: the operator saved, was told « Enregistré », and saw no banner. A
  // query re-renders every reader the moment its answer moves, which is what
  // makes B-300's confirmation reachable by the path a hand walks.
  const { data: status } = useConfigurationStatus();
  const restartOwed = Boolean(status?.restartRequired);
  // THE FILES ARE THE SERVER'S: the ones a process has not loaded, never those of the edits now waiting, which owe
  // nothing before they are saved (played on dev, 2026-12-26).
  const owing = status?.files ?? [];
  // THE INSTANCE'S CEILING, said where the writes would have been (ruling 23).
  const rights = useRights();
  const { data: topics = [] } = useSettings();
  // A REFUSED OR FAILED SAVE IS SAID HERE (§8), one notice per reason, naming the
  // settings it holds: a refused edit leaves the pending ones, and without this
  // the save of Réglages would end in silence.
  const refusals = new Map<string, string[]>();
  for (const [identifier, refusal] of SETTINGS_STATE.refused) {
    const setting = flattenSettings(topics).find((one) => settingIdentifier(one) === identifier);
    const words = writeRefusalWords(refusal) ?? t("refusals.internal");
    // `<file>:` is a refusal of the configuration as a whole: it names its file.
    const unnamed = identifier.endsWith(":") ? fileName(identifier.slice(0, -1)) : identifier;
    refusals.set(words, [...(refusals.get(words) ?? []), setting === undefined ? unnamed : settingLabel(setting)]);
  }
  return (
    <>
      {rights.forbidden.includes("configuration.write") ? (
        <div data-part="settings/notice"><SurfaceError tone="info" part="notice">
          <b>{t("screens.settings.readOnlyLead")}</b>
          {t("screens.settings.readOnlyRest")}
        </SurfaceError></div>
      ) : null}
      {/* THE THIRD BANNER — the one the copy named and the page never drew
          (B-299). The file moved on disk while it was being edited, so what is
          on screen no longer describes what is stored. The edits are NOT thrown
          away by the banner appearing: losing the operator's work on top of the
          surprise would be the second loss, and reloading is offered as a
          decision rather than taken as one. */}
      {SETTINGS_STATE.conflict ? <div data-part="settings/notice"><ConflictNotice /></div> : null}
      {changedElsewhere().length > 0 ? <div data-part="settings/notice"><ChangedElsewhere /></div> : null}
      {[...refusals].map(([words, labels]) => (
        <div data-part="settings/notice" data-refused="" key={words}>
          <SurfaceError tone="warning" part="notice">
            <b>{labels.join(", ")}.</b>{" "}
            {words}
          </SurfaceError>
        </div>
      ))}
      {restartOwed ? (
        <div data-part="settings/notice"><SurfaceError tone="warning" part="notice">
          <b>{t(SETTINGS_STATE.restarting ? "screens.settings.restartAsked" : "screens.settings.restartLead")}</b>{" "}
          {owing.length > 0
            ? t("screens.settings.restartFiles", { files: owing.map(fileName).join(", ") })
            : t("screens.settings.restartSomeSettings")}
          {/* UNDER WAY FROM THE TAP (`restart.ts`): the banner says so and the button can ask nothing twice, until
              the service answers on its new process. */}
          {SETTINGS_STATE.restarting ? t("screens.settings.restartUnderWay") : t("screens.settings.restartRest")}{" "}
          {SETTINGS_STATE.restarting ? (
            <button className={loadErrorAction()} data-part="settings/restarting" disabled aria-busy="true">
              {t("screens.settings.restarting")}
            </button>
          ) : (
            <RestartControl status={status} className={loadErrorAction()} />
          )}
        </SurfaceError></div>
      ) : null}
    </>
  );
}

/**
 * What a restart owed offers: the button, or the sentence saying it is done elsewhere.
 *
 * A SERVER THAT CANNOT BE RESTARTED FROM HERE SAYS SO, and no button is drawn that it would refuse (409 on
 * tm-design, 2026-12-26).
 *
 * @param props.status The configuration's status.
 * @param props.className The button's look.
 * @returns The control, or the sentence.
 */
function RestartControl({ status, className }: { status: ConfigurationStatus | undefined; className: string }): ReactElement {
  const { t } = useTranslation();
  return status?.restartAvailable === false
    ? <span data-part="settings/restart-unavailable">{t("screens.settings.restartUnavailable")}</span>
    : <button className={className} data-restart="1">{t("screens.settings.restartNow")}</button>;
}

/**
 * The restart owed, in the bar's own place: on screen wherever the page is scrolled, on every page a setting is
 * saved from.
 *
 * THE NOTICE AT THE TOP OF RÉGLAGES WAS THE ONLY ONE TO SAY IT, 2 800 px above the save that caused it, and
 * Trackers said nothing at all (played on dev, 2026-12-26). It gives the place back to the save bar as soon as an
 * edit waits: one bar at a time, and saving comes before restarting (`app/bottom-slot.tsx`).
 *
 * @param props.status The status that owes the restart.
 * @returns The bar.
 */
export function RestartBar({ status }: { status: ConfigurationStatus }): ReactElement {
  const { t } = useTranslation();
  // UNDER WAY FROM THE TAP is a store bump, as in the page's notice.
  useStoreContent((content) => content.version);
  const page = useStoreContent((content) => String(content.state?.page ?? ""));
  // A FILE'S NAME SPEAKS IN THE SETTINGS ALONE: over another page it would answer a bound saved there by a word of the machine.
  const files = page === SETTINGS_PAGE ? (status.files ?? []).map(fileName).join(", ")
    : (status.files ?? []).length === 0 ? "" : t("screens.settings.restartBarSaved");
  const restarting = SETTINGS_STATE.restarting;
  return (
    <div className={saveBar()} data-part="restart/bar" role="region"
      aria-label={t(restarting ? "screens.settings.restarting" : "screens.settings.restartBar")}>
      <span className="sn" data-part="restart/owed">
        {/* ONE SENTENCE FOR ONE FACT: once asked it is under way, « nécessaire » no more. */}
        <b>{t(restarting ? "screens.settings.restarting" : "screens.settings.restartBar")}</b>{" "}
        {files === "" ? null : t(status.restartAvailable ? "screens.settings.restartBarFiles"
          : "screens.settings.restartBarUnavailable", { files })}
      </span>
      {status.restartAvailable && !restarting ? (
        <button className={actionButton({ kind: "submit" })} data-restart="1">
          {t("screens.settings.restartConfirmGo")}
        </button>
      ) : null}
    </div>
  );
}

/**
 * The save bar — a FRAME part since C1: `app/bottom-slot.tsx` draws it over
 * every page that holds pending edits (Réglages, Trackers), never over another.
 *
 * It lives BESIDE the view rather than inside it, so scrolling a page never
 * scrolls it away — and it exists only when there is something to save.
 *
 * @returns The bar, or nothing while no edit waits.
 */
export function SaveBar(): ReactElement | null {
  const { t } = useTranslation();
  // A PENDING EDIT IS A STORE BUMP, filed from whichever page drew the setting:
  // the bar follows it itself, never the redraw of the page that hosts it.
  useStoreContent((content) => content.version);
  // RÉGLAGES SAYS A CONFLICT IN ITS OWN NOTICES; on any other page the bar stands
  // over, nothing else would.
  const page = useStoreContent((content) => String(content.state.page ?? ""));
  const pending = SETTINGS_STATE.modifs.size;
  if (pending === 0) return null;
  const files = changedFiles().map(fileName).join(", ");
  return (
    <div
      className={saveBar()}
      id="savebar"
      role="region"
      aria-label={t("screens.settings.saveBarLabel")}
    >
      {SETTINGS_STATE.conflict && page !== SETTINGS_PAGE ? (
        <div className={saveBarNotice()} data-part="save-bar/conflict"><ConflictNotice /></div>
      ) : null}
      {page !== SETTINGS_PAGE && changedElsewhere().length > 0 ? (
        <div className={saveBarNotice()} data-part="save-bar/changed-elsewhere"><ChangedElsewhere /></div>
      ) : null}
      <span className="sn" data-part="save-bar/pending">
        <b>
          {t(
            pending > 1
              ? "screens.settings.pendingMany"
              : "screens.settings.pendingOne",
            { count: pending },
          )}
        </b>{" "}
        {t("screens.settings.willWrite", { files })}
      </span>
      {/* THE SAVE UNDER WAY IS SAID ON THE BUTTON THAT ASKED IT: disabled alone, it read as a tap not taken. */}
      <button className={actionButton({ kind: "submit" })} disabled={SETTINGS_STATE.saving !== null}
        aria-busy={SETTINGS_STATE.saving !== null || undefined} data-save="1">
        {SETTINGS_STATE.saving !== null ? t("screens.settings.saving") : t("screens.settings.save")}
      </button>
    </div>
  );
}
