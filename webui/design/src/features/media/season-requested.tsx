// « Demandée » on a season's row — ONE drawing, for the media sheet's season
// list and the follow panel's seasons, so the two surfaces cannot drift apart.
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { chip } from "../../ui/variants";
import { seasonLeadMark, upcomingMark } from "./variants";
import { downloadCardLine, downloadChip, rungStanding } from "../../lib/download-standing";
import { nothingToTakeWord } from "../../lib/follow-outcome";
import type { SeasonRecovery } from "./asked-seasons";

/**
 * The mark of a season whose whole recovery is live: the info chip, the same
 * the release picker's refusal wears. Who launched it is not drawn: an automatic
 * recovery reads « Demandée » too (operator, 2026-12-23, answer A of row 867:
 * « plus de « Demandée · auto » sur la fiche d'une saison »).
 *
 * AND WHERE IT STANDS, beside the chip as text (row 409, D2): eight season packs
 * downloaded and seeding read « Demandée » alone while « En cours » named their
 * rung. THE RUNG IS NAMED AS ITS CARD NAMES IT (`rungStanding`): « téléchargement » while it runs, and « téléchargé » only
 * once it is done — the finished name stood over every step under way (2026-12-30).
 *
 * STOPPED, IT SAYS SO, and at what: « Demandée · rangé dans la médiathèque » stood on a season nothing had filed.
 *
 * ITS TORRENT REMOVED FROM THE CLIENT, it says what its card says: that it was, and what comes next.
 *
 * A SEASON NOBODY ASKED FOR — a tunnel of a pack added by hand — says it is on its
 * way, never « Demandée » (row 414, D20).
 *
 * ONE MARK, LEADING THE COUNT (row 420): the chip and its rung are one group the row
 * draws before its fraction, or on a line of its own where the row is narrow.
 *
 * @param props.title The medium.
 * @param props.season The season, 1-based.
 * @param props.recovery Who launched it, and the rung its card stands on.
 * @returns The chip, and the rung once past the ask.
 */
export function SeasonRequested({ title, season, recovery }: {
  title: string; season: number; recovery: SeasonRecovery;
}): ReactElement {
  const { t } = useTranslation();
  const removed = recovery.removed ? recovery.download : null;
  return (
    <span className={seasonLeadMark()} data-before-count>
      <span className={chip({ tone: recovery.stopped ? "danger" : "info" })} data-tone={recovery.stopped ? "danger" : "info"} data-part="season/asked" data-asked-season={`${title}|${season}`}>
        {removed != null ? downloadChip(removed) : recovery.stopped ? t("screens.media.seasonStopped")
          : t(recovery.asked ? "screens.media.seasonRequested" : "screens.media.seasonOnItsWay")}
      </span>
      {recovery.rung === null ? null : (
        <>
          {" "}
          <span className={upcomingMark()} data-part="season/standing">{removed != null ? downloadCardLine(removed) : recovery.foundNothing ? nothingToTakeWord(recovery, t) : rungStanding({ rung: recovery.rung, state: recovery.state, download: recovery.download })}</span>
        </>
      )}
    </span>
  );
}
