// The quality profile's screen frame: its bar, its way back, its body and the door to the ranking. The frame's tags and
// classes are the ones the stylesheet already targets (`.screen`, `.screen .port`, …).
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { useRights } from "../../lib/account";
import { bridge } from "../../lib/shell-doors";
import { Icon } from "../../ui/icon";
import { GENERAL_PROFILE } from "./general-address";
import { actionButton, backAction, body, screen, screenBar, screenBarNote, scrollport } from "../../ui/variants";

/**
 * The screen's frame: its bar, its way back, and the body a profile draws.
 *
 * @param props.id The address the screen is opened at.
 * @param props.label What the bar names: a medium's title, or nothing for the default profile.
 * @param props.children The profile's body.
 */
export function ProfileFrame({
  id,
  label,
  children,
}: {
  id: string;
  label: string;
  children: ReactNode;
}) {
  const { icons } = useEngineDrawing();
  const { t } = useTranslation();
  const rights = useRights();
  return (
    <section
      className={screen({ open: true })}
      data-part="screen"
      data-open=""
      data-key={`profile:${id}`}
      aria-label={label}
    >
      <div className={screenBar()} data-part="screen/bar">
        <button
          className={backAction()}
          data-part="screen/back"
          onClick={() => bridge.back()}
        >
          <Icon paths={icons.left} />
          {t("screens.profile.back")}
        </button>
        {/* THE SCREEN'S TITLE, drawn small: a screen reader going from heading to heading found none here. */}
        <h1 className={screenBarNote()}>
          {label}
        </h1>
      </div>
      <div className={scrollport()} data-part="viewport">
        <div
          className={body()}
          data-part="surface/body"
        >
          {children}
          {/* NO DOOR TO WHAT THE ACCOUNT MAY NOT READ: the ranking is Réglages', and answered it with a reserved page. */}
          {/* FROM A TITLE, THE WAY TO WHAT HOLDS FOR ALL: what is chosen here changes this title alone. */}
          {!rights.holds("configuration.view") || id === GENERAL_PROFILE ? null : (
            <button className={actionButton({ kind: "cardFoot" })} data-part="card/foot" data-profile={GENERAL_PROFILE}>
              <Icon paths={icons.wrench} />
              {t("screens.profile.openGeneral")}
            </button>
          )}
          {!rights.holds("configuration.view") ? null : (
            <button
              className={actionButton({ kind: "cardFoot" })}
              data-part="card/foot"
              data-ranking-editor=""
            >
              <Icon paths={icons.sort} />
              {t("screens.profile.rankingWeights")}
            </button>
          )}
        </div>
      </div>
    </section>
  );
}
