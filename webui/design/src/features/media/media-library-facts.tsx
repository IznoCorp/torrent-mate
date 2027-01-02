// What the library holds of a medium: not owned, a film owned, or a series
// with its seasons, aired and owned counts and completeness — and the season
// list beneath.
import type { AcquisitionStanding } from "../../lib/film-request";
import type { MediaSeasons } from "./queries";
import { comingInAll, onlyAskedInAll, type SeasonAsks } from "../../lib/season-rows";
import type { ReactNode } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import { sheetHeadingPlace } from "./variants";
import { type MediaSheet } from "./types";
import { SkeletonLine } from "../../ui/state-surfaces";
import { SeasonList } from "./season-list";
import type { ServedEpisodeStates } from "./episode-states";
import type { CatalogSeason, MediaSheetFields } from "./sheet-fields";
import { factKey, factsPanel, keyValueRow, sectionHeading } from "../../ui/variants";
import { Chip } from "../../ui/chip";
import { type FollowStanding } from "./follow-of";
import { trackLines } from "./video-tracks";
import { useRights } from "../../lib/account";
import { lacksOf } from "../../lib/lacks";
import { owedWords } from "../../lib/owed-words";
import { wholly, type MediaFiles } from "../../lib/media-files";
import { catalogueWords, knownCatalogue } from "../../lib/media-sheet";

/**
 * The names of the video files of a film, or what the read says in their place.
 *
 * @param files The files read, absent when it was not asked.
 * @param t The translator.
 * @returns The names joined; « non lu » for a read that failed, left a folder unmeasured or
 *     found no video; null while it is still out.
 */
function fileNames(
  files: { isError: boolean; data: MediaFiles | undefined } | undefined,
  t: TFunction,
): ReactNode | null {
  if (files === undefined) return null;
  if (files.data !== undefined) {
    return wholly(files.data) && files.data.videos.length > 0
      ? files.data.videos.map((video) => video.name).join(", ")
      : t("screens.media.unread");
  }
  return files.isError ? t("screens.media.unread") : null;
}

/**
 * What the files hold, in three rows: the image, the audio and the subtitles.
 *
 * @param props.files The files read.
 * @returns The rows; a wait while the read is out, « non lu » once it failed, nothing where there is no video, every folder read.
 */
function TrackRows({ files }: { files: { isError: boolean; data: MediaFiles | undefined } | undefined }): ReactNode {
  const { t } = useTranslation();
  if (files === undefined) return null;
  const lines = files.data === undefined ? undefined : trackLines(files.data, t);
  if (lines === null) return null;
  return (["image", "audio", "subtitles"] as const).map((line) => (
    <div className={keyValueRow()} data-part="key-value" data-line={line} key={line}>
      <span>{t(`screens.media.tracks.${line}`)}</span>
      <span>{lines?.[line] ?? (files.isError ? t("screens.media.unread") : <SkeletonLine width="short" />)}</span>
    </div>
  ));
}

/**
 * The videos of the folder that count as nothing held, in their row: those that are no known episode's, and the empty.
 *
 * @param props.files The files read.
 * @returns The row; nothing while they are unread, nor when every video counts.
 */
function UncountedVideosRow({ files }: { files: { data: MediaFiles | undefined } | undefined }): ReactNode {
  const { t } = useTranslation();
  if (files?.data === undefined) return null;
  const { videos, unplacedVideos } = files.data;
  const empty = videos.filter((one) => one.sizeBytes === 0).length;
  // A FILE IS SAID ONCE: an empty one is empty, whatever its name says.
  const noEpisode = videos.filter((one) => one.sizeBytes > 0 && unplacedVideos.includes(one.name)).length;
  const said = [
    ...(noEpisode > 0 ? [t("screens.media.uncountedVideos.noEpisode", { count: noEpisode })] : []),
    ...(empty > 0 ? [t("screens.media.uncountedVideos.empty", { count: empty })] : []),
  ];
  return said.length === 0 ? null : (
    <div className={keyValueRow()} data-part="key-value" data-line="uncounted-videos">
      <span>{t("screens.media.uncountedVideos.label")}</span>
      <span>{said.join(", ")}</span>
    </div>
  );
}

/**
 * Whether the release taken for a film was freeleech, in its row.
 *
 * @param props.stated What its tracker stated; « unread » when the downloads that hold it could not be read.
 * @returns The row; nothing where nothing says.
 */
function FreeleechRow({ stated }: { stated: boolean | "unread" | null }): ReactNode {
  const { t } = useTranslation();
  return stated === null ? null : (
    <div className={keyValueRow()} data-part="key-value" data-line="release-freeleech">
      <span>{t("screens.media.releaseFreeleech")}</span>
      <span>{t(`screens.media.${stated === "unread" ? "unread" : stated ? "releaseFreeleechYes" : "releaseFreeleechNo"}`)}</span>
    </div>
  );
}

export function MediaLibraryFacts({
  sheet,
  isFilm,
  owns,
  ownershipKnown,
  inFlight,
  acquiring = false,
  requestStanding = null,
  requestUnread = false,
  followUnread = false,
  releaseFreeleech = null,
  followed,
  followTitle,
  seasons,
  owned,
  missing,
  coming = {},
  comingNumbers,
  asks,
  offCatalogue,
  undated,
  uncounted,
  apart = 0,
  own,
  aired,
  pct,
  catalog,
  title,
  seasonsInFlight,
  seasonsFailed,
  failed,
  sheetInFlight,
  files,
  servedStates,
  servedPending,
}: {
  /** The episode states the server derived for a followed show — handed to the season list. */
  servedStates?: ServedEpisodeStates;
  /** A followed show whose completeness answer is still out — handed to the season list. */
  servedPending?: boolean;
  /**
   * The files the library holds of this medium, as the server measured them. The « Fichier »
   * row states their names: a name composed from the title (`Titre.2026.MULTi.1080p.mkv`)
   * is a name nobody has read.
   */
  files?: { isPending: boolean; isError: boolean; data: MediaFiles | undefined };
  sheet: (MediaSheet & MediaSheetFields) | null;
  /** True for a film, false for a series, null while the kind is unknown. */
  isFilm: boolean | null;
  /** Whether the sheet's read is still out — a wait is drawn only while there is one. */
  inFlight: boolean;
  owns: boolean;
  /**
   * Whether ownership has arrived at all. This block CHOOSES A BRANCH on it —
   * not owned, film owned, series owned — so a default here is not one wrong
   * field but a wrong block: « Possédés 0 », « Complétude 0 % » with a warning
   * pip and a season list of missing episodes, about a medium the reader may
   * not own, replaced by « non » a moment later.
   */
  ownershipKnown: boolean;
  /**
   * Whether an acquisition of this film is live (its card stands in « En cours » or « À traiter »): the
   * block then says so under « non », which alone read as « nothing is happening ».
   */
  acquiring?: boolean;
  /** Where the film's request stands (`acquisitionStanding`): « en cours » is said only of one that moves. */
  requestStanding?: AcquisitionStanding | null;
  /** Whether what is being acquired could not be read: of a film not held, the row then says so. */
  requestUnread?: boolean;
  /** Whether the follows could not be read — handed to the season list, with the queue's failure. */
  followUnread?: boolean;
  /**
   * What the tracker stated of the release taken for this film, when the download client still holds it: true
   * freeleech, false counted, null when nothing says, « unread » when the client could not be read. The torrent's card
   * and panel say it; the sheet says it too.
   */
  releaseFreeleech?: boolean | "unread" | null;
  followed: boolean;
  /** Where the follow stands: read by « Informations », which prints « Suivi » once for the whole sheet. */
  standing: FollowStanding;
  /** The title the season act addresses — see `SeasonList`. */
  followTitle: string;
  seasons: [number, number | null, number][];
  /** The episode numbers held, season by season — handed to the season list. */
  owned: MediaSeasons["owned"] | undefined;
  /** The aired episodes not held, season by season, as the server serves them — handed to the season list. */
  missing?: MediaSeasons["missing"];
  /** Of those, how many of each season something brings, and their numbers — handed to the season list. */
  coming?: Record<number, number>;
  comingNumbers?: MediaSeasons["onItsWay"];
  /** What is asked of the show and not taken yet: counted here, and handed to the season list. */
  asks?: SeasonAsks;
  /** How many held numbers each season's catalogue does not list — handed to the season list. */
  offCatalogue: Record<string, number>;
  /** How many held episodes of each season carry no air date and are not past its catalogue — handed to the season list. */
  undated?: Record<string, number>;
  /** How many held episodes of each season lie beyond its known aired count — handed to the season list. */
  uncounted?: Record<string, number>;
  /** Every held episode the figures above do not count: past the catalogue, or with no air date (row 754). */
  apart?: number;
  own: number;
  aired: number;
  pct: number | null;
  catalog: CatalogSeason[];
  title: string;
  /** Whether the seasons' read is still out — a missing count is then a skeleton, never « inconnu ». */
  seasonsInFlight: boolean;
  /**
   * Whether the seasons' read FAILED. Every number in the owned-series block is
   * derived from it, so after a failure they are not zero: they are unknown.
   * `seasonsInFlight` alone left « Possédés 0 » printed from a read that never
   * arrived, between two lines that had the honesty to say « inconnu ».
   */
  seasonsFailed: boolean;
  /**
   * Whether the SHEET's read failed. Ownership is unknown either way, but the
   * word differs: « inconnue » says nobody holds the answer about this medium,
   * and after a failure what is true is that nobody read it.
   */
  failed: boolean;
  /** Whether the SHEET's read is still out — the season list's episode lists come from it. */
  sheetInFlight: boolean;
}) {
  const { t } = useTranslation();
  const rights = useRights();
  const onlyAsked = onlyAskedInAll(asks);
  const known = knownCatalogue(catalog);
  const lacks = lacksOf(sheet?.lacks);
  return (
    <div>
      <h2 className={`${sectionHeading()} ${sheetHeadingPlace()}`} data-part="heading">
        {t("screens.media.library")}
      </h2>
      <div className={factsPanel()} data-part="panel">
      {!ownershipKnown ? (
        // WAITING ONLY WHILE THERE IS SOMETHING TO WAIT FOR. Once the read has
        // answered — with nothing, or with a failure — ownership is unknown for
        // good, and four shimmering lines forever say the opposite.
        <>
          <div className={keyValueRow()} data-part="key-value">
            <span>{t("screens.media.inLibrary")}</span>
            <span>
              {inFlight
                ? <SkeletonLine width="short" />
                : t(failed ? "screens.media.unreadFeminine" : "screens.media.unknownFeminine")}
            </span>
          </div>
          <div className={keyValueRow()} data-part="key-value">
            <span>{t("screens.media.seasons")}</span>
            <span>
              {inFlight
                ? <SkeletonLine width="half" />
                : t(failed ? "screens.media.unread" : "screens.media.unknown")}
            </span>
          </div>
        </>
      ) : (
        // AND THE KIND DECIDES THE SHAPE OF THE OWNED BLOCK, so with ownership
        // known and the kind still out the rows wait rather than take the
        // series' shape — the same rule one level up.
        isFilm === null && owns ? (
          // OWNERSHIP IS KNOWN HERE — it is the kind that is not. So the first
          // row ANSWERS, and only the rows whose very existence depends on the
          // kind wait. Printing « inconnue » about a fact this branch was
          // chosen by is the defect one level down from the one it repairs, and
          // it stood three blocks above a « Supprimer de la médiathèque ».
          <div className={keyValueRow()} data-part="key-value">
            <span>{t("screens.media.inLibrary")}</span>
            <span><Chip tone="success" label={t("screens.media.yes")} /></span>
          </div>
        ) : !owns ? (
          <>
            <div className={keyValueRow()} data-part="key-value">
              <span>{t("screens.media.inLibrary")}</span>
              <span><Chip tone="neutral" label={t("screens.media.no")} /></span>
            </div>
            {/* « SUIVI » IS NOT PRINTED HERE: « Informations » says it, once for the sheet. What
                this block owes is what is on its way to the library. */}
            {acquiring || requestStanding !== null || (requestUnread && isFilm === true) ? (
              <div className={keyValueRow()} data-part="key-value" data-line="acquisition">
                <span>{t("screens.media.acquisition")}</span>
                <span>
                  {requestUnread ? t("screens.media.unreadFeminine")
                    : <Chip tone={requestStanding?.tone ?? "info"} label={requestStanding?.label ?? t("screens.media.acquisitionInFlight")} wraps />}
                </span>
              </div>
            ) : null}
            <FreeleechRow stated={releaseFreeleech} />
            {known !== null ? (
              <div className={keyValueRow()} data-part="key-value" data-line="catalogue">
                <span>{`${t("screens.media.catalogue")} ${isFilm ? "" : t("screens.media.catalogueKnown")}`}</span>
                {/* THE SAME WORDS THE FOLLOW PANEL SAYS OF IT (`lib/media-sheet.ts`, row 786). */}
                <span>{catalogueWords(known)}</span>
              </div>
            ) : (
              ""
            )}
          </>
        ) : isFilm ? (
          <>
            <div className={keyValueRow()} data-part="key-value">
              <span>{t("screens.media.owned")}</span>
              <span><Chip tone="success" label={t("screens.media.yes")} /></span>
            </div>
            {/* A FILE'S NAME is advanced information: what it holds is said in words below. */}
            {rights.holds("library.details") ? (
              <div className={keyValueRow()} data-part="key-value">
                <span>{t("screens.media.file")}</span>
                <span className={factKey()}>
                  {fileNames(files, t) ?? <SkeletonLine width="short" />}
                </span>
              </div>
            ) : null}
            <TrackRows files={files} />
            <UncountedVideosRow files={files} />
            <FreeleechRow stated={releaseFreeleech} />
          </>
        ) : (
          <>
            <div className={keyValueRow()} data-part="key-value">
              <span>{t("screens.media.seasons")}</span>
              {/* THE SEASONS' FAILURE IS A FAILURE TOO. The twins were threaded
                  in for the SHEET's read and these three rows derive from the
                  other one, so a failed seasons read printed « inconnu » —
                  unknown of this series — where what is true is that nobody
                  read it. */}
              <span>{seasons.length || (seasonsInFlight
                ? <SkeletonLine width="short" />
                : t(seasonsFailed ? "screens.media.unread" : "screens.media.unknown"))}</span>
            </div>
            <div className={keyValueRow()} data-part="key-value">
              <span>{t("screens.media.airedEpisodes")}</span>
              <span>{aired || (seasonsInFlight
                ? <SkeletonLine width="short" />
                : t(seasonsFailed ? "screens.media.unread" : "screens.media.unknown"))}</span>
            </div>
            <div className={keyValueRow()} data-part="key-value">
              <span>{t("screens.media.ownedPlural")}</span>
              {/* A NUMBER IS AN ASSERTION TOO. `own` is derived from the
                  seasons read, so while that read is out it is zero — « you own
                  none of it », printed between two lines that say they do not
                  know yet. */}
              {/* AND A READ THAT FAILED IS NOT A ZERO EITHER. `own` is derived
                  from the seasons read; with that read errored the number below
                  says « you own none of it » about a question nobody answered. */}
              <span>
                {seasonsInFlight
                  ? <SkeletonLine width="short" />
                  : seasonsFailed
                    ? t("screens.media.unread")
                    : own}
              </span>
            </div>
            {/* WHAT COMES, beside what is held and never in it: the figure every other screen says of the show. */}
            {comingInAll(coming) > onlyAsked && !seasonsInFlight && !seasonsFailed ? (
              <div className={keyValueRow()} data-part="key-value" data-line="coming">
                <span>{t("screens.media.onItsWay")}</span>
                <span>{comingInAll(coming) - onlyAsked}</span>
              </div>
            ) : null}
            {onlyAsked > 0 && !seasonsInFlight && !seasonsFailed ? (
              <div className={keyValueRow()} data-part="key-value" data-line="asked">
                <span>{t("screens.media.onlyAsked")}</span>
                <span>{onlyAsked}</span>
              </div>
            ) : null}
            <div className={keyValueRow()} data-part="key-value">
              <span>{t("screens.media.completeness")}</span>
              <span>
                {/* A PIP IS A SIGNAL, and a signal beside a shimmering line is
                    an answer beside a wait: « neutral » said about a
                    completeness nobody has computed yet. It waits with the
                    value it qualifies. */}
                {pct === null && seasonsInFlight ? <SkeletonLine width="short" /> : (
                  <Chip tone={pct === 100 ? "success" : pct === null ? "neutral" : "warning"}
                    // THE PERCENTAGE IS FLOORED (row 801), so 2 held of 300 aired is 0: « 0 % »
                    // beside « Possédés 2 » denied what the row above it had just counted.
                    label={pct === null ? t("screens.media.unknownFeminine")
                      : pct === 0 && own > 0 ? t("screens.media.underOnePercent") : pct + " %"} />
                )}
              </span>
            </div>
            {/* WHAT IS HELD AND NOT COUNTED, said apart (row 754, § 13): the figures above count what aired and is
                held; files past the catalogue or with no air date are never added to « Possédés ». Drawn only
                when there are some. */}
            {apart > 0 && !seasonsInFlight && !seasonsFailed ? (
              <div className={keyValueRow()} data-part="key-value" data-line="apart">
                <span>{t("screens.media.apart")}</span>
                <span>{apart}</span>
              </div>
            ) : null}
            <TrackRows files={files} />
            <UncountedVideosRow files={files} />
          </>
        )
      )}
      {/* WHAT THE FOLDER STILL LACKS, or holds for want of better: filed all the same, and said. */}
      {owns ? ([
        ["lacks", lacks.folderUnread ? t("screens.media.unread") : lacks.missing],
        ["standsIn", lacks.standIn],
        ["unchecked", lacks.unread],
      ] as const).map(([line, said]) =>
        said === null ? null : (
          <div key={line} className={keyValueRow()} data-part="key-value" data-line={line}>
            <span>{t(`screens.media.${line}`)}</span>
            <span>{said}</span>
          </div>
        )) : null}
      {owns && sheet?.folderBeingRead === true ? (
        <div className={keyValueRow()} data-part="key-value" data-line="being-read">
          <span>{t("screens.media.folder")}</span>
          <span>{t("screens.media.folderBeingRead")}</span>
        </div>
      ) : null}
      {/* AND WHEN IT IS ASKED FOR AGAIN: the hero says it of the trailer and the titles alone. */}
      {owns ? (sheet?.owed ?? []).filter(({ kind }) => kind !== "trailer" && kind !== "episode_titles").map((thing) => (
        <div key={thing.kind} className={keyValueRow()} data-part="key-value" data-line="owed">
          <span>{owedWords(thing)}</span>
        </div>
      )) : null}
      </div>
      <SeasonList
        followed={followed}
        followTitle={followTitle}
        failed={failed}
        ownershipKnown={ownershipKnown}
        sheetInFlight={sheetInFlight}
        sheet={sheet}
        seasons={seasons}
        owned={owned}
        missing={missing}
        coming={coming}
        comingNumbers={comingNumbers}
        asks={asks}
        offCatalogue={offCatalogue}
        undated={undated}
        uncounted={uncounted}
        owns={owns}
        catalog={catalog}
        title={title}
        servedStates={servedStates}
        servedPending={servedPending}
        followUnread={followUnread}
        requestUnread={requestUnread}
        seasonsInFlight={seasonsInFlight}
      />
    </div>
  );
}
