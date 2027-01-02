// The remote, once its right was taken away while it was open: one sentence in its place. The television goes on, and
// the entry, the strip and « Lire sur » leave by their own right.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { bridge } from "../../lib/shell-doors";
import { Icon } from "../../ui/icon";
import { backAction, body, screen, screenBar, scrollport } from "../../ui/variants";
import { emptyState } from "./remote-variants";

/**
 * The remote's screen once the account may no longer open it.
 *
 * @returns The screen's frame and the sentence.
 */
export function RemoteWithdrawn(): ReactElement {
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  return (
    <section className={screen({ open: true })} data-part="screen" data-open="" data-key="playback">
      <div className={screenBar()} data-part="screen/bar">
        <button className={backAction()} data-part="screen/back" onClick={() => bridge.back()}>
          <Icon paths={icons.left} />
          {t("screens.releases.back")}
        </button>
      </div>
      <div className={scrollport()} data-part="viewport">
        <div className={body()} data-part="surface/body">
          <div className={emptyState()} data-part="remote/withdrawn" role="status">
            <Icon paths={icons.lock} />
            <h3>{t("screens.playback.remote.empty.withdrawnTitle")}</h3>
            <p>{t("screens.playback.remote.empty.withdrawnBody")}</p>
          </div>
        </div>
      </div>
    </section>
  );
}
