// What a season's row says of what is asked and of what comes — ONE drawing, for the media sheet's season
// list and the follow panel's seasons, so the two surfaces cannot drift apart.
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { chip } from "../../ui/variants";
import { besideFiguresMark, seasonLeadMark, upcomingMark } from "./variants";
import { downloadCardLine, downloadChip, rungStanding } from "../../lib/download-standing";
import { nothingToTakeWord } from "../../lib/follow-outcome";
import { onItsWaySaid, type SeasonStanding } from "../../lib/season-standing";
import type { SeasonRecovery } from "./asked-seasons";

/**
 * What a season's row says of what is asked and of what comes, one mark at a time.
 *
 * ITS ASK WAITING FOR THE PIPELINE, « En file », as its served card says: a queued ask is never refused, and the row
 * says so after the message of the tap is gone, after a reload and on another device. THEN WHERE ITS RECOVERY STANDS.
 * WITH NEITHER, how many of its episodes come: one asked alone, a pack added by hand, a request the reader may not see.
 * AND THAT THEY ARE BEING SEARCHED: « Chercher ce qui manque » looks for each episode, and none of them is the season's
 * own recovery; for the 34 s it lasted, nothing on the row said that anything ran.
 *
 * SOME COME WHILE OTHERS ARE ASKED: « 1 en cours · 4 demandés », the figures of the head, in the place of
 * « Demandée », which said the four and hid the one. A season whole under one recovery has one word, and no figure.
 *
 * @param props.title The medium.
 * @param props.season The season, 1-based.
 * @param props.recovery Its whole recovery, when one lives.
 * @param props.standing Where it stands.
 * @param props.counted Whether what the library holds is read: no figure is said before.
 * @returns The mark; nothing for a season nothing is asked of.
 */
export function SeasonMark({ title, season, recovery, standing, counted }: {
  title: string; season: number; recovery: SeasonRecovery | undefined; standing: SeasonStanding; counted: boolean;
}): ReactElement {
  const { t } = useTranslation();
  const { missing } = standing;
  // THE REST ASKED JUST NOW, the card read before the figures: what nothing brings yet is what was asked. The row said
  // « Demandée » then « En file » for half a second, and dropped the « 1 en cours » it had a moment before.
  const justAsked = standing.underWay && standing.onItsWay > 0 && standing.onlyAsked === 0
    && (recovery?.queued === true || recovery?.rung === null || recovery?.rung === "searched") ? standing.uncovered : 0;
  const onItsWay = standing.onItsWay + justAsked;
  const onlyAsked = standing.onlyAsked + justAsked;
  const figures = counted ? onItsWaySaid(onItsWay, onlyAsked) : null;
  const both = onlyAsked > 0 && onItsWay > onlyAsked;
  const queued = recovery?.queued === true;
  const requested = !queued && recovery !== undefined && standing.said ? recovery : null;
  // STOPPED OR REMOVED, the mark says that: the figures stand beside it, where they say more than it does.
  const ownWord = requested?.stopped === true || requested?.removed === true;
  const apart = ownWord ? both || (requested.removed === true && missing > 0) : requested === null && !queued;
  const looked = requested === null && !queued && standing.searching;
  return (
    <>
      {queued ? (
        <span className={seasonLeadMark()} data-before-count data-part="season/queued">
          <span className={chip({ tone: "info" })} data-tone="info">{both && figures !== null ? figures : t("screens.media.seasonWaitingOnPipeline")}</span>
          {both && figures !== null ? <>{" "}<span className={besideFiguresMark()}>{t("screens.media.seasonQueued")}</span></> : null}
        </span>
      ) : null}{" "}
      {requested === null ? null : (
        <SeasonRequested title={title} season={season} recovery={requested} figures={both && !ownWord ? figures : null} />
      )}{" "}
      {looked ? (
        <span className={seasonLeadMark()} data-before-count>
          {figures === null ? null : <span className={chip({ tone: "info" })} data-part="season/coming" data-tone="info">{figures}</span>}{" "}
          <span className={besideFiguresMark()} data-part="season/searching">{rungStanding({ rung: "searched", state: "now" })}</span>
        </span>
      ) : apart && figures !== null ? (
        <span className={chip({ tone: "info" })} data-part="season/coming" data-tone="info">{figures}</span>
      ) : null}
    </>
  );
}

/** The ladder's last rung: the folder is filed, and Plex is asked what it shows. */
const PLEX_CHECK = "verified";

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
 * STOPPED, IT SAYS WHO MOVES NEXT, in the name of the list its card waits in: « À traiter », and at what.
 *
 * FILED, ITS PLEX CHECK WAITING FOR AN ANSWER, nothing went wrong: « Arrêtée », in red, over « vérification dans Plex »
 * frightened for a season well in place (operator, 2027-01-01). It is said in place, and what is left to look at.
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
 * @param props.figures What comes and what is asked, said in the place of « Demandée »; null where it says all.
 * @returns The chip, and the rung once past the ask.
 */
export function SeasonRequested({ title, season, recovery, figures }: {
  title: string; season: number; recovery: SeasonRecovery; figures?: string | null;
}): ReactElement {
  const { t } = useTranslation();
  const removed = recovery.removed ? recovery.download : null;
  const inPlace = recovery.stopped === true && recovery.rung === PLEX_CHECK;
  const tone = inPlace ? "neutral" : recovery.stopped ? "danger" : "info";
  return (
    <span className={seasonLeadMark()} data-before-count>
      <span className={chip({ tone })} data-tone={tone} data-part="season/asked" data-asked-season={`${title}|${season}`}>
        {removed != null ? downloadChip(removed) : recovery.stopped ? t(inPlace ? "screens.media.seasonToCheck" : "screens.media.seasonStopped")
          : figures ?? t(recovery.asked ? "screens.media.seasonRequested" : "screens.media.seasonOnItsWay")}
      </span>
      {recovery.rung === null ? null : (
        <>
          {" "}
          <span className={figures == null ? upcomingMark() : besideFiguresMark()} data-part="season/standing">{removed != null ? downloadCardLine(removed) : inPlace ? t("screens.media.seasonInPlace")  : recovery.waits ? t("surfaces.ladder.torrentAwaited") : recovery.foundNothing ? nothingToTakeWord(recovery, t) : rungStanding({ rung: recovery.rung, state: recovery.state, download: recovery.download })}</span>
        </>
      )}
    </span>
  );
}
