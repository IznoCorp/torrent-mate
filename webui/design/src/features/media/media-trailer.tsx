// The trailer's row beneath the hero, or the sentence that says there is none, and what the filed medium still misses
// of it.
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { Icon } from "../../ui/icon";
import { SkeletonLine } from "../../ui/state-surfaces";
import { chip } from "../../ui/variants";
import { owedWords } from "../../lib/owed-words";
import { NoInfo } from "./no-info";
import { type MediaSheet, type Trailer } from "./types";
import type { MediaSheetFields } from "./sheet-fields";
import { noInfo, trailerPlace, trailerPlay, trailerRow, trailerSourcePlace } from "./variants";

/**
 * The row that opens a trailer where the provider keeps it.
 *
 * @param props.trailer The trailer.
 * @returns The link.
 */
export function TrailerRow({ trailer }: { trailer: Trailer }): ReactElement {
  const { icons } = useEngineDrawing();
  const { t } = useTranslation();
  return (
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
  );
}

/**
 * The trailer's place on a sheet.
 *
 * @param props.sheet The sheet as read, null before it is.
 * @param props.trailer The trailer it serves.
 * @param props.inFlight Whether the read is still out: a missing trailer is then a skeleton.
 * @param props.failed Whether the read failed: an absence is then unread, not answered.
 * @returns The row or its sentence, and what is still owed.
 */
export function MediaTrailer({ sheet, trailer, inFlight, failed }: {
  sheet: (MediaSheet & MediaSheetFields) | null;
  trailer: Trailer | null;
  inFlight: boolean;
  failed: boolean;
}): ReactElement {
  const { t } = useTranslation();
  // The images and the episodes' sheets are said beside what the folder lacks, below.
  const owed = (sheet?.owed ?? []).filter(({ kind }) => kind === "trailer" || kind === "episode_titles");
  const trailerOwed = owed.some((thing) => thing.kind === "trailer");
  return (
    <div className={trailerPlace()}>
      {trailer ? (
        <TrailerRow trailer={trailer} />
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
    </div>
  );
}
