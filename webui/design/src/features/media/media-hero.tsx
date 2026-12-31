// The hero of a media sheet — the banner, the title, the metadata line, the
// rating — and the trailer row beneath it, or the sentence that says there is
// none. The element carrying `data-part="hero"` is this one and no other.
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { posterArtwork, useEngineDrawing } from "../../lib/engine-drawing";
import { useTranslation } from "react-i18next";
import { NoInfo } from "./no-info";
import { Icon } from "../../ui/icon";
import { PosterArtwork } from "../../ui/poster";
import { SkeletonLine } from "../../ui/state-surfaces";
import { type MediaSheet, type Trailer } from "./types";
import type { MediaSheetFields } from "./sheet-fields";
import { heroImage, heroMeta, heroNote, heroText, heroTitle, heroWide, heroWrap, noInfo, ratingSource, trailerPlay, trailerRow, trailerSourcePlace } from "./variants";
import { chip } from "../../ui/variants";
import { pictureRound, subscribeToPictureRounds } from "../../lib/picture-rounds";
import { ratingOf } from "../../lib/byte-size";
import { owedWords } from "../../lib/owed-words";
import { marksUnbroken } from "../../lib/unbroken";
import { wideArrival, wideArrived, wideImage } from "../../lib/wide-picture";

/**
 * Where a sheet's wide picture stands: the sheet has none, its file is coming, it was here when the sheet opened, it
 * came since, or it does not load.
 */
type WideStanding = "none" | "coming" | "first" | "arrived" | "failed";

/**
 * Follows the wide picture of one sheet, from the sheet's opening on.
 *
 * @param address The picture's address, or null when the sheet serves none.
 * @returns Where it stands.
 */
function useWidePicture(address: string | null): WideStanding {
  const [first] = useState(() => (address !== null && wideArrived(address) ? address : null));
  const [seen, setSeen] = useState<{ address: string; standing: "arrived" | "failed" } | null>(null);
  // A PICTURE THAT FAILED IS ASKED AGAIN when the link is back; the poster stays until it is here.
  const round = useSyncExternalStore(subscribeToPictureRounds, pictureRound, pictureRound);
  useEffect(() => {
    if (address === null || address === first) return undefined;
    let left = false;
    const say = (standing: "arrived" | "failed") => () => {
      if (!left) setSeen({ address, standing });
    };
    wideArrival(address).then(say("arrived"), say("failed"));
    return () => {
      left = true;
    };
  }, [address, first, round]);
  if (address === null) return "none";
  if (address === first) return "first";
  return seen?.address === address ? seen.standing : "coming";
}

/**
 * The wide picture's layer: the image that was loaded, put there before the frame is painted.
 *
 * @param properties The picture's address, and whether it fades in over what the banner already draws.
 * @returns The layer.
 */
function WideLayer({ address, fades }: { address: string; fades: boolean }) {
  const layer = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const image = wideImage(address);
    if (image !== undefined) layer.current?.replaceChildren(image);
  }, [address]);
  return <span ref={layer} className={heroWide({ fades })} data-part="hero/wide" />;
}

/**
 * The poster the banner keeps: the first one it had.
 *
 * THE TAP'S AND THE SHEET'S MAY BE TWO FILES of one poster: the second, put in the first one's place, blanked the banner
 * for as long as it took to come.
 *
 * @param poster The poster as the sheet's read now says it.
 * @returns The first poster given, or null while none was.
 */
function useFirstPoster(poster: string | null): string | null {
  const [first, setFirst] = useState(poster);
  if (first === null && poster !== null) setFirst(poster);
  return first ?? poster;
}

export function MediaHero({
  title,
  sheet,
  isFilm,
  backdrop,
  poster: served,
  trailer,
  inFlight,
  failed,
}: {
  title: string;
  sheet: (MediaSheet & MediaSheetFields) | null;
  /** True for a film, false for a series, null while the kind is in flight. */
  isFilm: boolean | null;
  /** The wide visual, drawn once its file is here. */
  backdrop: string | null;
  /** The vertical poster, drawn until the backdrop is, or in its place: the tiles' own `PosterArtwork`. */
  poster: string | null;
  trailer: Trailer | null;
  /** Whether the sheet's read is still out — a missing part is then a skeleton, never an answer. */
  inFlight: boolean;
  /** Whether the sheet's read FAILED — an absence is then unread, not answered. */
  failed: boolean;
}) {
  const { icons } = useEngineDrawing();
  const { t } = useTranslation();
  // THE BANNER PREFERS THE WIDE VISUAL, AND IS NEVER EMPTY MEANWHILE (row 641; the operator, 2026-12-30). A wide picture
  // read ahead stands from the first frame, alone. One still coming leaves the poster the tap already drew, and is laid
  // over it once decoded, fading in (`heroWide`); one that fails, or that nobody serves, leaves it for good.
  const wide = useWidePicture(backdrop);
  const poster = useFirstPoster(served);
  const wideDrawn = wide === "first" || wide === "arrived";
  const artwork = poster !== null || wideDrawn || wide === "coming";
  // The images and the episodes' sheets are said beside what the folder lacks, below.
  const owed = (sheet?.owed ?? []).filter(({ kind }) => kind === "trailer" || kind === "episode_titles");
  const trailerOwed = owed.some((thing) => thing.kind === "trailer");
  return (
    <>
      <div
        className={heroWrap({ poster: artwork })}
        data-part="hero"
        data-no-poster={!artwork || undefined}
        data-backdrop-failed={wide === "failed" || undefined}
      >
        <div
          className={heroImage({ poster: artwork })}
          data-part="hero/background"
          aria-hidden="true"
        >
          {poster !== null && wide !== "first" ? (
            <PosterArtwork artwork={posterArtwork(icons, poster, title.split(" (")[0], isFilm === null ? undefined : isFilm ? "movie" : "show")} />
          ) : null}
          {backdrop !== null && wideDrawn ? (
            <WideLayer address={backdrop} fades={wide === "arrived"} />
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
