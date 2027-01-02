// The people of a media sheet: the directors or the creators, then the
// cast strip — or the sentence that says the cast is unknown.
import type { CSSProperties } from "react";
import { useTranslation } from "react-i18next";
import { NoInfo } from "./no-info";
import { SkeletonLine } from "../../ui/state-surfaces";
import type { MediaSheet } from "./types";
import type { MediaSheetFields } from "./sheet-fields";
import { factsPanel, keyValueRow, sectionHeading } from "../../ui/variants";
import { castCaption, castFigure, castList, castPortrait, linkNames, linkRow, noInfo, sheetHeadingPlace, sheetPanelPlace } from "./variants";
import { initials } from "../../lib/titles";
import { roleWords } from "../../lib/role-words";
import { SheetCompanies } from "./sheet-companies";
import { SheetNameLink } from "./sheet-link";

/**
 * How many columns share a cast out over balanced rows: one row up to four, then two, five a row at the most.
 *
 * @param count How many are in it.
 * @returns The columns.
 */
const castColumns = (count: number): number => (count <= 4 ? 4 : Math.min(5, Math.ceil(count / 2)));

/** The same where the place is wide: one row up to six, then two, six a row at the most. */
const wideCastColumns = (count: number): number => (count <= 6 ? Math.max(5, count) : Math.min(6, Math.ceil(count / 2)));

export function MediaCast({
  sheet,
  isFilm,
  inFlight,
  failed,
  knownOnly = false,
}: {
  sheet: (MediaSheet & MediaSheetFields) | null;
  /** True for a film, false for a series, null while the kind is in flight. */
  isFilm: boolean | null;
  /** Whether the sheet's read FAILED — an absence is then unread, not answered. */
  failed: boolean;
  /** Whether the sheet's read is still out — a missing part is then a skeleton, never an answer. */
  inFlight: boolean;
  /** Draws nothing of what is not known, for a place that says no « inconnu » (Découvrir's card). */
  knownOnly?: boolean;
}) {
  const { t } = useTranslation();
  // The served sheet's own portraits, keyed by the name each belongs to.
  const portraits = (sheet?.castPortraits ?? {}) as Record<string, string>;
  // WHO MADE IT BY ID, where the sheet knows it: each name then leads to its page.
  const people = isFilm === false ? sheet?.creatorPeople : isFilm || sheet?.directorPeople?.length ? sheet?.directorPeople : sheet?.creatorPeople;
  const credited = isFilm === false ? sheet?.creators : isFilm || sheet?.directors?.length ? sheet?.directors : sheet?.creators;
  // Nobody known is « Réalisateur : inconnu », in the singular whatever the language makes of a count of zero.
  const count = credited?.length || 1;
  if (knownOnly && !credited?.length && !sheet?.cast?.length) return null;
  return (
    <div>
      <h2 className={`${sectionHeading()} ${sheetHeadingPlace()}`} data-part="heading">
        {/* A WAIT THAT NEVER ENDS IS NOT A WAIT. With the read landed on
            nothing — a stale bookmark — the kind is unknown for good, and a
            shimmering line over it says « any moment now » forever, on a screen
            whose body is not even marked busy. The hero's own line answers
            « inconnu » there, and these two must answer the same. */}
        {isFilm === null ? (
          inFlight
            ? <SkeletonLine width="half" />
            // A HEADING THAT IS THE BARE WORD « inconnu » over a row reading
            // « inconnu | inconnu » is three unknowns where one fact is
            // missing. After a failure the heading is the section's SUBJECT —
            // which is known, it is the distribution — and the kind's own
            // absence is said once, in the metadata line above.
            : t(failed ? "screens.media.castHeadingUnread" : "screens.media.unknown")
        ) : isFilm ? (
          t("screens.media.castHeadingFilm")
        ) : (
          t("screens.media.castHeadingSeries")
        )}
      </h2>
      {knownOnly && !credited?.length ? null : (
        <div className={`${factsPanel()} ${sheetPanelPlace()}`} data-part="panel">
          <div className={people?.length ? `${keyValueRow()} ${linkRow()}` : keyValueRow()} data-part="key-value">
            <span>
              {isFilm === null ? (
                inFlight
                  ? <SkeletonLine width="short" />
                  : t(failed ? "screens.media.creditUnread" : "screens.media.unknown")
              ) : isFilm ? (
                t("screens.media.directors", { count })
              ) : (
                t("screens.media.creators", { count })
              )}
            </span>
            <span className={people?.length ? linkNames() : undefined}>
              {people?.length ? people.map((person) => (
                <SheetNameLink key={person.id} target={{ to: "/person/$personId", id: person.id }}>{person.name}</SheetNameLink>
              )) : credited?.join(", ") ||
                (inFlight
                ? <SkeletonLine width="short" />
                : t(failed ? "screens.media.unread" : "screens.media.unknown"))}
            </span>
          </div>
          {sheet ? <SheetCompanies sheet={sheet} /> : null}
        </div>
      )}
      {sheet?.cast?.length ? (
        <div
          className={castList()}
          data-part="cast"
          // WHERE THE CAST IS A GRID (Découvrir's card): the columns that share it out over balanced rows.
          style={{
            "--cast-columns": castColumns(sheet.cast.length), "--cast-wide-columns": wideCastColumns(sheet.cast.length),
          } as CSSProperties}
          data-noswipe=""
          tabIndex={0}
          role="group"
          // THE LABEL A SCREEN READER HEARS IS THE KIND TOO, and with the
          // kind unknown the honest name is the section's subject rather than
          // a guess at which of the two it is.
          aria-label={
            isFilm === null
              ? t(failed ? "screens.media.castHeadingUnread" : "screens.media.unknown")
              : isFilm
                ? t("screens.media.castHeadingFilm")
                : t("screens.media.castHeadingSeries")
          }
        >
          {sheet.cast.map((cast) => {
            const face = (
              <>
                <span className={castPortrait()} data-part="cast/avatar">
                  {portraits[cast.name] ? (
                    <img src={portraits[cast.name]} alt="" loading="lazy" />
                  ) : (
                    initials(cast.name)
                  )}
                </span>
                <figcaption className={castCaption()}>
                  <b className={cast.personId ? "text-primary-text" : undefined}>{cast.name}</b>
                  <span>{cast.role ? roleWords(cast.role, t) : t("screens.media.roleUnknown")}</span>
                </figcaption>
              </>
            );
            return (
              <figure key={cast.name} className={castFigure()}>
                {cast.personId ? (
                  <SheetNameLink target={{ to: "/person/$personId", id: cast.personId }} className="block">{face}</SheetNameLink>
                ) : face}
              </figure>
            );
          })}
        </div>
      ) : inFlight ? (
        <p className={noInfo()}><SkeletonLine width="half" /></p>
      ) : knownOnly ? null : (
        <NoInfo>{t(failed ? "screens.media.castUnread" : "screens.media.castUnknown")}</NoInfo>
      )}
    </div>
  );
}
