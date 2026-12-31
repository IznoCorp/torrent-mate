// The place of « Récupérer la saison N » while a verification or a search holds it back for a moment.
import { useTranslation } from "react-i18next";
import { actionButton } from "../../ui/variants";
import { seasonGrabPlace, seasonGrabSpacing } from "./variants";

/**
 * The act's room, unseen, while the show is « Vérification en cours » or a search pass alone looks for the season: the
 * act comes back by itself a moment later, and moved every row below by its height. The very text of the act, so the
 * room is its own. Only then: a season requested or on its way keeps no room, its mark saying why, and a blank for
 * hours under it would read as a defect.
 *
 * @param props The season.
 * @returns The room, which is no act: unseen, unread and untouchable.
 */
export function SeasonGrabPlace({ season }: { season: number }) {
  const { t } = useTranslation();
  return (
    <span className={`${actionButton({ kind: "panelAction" })} ${seasonGrabSpacing()} ${seasonGrabPlace()}`} data-part="season/grab-place" aria-hidden="true">
      {t("panels.follow.grabSeason", { season })}
    </span>
  );
}
