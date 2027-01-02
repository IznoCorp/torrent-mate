// The centre of the product: ONE media sheet for every medium, at its own
// address (`/media/:provider/:id`). This file holds the screen — the address,
// the two reads, what is derived from them, and the composition; each part of
// the sheet is a component beside it.
//
// Fixed order, and the order is the promise: hero → trailer → synopsis →
// cast → library state (+ seasons) → identifiers → actions. The only
// variations are the ones nature imposes — a director and a runtime for a
// film, a creator, a status and a catalogue for a series. What is missing is
// written « inconnu », never hidden.
//
// React escapes text natively, so there is no `escapeHtml` here: every string
// below is a JSX child or an attribute value, which is already safe.
//
// The ACTION buttons carry `data-toast` / `data-del` / `data-follow` +
// `data-fkind` and NO `onClick`: the document-level click delegation the
// legacy engine still runs is the seam this screen leans on, exactly as the
// panel does. The trailer is a plain `<a>` WITHOUT `data-navgo` — that same
// delegation must not preventDefault an external link.
import { QueuedActs } from "../../ui/queued-acts";
import { useEngineDrawing } from "../../lib/engine-drawing";
import type { ReactNode } from "react";
import { useParams } from "@tanstack/react-router";
import type { MediaKind } from "../../lib/held-identity";
import { useTranslation } from "react-i18next";
import { useDesk } from "../../lib/desk";
import { sheetBody, sheetColumn, sheetColumns, sheetHeadingPlace, sheetPart, sheetWaits, synopsisText } from "./variants";
import { type MediaSheet, type Trailer } from "../../features/media/types";
import { useStoreContent } from "../../lib/store-access";
import { carriedSheet, folderAwaited, refusedSince, comingBySeason, completenessHeld, apartOf, asksOf, offCatalogueBySeason, seasonTally, seasonsHeld, useFollowCompleteness, useMediaFiles, useMediaSeasons, useMediaSheet, useSheetEpisodesAfterwards } from "./queries";
import { backAction, body as bodyClass, screen, screenBar, scrollport, sectionHeading, screenBarNote } from "../../ui/variants";
import { Icon } from "../../ui/icon";
import { SkeletonLine, SurfaceError } from "../../ui/state-surfaces";
import { ProviderSilent } from "./provider-silent";
import { MediaCast } from "./media-cast";
import { MediaHero } from "./media-hero";
import { MediaDetails } from "./media-details";
import { MediaLibraryFacts } from "./media-library-facts";
import { EpisodeOpening } from "./episode-row";
import { servedEpisodeStates } from "./episode-states";
import type { Follow, MediaSheetFields } from "./sheet-fields";
import { useRights } from "../../lib/account";
import { bridge } from "../../lib/shell-doors";
import { catalogueSeasons } from "../../lib/media-sheet";
import { followOf, followStanding } from "./follow-of";
import { DecisionBlock } from "../acquisition/decision-block";
import { cardPanelAddress } from "../acquisition/card-markup";
import { useShowJourneys } from "../acquisition/show-journeys";
import { useCheckedCard, useLiveCard, useRequestsUnread } from "./film-acquisition";
import { acquisitionStanding, asksReplacement } from "../../lib/film-request";
import { saidOfRelease, useReleaseFreeleech } from "./release-freeleech";
import { leftByTheTriage } from "../../lib/arrival-slots";
import type { Unread } from "../../lib/unread";
import type { Action } from "../../ui/panel/contract";
import { SheetUnread } from "./sheet-unread";
import { marksUnbroken } from "../../lib/unbroken";
import { MediaTrailer } from "./media-trailer";

/**
 * What the route hands the screen, owned by other features, so they compose in
 * the route: the follows and their pauses, and the cross-seed block drawn for the address.
 */
export type MediaScreenProperties = {
  readFollows: () => unknown[];
  /** Why the follows could not be read, when they could not: none is then no answer. */
  followsUnread?: Unread | null;
  /** The pauses the account is offered on a follow, the acquisition feature's own acts. */
  followPauses: (follow: Follow) => Action[];
  crossSeed: (provider: string, id: string, kind?: MediaKind) => ReactNode;
  /** « Vu par », the playback feature's block; `aired` is how many episodes of a show have aired. */
  seenBy?: (provider: string, id: string, kind: "movie" | "show" | null, aired: number | null) => ReactNode;
  /** The acts that play the medium on a television: the route's to compose, as the two above. */
  playOn?: (medium: { provider: string; providerId: string; kind: "movie" | "show"; title: string; poster: string | null }) => ReactNode;
  /** What opens the panel of one held episode, composed by the route as `playOn` is. */
  openEpisode?: (medium: { provider: string; providerId: string; title: string; poster: string | null }, season: number, episode: number) => ReactNode;
  /**
   * What the address says the medium is, when it says (`?kind=`, row 533): a
   * film and a show can share one provider number, and every read the screen
   * makes names the kind the address names. The route reads it and hands it
   * down, so the screen stays a function of what it is given.
   */
  kind?: MediaKind;
};

/** The provider whose numbers name a series alone. */
const SERIES_PROVIDER = "tvdb";

/** What stands under the title while the sheet's next part is read: lines, taken away whole when it lands. */
function SheetWaits() {
  return (
    <div className={sheetWaits()} data-part="media/waits">
      <SkeletonLine width="full" />
      <SkeletonLine width="wide" />
      <SkeletonLine width="half" />
    </div>
  );
}

export function MediaScreen({ readFollows, followsUnread = null, followPauses, crossSeed, seenBy, playOn, openEpisode, kind }: MediaScreenProperties) {
  // The address names a PROVIDER ID (DOIT-11), and it is all the screen needs
  // to ask. The title is the sheet's own once the read lands, and what the tap
  // knew while it is out; an id nobody carries answers nothing and the screen
  // renders its own honest empty case — the only honest one for a stale bookmark.
  const { provider, id } = useParams({ from: "/media/$provider/$id" });
  // `world.follows` is MUTATED IN PLACE by the still-legacy follow act
  // (`actionFollow`, refonte.html@60530dbd8) — the reference never changes, so
  // `useWorld()` alone would not notice. Subscribing to `version` forces the
  // re-render on that bump, and the read below then sees the mutated list
  // fresh: this is what flips the « Suivre » button to « Suivi » without the
  // legacy sheet reopening itself.
  useStoreContent((c) => c.version);
  // FROM THE CACHE. This read was `useWorld()?.follows`, and the world stopped
  // holding them when the queue converted — so the sheet had been quietly
  // reporting « not followed » for everything.
  const follows = readFollows() as Follow[];
  const reference = useEngineDrawing();
  const { t } = useTranslation();
  const { icons } = reference;
  const rights = useRights();
  const desktop = useDesk();

  // FROM THE CACHE, BY ADDRESS (invariant 4, DOIT-11). The engine looked its
  // sheet up by TITLE out of a fixture keyed by title; the address is the
  // identity, and it is what the request carries.
  const sheetRead = useMediaSheet(provider, id, kind);
  // WHAT THE TAP KNEW SURVIVES A FAILED READ. The query library drops its
  // placeholder the moment the read errors — it applies only while `pending` —
  // so the year, the kind and the cast the screen was showing vanished and the
  // sheet printed « Métadonnées inconnues » and « le provider n'en fournit
  // pas » over a server that had answered 502. Those sentences cannot change
  // when the reality changes, which is the first thing §13 forbids. The
  // fallback is read from the same source the query primes from, so a failure
  // costs the reader nothing they already had.
  const failed = refusedSince(sheetRead);
  const sheet = (sheetRead.data
    ?? (failed ? (carriedSheet(provider, id) ?? null) : null)) as
    (MediaSheet & MediaSheetFields) | null;
  // THE LIBRARY'S FACTS ARE HERE AND ITS PROVIDER'S ARE NOT: what the provider alone says is unread, not unknown.
  const refusal = sheet?.providerRefusal;
  const unread = failed || refusal !== undefined;
  // THE SHEET'S TITLE, or what the tap knew of it. An address typed with no tap
  // behind it has neither while the read is out, and the hero draws a skeleton.
  const title = String(sheet?.title ?? "").normalize("NFC");
  // IN FLIGHT is two states, and reading one of them is reading half. With
  // placeholder data the query reports `success` and `isPlaceholderData` while
  // the read is still out; with none — an address no title answers — it
  // reports `pending`. Either way a part the screen does not have yet is a
  // part still to come, and the constitution refuses an answer about it
  // (§13): a skeleton stands where the answer will go. An errored read is not
  // in flight — it has answered, and the screen prints what it can.
  const inFlight =
    !failed && (sheetRead.isPending || (sheetRead.isPlaceholderData && sheetRead.isFetching));
  // THE KIND IS THREE-VALUED, and a boolean could not carry the third. Read as
  // `sheet.kind === "movie"` it is FALSE for a placeholder with no `kind` — and false
  // is « series », which the screen then prints as a heading (« Création et
  // distribution »), as a row label (« Créateur ») and as the SHAPE of the
  // library block. An assertion is an assertion whichever way it points; `null`
  // is the answer nobody has yet.
  const isFilm = sheet?.kind === undefined ? null : sheet.kind === "movie";
  /* Seasons are DERIVED from the provider catalogue crossed with the numbers
     actually owned. A hand-written table gave seasons to 10 series only, and
     none of them to the INCOMPLETE ones — the very media the question is
     about. */
  //
  // NEVER ASKED OF A FILM. A film has no seasons, and its address answers 404
  // `media.not_found` — three of them, and three red lines in the console, on one
  // opening of a healthy sheet (row 532, D10). The medium is a film when the address
  // says so (`?kind=movie`) or when the sheet has said so.
  // A SERIES IS ASKED AT ONCE, before its sheet lands: the address says `?kind=show`, or
  // names a TVDB number, which only a series is identified by here (a film is by TMDB).
  // A TMDB NUMBER WITH NO KIND NAMES EITHER, and its seasons wait for the sheet to say
  // which. A sheet that failed never will: the read is then made.
  const isSeries = kind === "show" || isFilm === false || provider === SERIES_PROVIDER;
  const seasonsWanted = kind !== "movie" && isFilm !== true && (isSeries || failed);
  const seasonsRead = useMediaSeasons(provider, id, kind, seasonsWanted);
  useSheetEpisodesAfterwards(sheetRead, seasonsRead);
  const catalogue = seasonsRead.data;
  // The seasons have no placeholder — nothing the tap knew says what is
  // aired — so their flight is the plain one. A read never asked is not in
  // flight: a film waits for nothing. One that waits for the kind is still to come.
  // THE SECOND READ FAILS ON ITS OWN, and the screen said nothing about it. The
  // sheet lands, `seasonsInFlight` goes false, and the library block printed
  // « Possédés 0 » and « Complétude inconnue » — a count of what the reader
  // holds, derived from a read that never arrived — with no surface and no way
  // to ask again.
  const seasonsFailed = refusedSince(seasonsRead);
  const seasonsInFlight = kind !== "movie" && isFilm !== true && !seasonsFailed && seasonsRead.isPending;
  // WHAT STANDS BELOW THE CAST waits for the seasons, and for the folder of a sheet read ahead of its opening.
  const heldInFlight = seasonsInFlight || (!failed && folderAwaited(sheetRead));
  // A FOLLOWED SERIES READS THE ENGINE'S OWN COMPLETENESS, the one its follow
  // sheet reads (NE-DOIT-PAS-1, § 13); a medium nobody follows keeps the figures
  // its seasons read crosses.
  // THE ONE READING of « is it followed » (`followOf`, B-676): the header, the
  // « Informations » row and the delete dialog all ask it.
  // BY IDENTITY (row 409, D10): a filed show is titled after its
  // folder, its follow after the provider, and the address names the id both carry.
  const medium = { title, ids: { [provider]: id, ...(sheet?.ids ?? {}) }, kind: sheet?.kind ?? kind ?? null, year: sheet?.year };
  const follow = followOf(follows, medium);
  const followedTitle = follow?.title ?? null;
  const completenessRead = useFollowCompleteness(follow);
  const servedStates = followedTitle !== null ? servedEpisodeStates(completenessRead.data) : undefined;
  // A FOLLOW WHOSE CATALOGUE LISTS NO SEASON YET knows nothing of what is held: « Relancer le suivi » on a show held
  // turned « 2 » held into « 0 » and dropped its seasons, until the provider answered. The seasons read keeps saying it.
  const noSeasonListed = completenessRead.data !== undefined && completenessRead.data.seasons.length === 0;
  const ofFollow = followedTitle !== null && !noSeasonListed;
  const sorted = (ofFollow && completenessRead.data !== undefined
    ? completenessHeld(completenessRead.data)
    : seasonsHeld(catalogue))
    .slice()
    .sort((slice, index) => index[0] - slice[0]);
  // A SHOW NOBODY FOLLOWS PRINTS THE SEASONS READ'S TALLY, the server's « Incomplets » figure (row 801).
  const { owned: own, aired, percent: pct } = seasonTally(sorted, ofFollow ? null : catalogue?.tally);
  // OVER AND HELD WHOLE: the server refuses its follow, nothing being left to bring.
  const isOver = sheet?.status === "ended" || sheet?.status === "canceled";
  const nothingToFollow = isOver && aired != null && aired > 0 && own >= aired;
  // WHAT IS HELD AND THE FIGURES ABOVE DO NOT COUNT (row 754), read from the seasons read whichever way the rows were drawn.
  const apart = apartOf(catalogue);
  // A suggestion is NOT in the library: the sheet must say so and offer to
  // add it, not to delete it. Same template, with the only variation reality
  // imposes.
  // OWNERSHIP IS KNOWN when the sheet we hold carries it, or when the read has
  // landed carrying nothing — the fixture's own convention for « owned ». A
  // placeholder thinned to what a list row knows carries neither, and `owns`
  // read as `owned !== false` is TRUE there: it chose the owned-series block,
  // « Possédés 0 », « Complétude 0 % » with a warning pip and « 13 manquants »
  // per season about a medium the reader may not own — then flipped to « non »
  // when the answer arrived.
  // « NOT IN FLIGHT » IS NOT « ANSWERED ». A read that FAILED is not in flight
  // either, and the screen then holds the same thin fallback the tap knew — so
  // ownership read as `!inFlight` was « known » over a placeholder carrying
  // nothing, and the whole owned-series block came back through the error door:
  // « Possédés 0 », « Complétude 0 % », « 13 manquants » in open rows and a
  // « Supprimer » for a medium the reader may not own. What makes ownership
  // known is the sheet CARRYING it, or the read having LANDED.
  // and « success » is not « answered » either: with a placeholder the query
  // reports success while the read is still out. What answers is a success that
  // is NOT the placeholder.
  // AND « KNOWN » IS A BOOLEAN, not « the key is there ». The contract makes
  // this field NULLABLE and says what null means — the library database is
  // unavailable — which is the definition of unknown; read as `!== undefined`
  // it was classed known, and then `owned === true` made it « non ». Measured
  // on an owned complete series served with a null ownership: « Dans votre
  // médiathèque non », every owned number gone, the season rows switched to a
  // catalogue with air dates, and « Suivre » offered for a medium in the
  // library. A landed sheet with no field at all is unknown for the same
  // reason: nobody answered.
  const ownershipKnown = sheet !== null && typeof sheet.owned === "boolean";
  // AN ANSWER THAT IS NOT « YES » IS NOT « YES ». `owned !== false` reads an
  // ABSENT ownership as owned, and the contract makes the field nullable
  // (`MediaSheetResponse.ownership` is required and may be null) — so a sheet
  // that landed saying nothing about ownership offered « Supprimer de la
  // médiathèque », a destructive action, over an answer nobody gave. Every
  // fixture sheet carries the field, which is exactly why nothing here ever
  // showed it.
  const owns = sheet?.owned === true;
  // THE FILES A MEDIUM IS FILED AS, and what they hold, are read from the server, of a medium the library holds.
  const filesRead = useMediaFiles(provider, id, isFilm !== null && owns);
  // « Supprimer » offered for a medium nobody has identified is that same
  // assertion wearing a destructive button, so the actions read the same flag.
  const identified = ownershipKnown;
  const followed = followedTitle !== null;
  // WHERE THE FOLLOW STANDS, the fact Suivis reads: a paused follow is « en pause » (D12).
  const standing = followStanding(follow);
  // AND THE FOLLOW IT FINDS IS THE ONE THE SEASON ACT ADDRESSES (B-382). A sheet
  // opened under « Silo (2023) » is followed by « Silo »: the act addressed to
  // the sheet's own key asked about a follow that does not exist, and the
  // answer began a second one beside it. One show, one identity — the test, the
  // address and the waiting seasons all read the follow this line found.
  const followTitle = followedTitle ?? title;
  // THE SPECIALS ARE NO SEASON (row 599): the rows drawn from the catalogue leave them out as every other row
  // does — « Saison 0 · ? ép. » stood on the sheet of a show nobody holds (row 786).
  const catalog = catalogueSeasons(sheet?.seasons)
    .slice()
    .sort((slice, index) => index.number - slice.number);
  const prov = sheet?.ids ?? {};
  // A FILM NOT HELD WHOSE ACQUISITION IS LIVE says so and leads to its card: found by the
  // medium's key, as the season rows find theirs — a removed follow leaves the download running.
  const liveCard = useLiveCard(medium);
  const checkedFilm = useCheckedCard(medium);
  const requestsUnread = useRequestsUnread();
  const showJourneys = useShowJourneys(medium);
  // WHAT THE RELEASE TAKEN COST: freeleech or counted, as the tracker stated it at the grab.
  const release = useReleaseFreeleech({ [provider]: id, ...prov }, isFilm === true);
  const acquisition = isFilm === true && ownershipKnown && !owns ? liveCard : null;
  // ONLY WHERE A RELEASE WAS TAKEN: a film neither held nor on its way has none to say it of.
  const releaseTaken = owns || acquisition !== null;
  const downloadsUnread = releaseTaken ? release.unread : null;
  // DOWNLOADED AND NEVER TAKEN (its torrent kept for seeding only, or not this instance's): the sheet says it
  // is not filed, never « en cours », and leads to the card that says why. NOT WHERE ANOTHER FILM CAME: what is
  // not filed is not this one.
  const acquisitionLeft = acquisition !== null && acquisition.takenInstead === undefined && leftByTheTriage(acquisition);
  // WHAT THE REQUEST IS REALLY AT: awaited, refused, waiting for a search — « en cours » only where it moves.
  // ANOTHER FILM CAME FOR IT, corrected since: neither held nor sought, until a person searches it again. Not once a
  // follow taken since seeks it.
  const answeredBy = isFilm === true && ownershipKnown && !owns && acquisition === null
    ? (followed ? follow?.answeredBy : sheet?.answeredBy) : undefined;
  const requestStanding = answeredBy !== undefined
    ? { label: t("screens.media.answeredBy", { other: answeredBy }), tone: "warning" as const, moving: false }
    : isFilm === true && ownershipKnown && !owns && requestsUnread === null
    ? acquisitionStanding(acquisition, follow) : null;
  // ADDRESSED BY AN ID THE CARD SERVES, never its title (two cards may share one).
  // A FILM FILED WHOSE COPY PLEX STILL CHECKS leads to its card too, as a show does.
  const shown = acquisition ?? (isFilm === true && owns ? checkedFilm : null);
  const acquisitionPanel = shown !== null && (shown.journeyId != null || shown.acquisitionId != null)
    ? cardPanelAddress(shown) : null;
  // A FILM HELD WHOSE REPLACEMENT THE ACCOUNT ASKS leads to its card too: asked again, it would be refused.
  // FILED, Plex still checks it: no act stood there any more, and its journey was reached from nowhere on the sheet.
  const replacement = liveCard ?? checkedFilm;
  const replacing = isFilm === true && owns && asksReplacement(follow, rights) ? {
    panel: replacement !== null && (replacement.journeyId != null || replacement.acquisitionId != null) ? cardPanelAddress(replacement) : null,
    moves: acquisitionStanding(replacement, follow)?.moving === true,
  } : null;
  // THE HEADER NAMES THE MEDIUM, NEVER ITS ADDRESS (row 532, D9). `/media/tmdb/14337` is
  // the route's own plumbing and tells a reader nothing; the title is what the tap carried
  // at frame one and what the sheet then served. Before either, the bar says nothing rather
  // than print an address; a failed read says the title is unread (B-508); a read that
  // ANSWERED with nothing says the medium is not identified.
  const barName = title || (failed ? t("screens.media.titleUnread") : inFlight ? "" : t("screens.media.unidentified"));
  // THE SERVED SHEET ALONE. The banner prefers the wide visual and falls back
  // to the vertical poster, and draws nothing when the sheet carries neither;
  // the trailer is its `trailerVideo`. While the read is out the placeholder
  // carries none of the three, so the trailer's place is a skeleton.
  const backdrop = (sheet?.hero as string | null | undefined) ?? null;
  const poster = (sheet?.poster as string | null | undefined) ?? null;
  const trailer = (sheet?.trailerVideo as Trailer | null | undefined) ?? null;

  const watched = seenBy?.(provider, id, isFilm === null ? kind ?? null : isFilm ? "movie" : "show", aired ?? null);

  return (
    <section
      className={screen({ open: true })}
      data-part="screen"
      data-open=""
      data-key={`mediaSheet:${provider}:${id}`}
      // NEVER AN EMPTY NAME: a typed address whose read failed names its title unread (B-508).
      aria-label={title || (failed ? t("screens.media.titleUnread") : undefined)}
    >
      <div className={screenBar({ over: "sheet" })} data-part="screen/bar">
        <button className={backAction()} data-part="screen/back" onClick={() => bridge.back()}>
          <Icon paths={icons.left} />
          {t("screens.media.back")}
        </button>{" "}
        <span className={screenBarNote()}>
          {marksUnbroken(barName)}
        </span>
      </div>
      <div className={scrollport()} data-part="viewport">
        {/* A SKELETON SAYS « NOT YET » TO AN EYE AND NOTHING AT ALL TO A SCREEN
            READER, which would otherwise meet a heading followed by silence.
            `aria-busy` is what says the silence is temporary. */}
        <div
          className={`${bodyClass()} ${sheetBody()}`}
          data-part="surface/body"
          data-region="screen-media/body"
          aria-busy={inFlight || heldInFlight || undefined}
        >
          {/* AND THE FAILURE IS SAID, ONCE, WHERE A READER MEETS IT. Keeping
              what the tap knew is half the answer; the other half is that the
              screen is not silently stale. It stands above the parts it
              qualifies and carries the retry every error surface here does. */}
          {failed ? (
            <SurfaceError
              subject={t("screens.media.sheetSubject")}
              // WHY THE SERVER REFUSED, in the reader's words, not what a
              // constant sentence guesses: the shared body asserts a timeout,
              // and this read failed with a status and a code in hand.
              failure={sheetRead.error}
              again={!sheetRead.isError}
              // AND THE RETRY RE-ASKS THIS READ. The delegated attribute writes
              // a page's UI phase and re-asks nothing — on a screen that owns
              // its query that is a button saying « Réessayer » and doing
              // something else.
              onRetry={() => {
                void sheetRead.refetch();
                followsUnread?.retry();
                requestsUnread?.retry();
                downloadsUnread?.retry();
              }}
            />
          ) : <SheetUnread follows={followsUnread} requests={requestsUnread} downloads={downloadsUnread} />}
          {!failed && refusal !== undefined ? (
            <ProviderSilent refusal={refusal} onRetry={() => void sheetRead.refetch()} />
          ) : null}
          <QueuedActs of={{ [provider]: id, ...prov }} />
          <MediaHero key={`${provider}/${id}/${kind ?? ""}`} title={title} sheet={sheet} isFilm={isFilm} backdrop={backdrop} poster={poster} inFlight={inFlight} failed={unread} />

          {/* ONLY WHAT THE LIBRARY HOLDS CAN BE PLAYED. */}
          {sheet?.owned && isFilm !== null ? playOn?.({ provider, providerId: id, kind: isFilm ? "movie" : "show", title, poster }) : null}

          {/* ON A DESKTOP, TWO COLUMNS: the story, then the acts and what is known. A phone reads them one after
              the other, these wrappers generating no box. */}
          <div className={sheetColumns()}>
          <div className={sheetColumn()} data-part="media/main">
          <MediaTrailer sheet={sheet} trailer={trailer} inFlight={inFlight} failed={unread} />

          {/* NOTHING IS LAID UNDER WHAT IS STILL TO GROW. Drawn while the synopsis was one line, « Médiathèque » and
              « Informations » stood in view, then left it as the sheet landed (a shift of 0.45 at 390 px, 2026-12-30): a
              finger going to « Suivre » met something else. Each part is laid out once what stands above it has its
              size: the synopsis and the cast with the sheet, the library's block and the acts with the seasons too. */}
          {inFlight ? <SheetWaits /> : null}
          <div className={sheetPart({ waits: inFlight })} data-part="media/told">
          <div>
            <h2 className={`${sectionHeading()} ${sheetHeadingPlace()}`} data-part="heading">
              {t("screens.media.synopsis")}
            </h2>
            <p className={synopsisText()}>
              {sheet?.overview
                ? sheet.overview
                : inFlight
                  ? <SkeletonLine width="full" />
                  : // « LE PROVIDER N'EN FOURNIT PAS » IS AN ANSWER, and a read
                    // that failed did not get one. Same rule as the trailer's.
                    t(unread ? "screens.media.synopsisUnread" : "screens.media.synopsisUnknown")}
            </p>
          </div>

          <MediaCast sheet={sheet} isFilm={isFilm} inFlight={inFlight} failed={unread} />
          </div>
          {!inFlight && heldInFlight ? <SheetWaits /> : null}
          <div className={sheetPart({ waits: inFlight || heldInFlight })} data-part="media/held">

          {/* A FILM HAS NO SEASONS, so a failed seasons read is nothing to tell
              its reader about — and the read is no longer issued for one: it waits for the
              sheet's kind (D10). The guard stays for a kind that changes under the screen. */}
          {seasonsFailed && isFilm !== true ? (
            <SurfaceError
              subject={t("screens.media.seasonsSubject")}
              failure={seasonsRead.error}
              again={!seasonsRead.isError}
              onRetry={() => void seasonsRead.refetch()}
            />
          ) : null}
          <EpisodeOpening.Provider value={(season, episode) => openEpisode?.({ provider, providerId: id, title, poster }, season, episode)}>
          <MediaLibraryFacts
            failed={failed}
            ownershipKnown={ownershipKnown}
            seasonsFailed={seasonsFailed}
            inFlight={inFlight}
            sheet={sheet}
            isFilm={isFilm}
            owns={owns}
            acquiring={acquisition !== null}
            releaseFreeleech={saidOfRelease(release, releaseTaken)}
            requestStanding={requestStanding}
            requestUnread={requestsUnread !== null}
            followUnread={followsUnread !== null}
            followed={followed}
            standing={standing}
            followTitle={followTitle}
            seasons={sorted}
            owned={catalogue?.owned}
            missing={catalogue?.missing}
            coming={comingBySeason(followedTitle !== null ? completenessRead.data : undefined, catalogue)}
            comingNumbers={catalogue?.onItsWay}
            asks={asksOf(followedTitle !== null ? completenessRead.data : undefined, catalogue, seasonsFailed,
              followsUnread === null ? follow : undefined, completenessRead.isError)}
            offCatalogue={offCatalogueBySeason(catalogue)}
            undated={apart.undated}
            uncounted={apart.uncounted}
            apart={apart.total}
            own={own}
            aired={aired}
            pct={pct}
            catalog={catalog}
            title={title}
            seasonsInFlight={seasonsInFlight}
            sheetInFlight={inFlight}
            files={filesRead}
            servedStates={servedStates}
            servedPending={followedTitle !== null && servedStates === undefined}
          />
          </EpisodeOpening.Provider>

          {/* ON A DESKTOP, who watched it stands under what the library holds, and is laid out with it: drawn
              before, the block pushed it down. */}
          {desktop ? watched : null}
          </div>
          </div>

          <div className={sheetColumn()} data-part="media/aside">
          <div className={sheetPart({ waits: inFlight || heldInFlight })} data-part="media/acts">
          <MediaDetails nothingToFollow={nothingToFollow} title={title} isFilm={isFilm} owns={owns} followed={followed} standing={standing} follow={follow} pauses={follow === undefined ? [] : followPauses(follow)} prov={prov} inFlight={inFlight} identified={identified} followUnread={followsUnread !== null} requestUnread={requestsUnread !== null} metadataRefreshedAt={sheet?.metadataRefreshedAt ?? null} acquiring={shown !== null} acquisitionLeft={acquisitionLeft} acquisitionMoves={requestStanding?.moving !== false} acquisitionPanel={acquisitionPanel} replacing={replacing} journeys={isFilm === false ? showJourneys : null} answeredBy={answeredBy} />

          {/* THE DECISION THAT IDENTIFIED IT, the journey sheet's own block (L24
              S1, § 13): found here by the medium's provider ids and its kind. BELOW THE FACTS AND THE ACTS: the engine
              settles it while the sheet is open, and above them it pushed what was being read or tapped by 245 px. */}
          <DecisionBlock subject={{ title, ids: prov, kind: sheet?.kind ?? kind ?? null, owned: sheet?.owned, unread: inFlight }} />

          {/* ON A PHONE, AFTER THE ACTS, who watched it. */}
          {desktop ? null : watched}

          {/* BELOW THE SHEET'S OWN CONTENT, the medium's cross-seed (§ 19) —
              the trackers feature's block, for whoever may see the trackers. */}
          {crossSeed(provider, id, kind)}
          </div>
          </div>
          </div>

        </div>
      </div>
    </section>
  );
}
