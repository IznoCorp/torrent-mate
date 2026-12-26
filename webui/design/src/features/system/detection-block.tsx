// The check inside the « ⋮ » sheet of Acquisitions: where it stands, when the next automatic one runs, and its button.
//
// THE SHEET WAS A PICTURE TAKEN AT ITS OPENING (dev reading of 2026-12-26). Its descriptor held the last pass's time,
// and nothing followed the run its own button started: on a slow network the button did not change, a refused ask
// said nothing, and « Dernière vérification » stood still after the check had ended, whose figures only Système gave.
// So this block OBSERVES: it draws Système's own line over the same reads, and the ask in flight.
//
// IT IS SYSTÈME'S, REGISTERED FOR THE SHEET: the check, its run and its words live here, and a feature imports no
// other (invariant 7). The sheet names the block; what draws it is declared to the panel's contract.
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { useRights } from "../../lib/account";
import { useFlights } from "../../lib/acts-in-flight";
import { checkScope } from "../../lib/check-scope";
import { momentOf } from "../../lib/clock";
import { icons } from "../../lib/shell-doors";
import { registerBlock, rendererFor, type PanelBlock } from "../../ui/panel/contract";
import { useSchedulers } from "./queries";
import { WATCH_NOW } from "./watch-run";
import { CheckLine, DETECTION_JOB } from "./watch";

declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    detection: { live?: true };
  }
}

/**
 * Draws one of the panel's own blocks, as any sheet does.
 *
 * @param block The block.
 * @returns What draws it.
 */
const drawn = (block: PanelBlock): ReactElement | null => rendererFor(block.type)?.(block) ?? null;

/**
 * The check's block of the sheet.
 *
 * @returns The block.
 */
function DetectionBlock(): ReactElement {
  const { t } = useTranslation();
  const { data: schedulers } = useSchedulers();
  const asking = useFlights().has(WATCH_NOW);
  const refused = checkScope(useRights()) === "refused";
  const job = schedulers?.find((one) => one.id === DETECTION_JOB);
  return (
    <div data-part="sheet/check">
      <CheckLine />
      {job === undefined ? null : drawn({
        type: "faits",
        spacedAbove: true,
        lignes: [{ c: t("panels.standby.nextPass"), v: job.nextAt == null ? t("panels.standby.noNext") : momentOf(job.nextAt) }],
      })}
      {/* OFFERED TO WHO MAY PRESS IT: the sheet's explanation says why it is not there. */}
      {refused ? null : drawn({
        type: "actions",
        actions: [{
          text: t(asking ? "screens.system.watchAsked" : "panels.standby.runNow"),
          icone: icons.refresh,
          ton: "primary",
          desactive: asking,
          // THE SAME VERB THE LEVERS SECTION EMITS, registered once in `watch-run.ts`.
          target: { "watch-now": "" },
        }],
      })}
    </div>
  );
}

registerBlock("detection", () => <DetectionBlock />);
