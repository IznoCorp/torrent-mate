// The hero of a media sheet — the banner, the title, the metadata line, the
// rating — and the trailer row beneath it, or the sentence that says there is
// none. The element carrying `data-part="hero"` is this one and no other.
import { useEffect, useState } from "react";
import { posterArtwork, useEngineDrawing } from "../../lib/engine-drawing";
import { useTranslation } from "react-i18next";
import { NoInfo } from "./no-info";
import { Icon } from "../../ui/icon";
import { PosterArtwork } from "../../ui/poster";
import { SkeletonLine } from "../../ui/state-surfaces";
import { type MediaSheet, type Trailer } from "./types";
import type { MediaSheetFields } from "./sheet-fields";
import { heroImage, heroMeta, heroNote, heroText, heroTitle, heroWrap, noInfo, ratingSource, trailerPlay, trailerRow, trailerSourcePlace } from "./variants";
import { chip } from "../../ui/variants";
import { ratingOf } from "../../lib/byte-size";
import { owedWords } from "../../lib/owed-words";
import { marksUnbroken } from "../../lib/unbroken";

/**
 * The wide visual the banner draws: the backdrop, unless its picture failed.
 *
 * @param backdrop The sheet's wide visual, or null when it serves none.
 * @param failed The address a probe saw fail, or null.
 * @returns The backdrop, or null when the sheet serves none or its picture does not load.
 */
export function wideVisual(backdrop: string | null, failed: string | null): string | null {
  return backdrop === null || backdrop === failed ? null : backdrop;
}

/**
 * The address of a background picture that failed to load.
 *
 * A BACKGROUND HAS NO ERROR EVENT, so the picture is probed beside it: a backdrop
 * the server lists and cannot serve left the banner's tall muted ground and
 * nothing on it (the rehearsal's screen reading, finding 15), where the poster
 * was there to draw.
 *
 * @param address The picture's address, or null when there is none.
 * @returns The address once its load failed; null before, and for a picture that loads.
 */
function useFailedPicture(address: string | null): string | null {
  const [failed, setFailed] = useState<string | null>(null);
  useEffect(() => {
    if (address === null) return undefined;
    const probe = new Image();
    probe.onerror = () => setFailed(address);
    probe.src = address;
    return () => {
      probe.onerror = null;
    };
  }, [address]);
  return failed;
}

export function MediaHero({
  title,
  sheet,
  isFilm,
  backdrop: served,
  poster,
  trailer,
  inFlight,
  failed,
}: {
  title: string;
  sheet: (MediaSheet & MediaSheetFields) | null;
  /** True for a film, false for a series, null while the kind is in flight. */
  isFilm: boolean | null;
  /** The wide visual: a background, which has no error event — a probe beside it gives it one. */
  backdrop: string | null;
  /** The vertical poster, drawn when there is no backdrop: the tiles' own `PosterArtwork`, fallback included. */
  poster: string | null;
  trailer: Trailer | null;
  /** Whether the sheet's read is still out — a missing part is then a skeleton, never an answer. */
  inFlight: boolean;
  /** Whether the sheet's read FAILED — an absence is then unread, not answered. */
  failed: boolean;
}) {
  const { icons } = useEngineDrawing();
  const { t } = useTranslation();
  // THE BANNER PREFERS THE WIDE VISUAL AND FALLS BACK TO THE VERTICAL POSTER (row 641). The
  // poster is the tile's component, so a poster that fails draws the tile's fallback here
  // too; a backdrop that fails is no backdrop, and the banner falls back the same way.
  const backdrop = wideVisual(served, useFailedPicture(served));
  const artwork = backdrop ?? poster;
  // The images and the episodes' sheets are said beside what the folder lacks, below.
  const owed = (sheet?.owed ?? []).filter(({ kind }) => kind === "trailer" || kind === "episode_titles");
  const trailerOwed = owed.some((thing) => thing.kind === "trailer");
  return (
    <>
      <div
        className={heroWrap({ poster: Boolean(artwork) })}
        data-part="hero"
        data-no-poster={!artwork || undefined}
        data-backdrop-failed={(served !== null && backdrop === null) || undefined}
      >
        <div
          className={heroImage({ poster: Boolean(artwork) })}
          data-part="hero/background"
          aria-hidden="true"
          style={
            backdrop ? { backgroundImage: `url('${backdrop}')` } : undefined
          }
        >
          {!backdrop && poster ? (
            <PosterArtwork artwork={posterArtwork(icons, poster, title.split(" (")[0], isFilm === null ? undefined : isFilm ? "movie" : "show")} />
          ) : null}
        </div>
        <div className={heroText()} data-part="hero/content">
          <h2 className={heroTitle()} data-part="hero/title">
            {/* A TYPED ADDRESS WHOSE READ FAILED has no title to print: it says the
                title unread rather than an empty heading (B-508). */}
            {title ? marksUnbroken(title.split(" (")[0]) : inFlight ? <SkeletonLine width="half" />
              : failed ? t("screens.media.titleUnread") : null}
          </h2>
          <p className={heroMeta()}>
            {/* FIELD BY FIELD, NEVER BLOCK BY BLOCK, and this line is where the
                difference shows. Gated on the whole sheet being null, a
                placeholder carrying the title and not the year printed « année
                inconnue · Série » — an assertion about the KIND of a medium
                whose kind is in flight. The year, the kind and the runtime are
                three separate answers, and each waits for its own. */}
            {/* NO SHEET AT ALL is not the same as a sheet with fields
                missing, and this line has to keep both. A read that landed on
                nothing — an identifier nobody carries — has no year and no kind
                to wait for, and printing « année inconnue · Série » there
                asserts the KIND of a medium that does not exist. One honest
                sentence covers it, which is what the screen said before this
                line learned its fields. */}
            {sheet ? (
              <>
                {sheet?.year || (inFlight
                  ? <SkeletonLine width="short" />
                  // A FAILURE IS NOT AN ANSWER, here as under the trailer. « année
                  // inconnue » says the year is not known of this medium; after a
                  // 502 what is true is that nobody read it.
                  : t(failed ? "screens.media.yearUnread" : "screens.media.yearUnknown"))}
                {" · "}
                {isFilm === null ? (
                  inFlight
                    ? <SkeletonLine width="short" />
                    // THE KIND KEPT ITS BARE ANSWER between the two twins added
                    // for exactly this: over a failed read the line said
                    // « année non lue · inconnu Genres non lus », one word in
                    // three claiming the kind is unknown of this medium where
                    // the other two say nobody read it.
                    : t(failed ? "screens.media.kindUnread" : "screens.media.unknown")
                ) : isFilm ? (
                  t("common.film")
                ) : (
                  t("common.series")
                )}
                {sheet?.runtime ? ` · ${sheet.runtime} ${t("screens.media.minutesShort")}` : ""}
              </>
            ) : inFlight ? (
              <SkeletonLine width="half" />
            ) : (
              t("screens.media.metadataUnknown")
            )}{" "}
            {sheet?.genres?.length ? (
              <>
                <br />
                {sheet.genres.map((genre) => t(`screens.media.genreNames.${genre}`)).join(" · ")}
              </>
            ) : (
              <>
                <br />
                {inFlight
                  ? <SkeletonLine width="short" />
                  : t(failed ? "screens.media.genresUnread" : "screens.media.genresUnknown")}
              </>
            )}{" "}
            {sheet && isFilm === false && sheet.status ? (
              <>
                <br />
                {t("screens.media.seriesStatus", {
                  // french-ok: the INTERPOLATION placeholder, named by
                // `seriesStatus` in fr.json — renaming this half alone
                // leaves « Série {{statut}} » on screen.
                statut: t(`screens.media.statusNames.${sheet.status}`),
                })}
              </>
            ) : (
              ""
            )}
          </p>
          {sheet?.rating ? (
            <span className={heroNote()}>
              <Icon paths={icons.star} />
              {ratingOf(sheet.rating)}
              <span className={ratingSource()}>
                {" "}
                {t("screens.media.ratingSource")}
              </span>
            </span>
          ) : inFlight ? (
            // THE RATING IS A PART LIKE THE OTHERS, and drawing nothing for it
            // left the hero one line shorter until the read landed — an absence
            // that is neither an answer nor a wait.
            <SkeletonLine width="short" />
          ) : (
            ""
          )}
        </div>
      </div>

      {trailer ? (
        <a
          className={trailerRow()}
          data-part="media/trailer"
          href={`https://www.youtube.com/watch?v=${trailer.key}`}
          target="_blank"
          rel="noopener"
          data-yt={trailer.key}
        >
          <span className={trailerPlay()}>
            <Icon paths={icons.play} />
          </span>{" "}
          <span>
            {t("screens.media.trailer")}
            <small>{trailer.name}</small>
          </span>{" "}
          <span className={trailerSourcePlace()}>
            <span className={chip({ tone: "neutral" })} data-tone="neutral">
              <Icon paths={icons.ext} />
              YouTube
            </span>
          </span>
        </a>
      ) : inFlight ? (
        <p className={noInfo()}><SkeletonLine width="half" /></p>
      ) : trailerOwed ? null : (
        // A SENTENCE THAT SPEAKS FOR THE PROVIDER cannot be printed over a
        // read that never reached it. « Aucune bande-annonce fournie par le
        // provider » is an answer; after a failure the honest word is that
        // nobody knows.
        // AND THE TRAILER THE ENGINE FILED IS NOT « NONE » (row 409, D17): it searches in
        // languages the sheet's provider read does not ask, and files what it finds.
        // SAID EVEN WHEN THE PROVIDER IS SILENT: the folder holds it.
        // AND ITS FOLDER STILL BEING READ may hold one: nobody knows yet.
        <NoInfo>{t(sheet?.trailerFiled === true ? "screens.media.trailerFiled"
          : sheet?.folderBeingRead === true ? "screens.media.trailerBeingRead"
          : failed ? "screens.media.trailerUnread" : "screens.media.noTrailer")}</NoInfo>
      )}
      {/* WHAT THE FILED MEDIUM STILL MISSES, said even over a trailer to play: that one is the provider's page, not
        * a file of the library.
        */}
      {owed.map((thing) => <NoInfo key={thing.kind}>{owedWords(thing)}</NoInfo>)}
    </>
  );
}
