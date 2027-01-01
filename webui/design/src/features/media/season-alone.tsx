// A season with no pack, on a sheet's or a follow's season row: what is offered, what is missing, and the gesture.
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { actionButton } from "../../ui/variants";
import { seasonAloneNote, seasonGrabSpacing, seasonGrabTaken } from "./variants";
import { runVerb } from "../../lib/verbs";
import { episodesAloneMissingSaid, episodesAloneSaid, episodesAloneWaitSaid } from "../../lib/follow-outcome";
import { takeSeasonEpisodes } from "../../lib/season-episodes";
import type { SeasonRecovery } from "./asked-seasons";

/**
 * « Pas de saison complète, N épisodes trouvés séparément », and « Prendre les épisodes » where the account may.
 *
 * @param props.title The medium.
 * @param props.season The season, 1-based.
 * @param props.recovery The season's recovery, when one lives.
 * @param props.mediumKey The medium's key, null where nothing identifies it: no act is drawn.
 * @param props.offered Whether the account may ask this season.
 * @returns The sentences and the act; nothing where the search offers no episode.
 */
export function SeasonAlone({ title, season, recovery, mediumKey, offered }: {
  title: string; season: number; recovery: SeasonRecovery | undefined; mediumKey: string | null; offered: boolean;
}): ReactElement | null {
  const { t } = useTranslation();
  const refusals = recovery?.searchRefusals;
  const alone = refusals?.episodesAlone;
  if (refusals === undefined || alone === undefined) return null;
  const missing = episodesAloneMissingSaid(refusals, t);
  return (
    <div data-part="season/alone">
      <p className={seasonAloneNote()}>
        {`${episodesAloneSaid(alone, t)}.`} {missing === null ? null : `${missing} `}{episodesAloneWaitSaid(alone, t)}
      </p>
      {!offered || mediumKey === null ? null : (
        <button
          type="button"
          className={`${actionButton({ kind: "panelAction" })} ${seasonGrabSpacing()} ${seasonGrabTaken()}`}
          data-part="season/take-episodes"
          onClick={(event) => runVerb(() => takeSeasonEpisodes(title, season, mediumKey), title, event.currentTarget)}
        >
          {t("verbs.media.seasonEpisodes.act")}
        </button>
      )}
    </div>
  );
}
