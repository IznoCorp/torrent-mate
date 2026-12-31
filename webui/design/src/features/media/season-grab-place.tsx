// The place of « Récupérer la saison N » under a season that offers none for the moment.
import { useTranslation } from "react-i18next";
import { actionButton } from "../../ui/variants";
import { seasonGrabPlace, seasonGrabSpacing } from "./variants";

/**
 * The act's room, unseen: a search hides the act and its end brings it back, and each moved every row below by its
 * height, under a finger that had touched nothing. The very text of the act, so the room is its own.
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
