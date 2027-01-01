// What RWK does now, the switch between its three modes, what is missing before it can take, and « Chercher
// maintenant ».
//
// A SWITCH AND A BUTTON ARE DRAWN ONLY FOR WHOM THEY ACT: a reader is told the mode and offered nothing.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { fileName, savedFile } from "../../lib/setting-files";
import { actionButton, guidance, qualityHint, surfaceError, viewSwitch, viewSwitchButton } from "../../ui/variants";
import type { Setting } from "./queries";
import type { RatioKeeper, RatioPassState } from "./ratio-reads";

/** What the mode and the search button need. */
type Props = {
  keeper: RatioKeeper;
  pass: RatioPassState | undefined;
  settings: readonly Setting[] | undefined;
  pilot: boolean;
  writer: boolean;
};

/**
 * Why nothing can be asked of the engine now, or null when something can.
 *
 * @param keeper RWK's room, its mode and trackers.
 * @param pass The pass, or undefined while unread.
 * @param needsTracker Whether the act needs a tracker switched on.
 * @returns The reason, worded.
 */
export function useBlockedReason(keeper: RatioKeeper, pass: RatioPassState | undefined, needsTracker: boolean): string | null {
  const { t } = useTranslation();
  if (keeper.mode === "off") return t("screens.rwk.why.off");
  if (keeper.engineRunning === false) return t("screens.rwk.why.engine");
  if (keeper.clientOff) return t("screens.rwk.why.clientOff");
  if (!keeper.clientAvailable) return t("screens.rwk.why.clientSilent");
  if (needsTracker && !keeper.trackers.some((one) => one.enabled)) return t("screens.rwk.why.noTracker");
  if (pass !== undefined && pass.pendingRunUid !== null) return t("screens.rwk.why.busy");
  return null;
}

/** The mode in one sentence, its switch, and what stands in the way. */
export function RatioMode({ keeper, pass, settings, pilot, writer }: Props): ReactElement {
  const { t } = useTranslation();
  const blocked = useBlockedReason(keeper, pass, true);
  const setting = settings?.find((one) => one.key === "rwk.mode");
  const writes = pilot && writer && setting !== undefined;
  const byHand = writes && !savedFile(setting.file);
  const sentence = {
    off: t("screens.rwk.sentence.off"), trial: t("screens.rwk.sentence.trial"), on: t("screens.rwk.sentence.on"),
  }[keeper.mode];
  const names = {
    off: t("screens.rwk.modeName.off"), trial: t("screens.rwk.modeName.trial"), on: t("screens.rwk.modeName.on"),
  };
  const missing = [
    ...(keeper.tag === null ? [t("screens.rwk.missingTag")] : []),
    ...(keeper.folderSet ? [] : [t("screens.rwk.missingFolder")]),
  ];
  const running = pass !== undefined && pass.pendingRunUid !== null;
  return (
    <>
      <p className={guidance()} data-part="rwk/state" data-mode={keeper.mode}>{sentence}</p>
      {!writes ? null : byHand ? (
        <p className={qualityHint()}>{t("screens.rwk.byHand", { file: fileName(setting.file) })}</p>
      ) : (
        <div className={`${viewSwitch()} self-start`} data-part="rwk/mode" role="group" aria-label={t("screens.rwk.modeLabel")}>
          {(["off", "trial", "on"] as const).map((mode) => (
            <button key={mode} type="button" className={viewSwitchButton({ size: "text" })}
              data-rwk-mode={mode} aria-pressed={keeper.mode === mode}>
              {names[mode]}
            </button>
          ))}
        </div>
      )}
      {keeper.engineRunning === false || keeper.engineRunning === null ? (
        <p className={surfaceError({ tone: "warning" })} role="status" data-part="rwk/engine">
          {t(keeper.engineRunning === false ? "screens.rwk.engineStopped" : "screens.rwk.engineUnknown")}
        </p>
      ) : null}
      {missing.length === 0 ? null : (
        <div className={surfaceError({ tone: "warning" })} data-part="rwk/blocked">
          <b>{t("screens.rwk.blockedTitle")}</b>
          {missing.map((line) => <p key={line}>{line}</p>)}
        </div>
      )}
      {!pilot ? null : (
        <div className="flex flex-col gap-2">
          <button type="button" className={actionButton({ kind: "panelAction", tone: "primary" })}
            data-rwk-search="" data-part="rwk/search" disabled={blocked !== null}>
            {!running ? t("screens.rwk.searchNow")
              : t(pass.pendingCandidateId === null ? "screens.rwk.searchRunning" : "screens.rwk.takeRunning")}
          </button>
          {/* ITS LINE IS ALWAYS HELD: a reason that comes or goes moves nothing under a finger. */}
          <p className={`${qualityHint()} min-h-[1.45em]`} role="status" data-part="rwk/search-why">{blocked}</p>
        </div>
      )}
    </>
  );
}
