// « Enregistrer », and what the server answered to the last press: the general profile's page and a title's draw it alike.
import { useTranslation } from "react-i18next";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { Icon } from "../../ui/icon";
import { actionButton, ruleNote, sheetActions } from "../../ui/variants";

/**
 * « Enregistrer », and what the server answered to the last press.
 *
 * @param props.offered Whether there is something to send.
 * @param props.saving Whether a write is under way.
 * @param props.outcome The last answer, in words, or null.
 * @param props.onSave The write.
 */
export function SaveAction({
  offered,
  saving,
  outcome,
  onSave,
}: {
  offered: boolean;
  saving: boolean;
  outcome: string | null;
  onSave: () => void;
}) {
  const { icons } = useEngineDrawing();
  const { t } = useTranslation();
  return (
    <>
      {outcome === null ? null : (
        <p className={ruleNote()} role="status" data-part="profile/outcome">
          {outcome}
        </p>
      )}
      <div className={sheetActions()} data-part="sheet/actions">
        <button
          className={actionButton({ kind: "panelAction", tone: "primary" })}
          data-part="sheet/action"
          data-tone="primary"
          data-save-profile=""
          disabled={!offered || saving}
          aria-busy={saving || undefined}
          onClick={onSave}
        >
          <Icon paths={icons.check} />
          {/* THE WRITE UNDER WAY IS SAID ON THE BUTTON THAT ASKED IT: disabled alone, it read as a tap not taken. */}
          {saving ? t("screens.profile.saving") : t("screens.profile.save")}
        </button>
      </div>
    </>
  );
}
