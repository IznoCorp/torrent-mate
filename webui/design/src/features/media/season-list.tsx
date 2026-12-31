// The season list of a media sheet: one collapsible row per season, folded
// from the owned numbers or from the catalogue, with the episode matrix
// underneath when the numbers are known.
import { useTranslation } from "react-i18next";
import { NoInfo } from "./no-info";
import { Disclosure } from "../../ui/disclosure";
import { today } from "../../lib/clock";
import { AwaitedRoom, SkeletonLine } from "../../ui/state-surfaces";
import { actionButton, chip, factsPanel } from "../../ui/variants";
import { seasonGrabSpacing, seasonGrabTaken, upcomingMark, episodeCell, episodeSet, missingList, noInfo, noInfoPlace, seasonFraction, seasonListPlace } from "./variants";
import { EpisodeLegend } from "./episode-legend";
import { useAskedSeasons } from "./asked-seasons";
import { SeasonRequested } from "./season-requested";
import { useSettlingSeasons } from "./season-settling";
import { SeasonOffCatalogue, SeasonUncounted, SeasonUndated } from "./season-off-catalogue";
import { SeasonUnknown } from "./season-unknown";
import { EpisodeRow } from "./episode-row";
import { askForSeason } from "./season-grab";
import { followKeyOf } from "../../lib/follow-key";
import { announcedAfter, ownedSeason, type MediaSeasons } from "./queries";
import { useQueryClient } from "@tanstack/react-query";
import { useRights } from "../../lib/account";
import { seasonTakeOffered } from "../../lib/rights";
import { askedOf, heldOverTotal, type SeasonAsks } from "../../lib/season-rows";
import { episodeInSeason, onItsWaySaid, seasonStanding } from "../../lib/season-standing";
import type { CatalogSeason, MediaSheetFields, SeasonRow } from "./sheet-fields";
import { dateLabel, episodeStateLabel, episodeRanges } from "./format";
import { notAiredState, type ServedEpisodeStates } from "./episode-states";

// The follows' cache key — the one read the season's take asks who requested.
const FOLLOWS_KEY = ["/api/v1/acquisition/followed"];

export function SeasonList({
  followed,
  followTitle,
  sheet,
  sheetInFlight,
  failed,
  ownershipKnown,
  seasons,
  owned,
  missing: servedMissing = {},
  coming,
  comingNumbers,
  asks,
  offCatalogue,
  undated = {},
  uncounted = {},
  owns,
  catalog,
  title,
  servedStates,
  servedPending = false,
  followUnread = false,
  requestUnread = false,
  seasonsInFlight = false,
}: {
  /**
   * Whether the medium is followed. With ownership, it is what the season act
   * asks: a followed show the reader holds nothing of is offered its seasons
   * too, the same act wherever the show is looked at.
   */
  followed: boolean;
  /**
   * The episode states the server derived for a FOLLOWED show (its completeness read), when it
   * has answered: the one derivation, which says « jamais cherché » of what nobody searched and
   * « à récupérer » only of what a search found. Absent, the list crosses the owned numbers itself.
   */
  servedStates?: ServedEpisodeStates;
  /**
   * Whether this is a FOLLOWED show whose completeness answer has not landed (or says its source is
   * unknown). The ownership crossing says « à récupérer » of every episode not held, which is the
   * claim of a search nobody ran yet: until the server answers, an episode not held is « non vérifié ».
   */
  servedPending?: boolean;
  /** Whether the follows could not be read: whether the show is followed is then unknown. */
  followUnread?: boolean;
  /** Whether what is being acquired could not be read: a season missing here may be on its way. */
  requestUnread?: boolean;
  /** Whether the seasons read is still out: the rows it brings keep their room, one per season the catalogue lists. */
  seasonsInFlight?: boolean;
  /**
   * The title the season act ADDRESSES: the follow's own when the show is
   * followed — found by the base title `followed` matches on — and the sheet's
   * otherwise. A sheet is keyed by the title it was opened under, and one show
   * can carry two keys: addressing the act to the sheet's asked about a follow
   * that does not exist, and the answer began a second one (B-382). The waiting
   * seasons are read under the same title, so the mark the follow panel sets is
   * the mark this list shows.
   */
  followTitle: string;
  sheet: MediaSheetFields | null;
  seasons: [number, number | null, number][];
  /** The episode numbers held, season by season, as the seasons read answered them. */
  owned: MediaSeasons["owned"] | undefined;
  /**
   * The numbers of each season's aired episodes the library does not hold, as the seasons read serves them (row 801):
   * what « Manquants » names. Never « 1..aired minus held », which named E01 of a season whose one aired episode is
   * the seventeenth.
   */
  missing?: MediaSeasons["missing"];
  /** Of the missing ones, how many of each season something brings, from the read the counts come from. */
  coming?: Record<number, number>;
  /** Their numbers, as the seasons read serves them beside `missing`. */
  comingNumbers?: MediaSeasons["onItsWay"];
  /** What is asked of the show and not taken yet, as the seasons read serves it. */
  asks?: SeasonAsks;
  /**
   * How many held numbers each season's catalogue does not list, by season
   * number (BK7) — the line under the row, never the fraction.
   */
  offCatalogue: Record<string, number>;
  /** How many held episodes of each season with no aired count are catalogued — « sans date de diffusion », never in the fraction. */
  undated?: Record<string, number>;
  /** How many held episodes of each season lie beyond its known aired count — drawn apart, never in the fraction. */
  uncounted?: Record<string, number>;
  owns: boolean;
  catalog: CatalogSeason[];
  title: string;
  /**
   * Whether the SHEET's read is still out. The rows come from the seasons read
   * and the episode lists from the sheet, which are two queries: with the
   * seasons landed and the sheet not, « Épisodes non détaillés pour cette
   * saison » is said about a list still on its way.
   */
  sheetInFlight: boolean;
  /**
   * Whether ownership has arrived. Every row's arithmetic is ownership: the
   * fraction, the « n manquants » and whether the row opens all read what the
   * reader HOLDS, and with `owned` still out they read a medium nobody owns
   * as one owned with nothing in it — « 0/13 · 13 manquants », in an open row,
   * about a suggestion.
   */
  /** Whether the sheet's read FAILED — an unknown is then unread, not unanswered. */
  failed: boolean;
  ownershipKnown: boolean;
}) {
  const TODAY = today();
  const { t } = useTranslation();
  // THE STATES OF A FOLLOWED SHOW ARE THE SERVER'S: until they are read, and while nobody knows whether it is followed,
  // a missing episode is not called « à récupérer ».
  const statesUnread = servedPending || followUnread;
  // THE GRAB IS ADDRESSED BY THE MEDIUM'S OWN KEY, the identity the sheet stands on (served-state P1): the
  // act is not offered where the sheet serves none, and the title two media share finds nothing.
  const grabKey = followKeyOf({ ids: sheet?.ids, kind: sheet?.kind });
  // The seasons whose whole recovery is live, followed or not (Q5), and those a
  // tunnel carries, matched by the sheet's identity (row 414, D20).
  const asked = useAskedSeasons(followTitle, sheet?.ids, grabKey, asks?.asked);
  // WHICH SEASONS ARE WAITING IN THE QUEUE, as their served cards say: read from the queue
  // every screen reads, so the mark holds after a reload and on another device.
  const waiting = [...asked].filter(([, recovery]) => recovery.queued === true).map(([season]) => season);
  // THE SEASONS WHOSE TUNNEL JUST ENDED and whose count is being read again (row 478): not
  // « in flight » any more, not yet counted — neither missing nor offered.
  const settling = useSettlingSeasons(followTitle);
  // The cache the shared ask re-reads and redraws from. Taken here
  // rather than threaded through props: this component is rendered, so
  // it has a hook to read it from, which the panel's producer does not.
  const client = useQueryClient();
  // THE TAKE IS OFFERED BY RIGHTS (§ 17): piloting, on one's own follow — the
  // follow read by the key every list shares (invariant 7 keeps its query in
  // Acquisition).
  const rights = useRights();
  const follow = followed
    // EVERY WORLD'S FOLLOWS: they are cached per world, and a title's
    // requesters are the same in each.
    ? client.getQueriesData<{ title: string; status?: string; requesters?: { id: string }[] }[]>({ queryKey: FOLLOWS_KEY })
      .flatMap(([, answer]) => answer ?? []).find((one) => one.title === followTitle) ?? { status: undefined, requesters: [] }
    : undefined;
  const takeOffered = seasonTakeOffered(follow, rights);
  const eps = sheet?.episodes ?? {};
  // WHICH ROWS EXIST is the SEASONS read's answer; how full each one is, is the
  // sheet's. With ownership still out the rows are drawn from what has landed —
  // hiding them would wait for one answer by withholding another the reader
  // already has.
  const rows: SeasonRow[] = owns || !ownershipKnown
    ? seasons.map(([number, aired, own]) => ({ n: number, aired, own }))
    : catalog.map((season) => ({
        n: season.number,
        // What AIRED, from the seasons read — never the catalogue's total (B-380).
        aired: seasons.find(([number]) => number === season.number)?.[1] ?? null,
        own: 0,
        air: season.airDate,
      }));
  /* THE ROOM OF THE ROWS STILL BEING READ: « Suivre » and « Supprimer » stand under them, and rows landing as a
   * finger came down took the button away from it. The sheet's catalogue says how many there are; each is kept
   * folded, since what is missing — which opens a row — is not known yet.
   */
  if (!rows.length && seasonsInFlight && catalog.length > 0) {
    return (
      <div className={seasonListPlace()} data-part="season/awaited">
        <AwaitedRoom>
          <EpisodeLegend present={new Set(["in_library"])} />
          {catalog.map((season) => (
            <Disclosure kind="season" key={season.number} summary={<>{t("common.season")} {season.number}</>}>{null}</Disclosure>
          ))}
        </AwaitedRoom>
      </div>
    );
  }
  if (!rows.length) return null;
  // THE STATES THE LIST DRAWS, gathered as it is built, so the legend above it
  // names those and no other.
  const present = new Set<string>();
  const drawn = rows.map((row) => {
        const list = eps[String(row.n)] ?? null;
        // THE OWNED NUMBERS ARE AN ANSWER ABOUT OWNERSHIP, so they wait for
        // ownership to be known — and reading them one line lower than the
        // three lines that already waited is what left « Manquants : 1–16 »
        // and sixteen `to_grab` cells one tap under « Saison 8 inconnu ».
        // Everything below derives from `held`: the count, the missing list and
        // the matrix all empty themselves through this one term, and the body
        // falls back to « Épisodes non détaillés pour cette saison », which
        // asserts nothing.
        // A SHOW HELD WITH NO EPISODE RECOGNISED has no held number, and that is an answer: its season is missing whole,
        // as an unheld season of any show is. Numbers not read, or a count they do not explain, stay unknown.
        const noneHeld = owned !== undefined && row.own === 0 ? new Set<number>() : null;
        const held = ownershipKnown && owns ? ownedSeason(owned, row.n) ?? noneHeld : null;
        /* THE COUNT IS THE ROW'S OWN, the server's: what is held of what aired (`heldAired`, or the followed show's
           completeness). Re-derived here as « held number <= aired count », it counted a held episode as aired
           whenever a season's aired episodes are not numbered 1..N (row 801). */
        const nbOwn = row.own;
        /* WITH WHAT AIRED UNKNOWN, THE PROVIDER'S COUNT DECIDES FULLNESS (row 409, D9):
           a filed show whose library row has no catalogue yet reads « 18/? », and as
           « incomplete because unknown » every season offered its take — a press
           would grab a season already filed. Holding every episode the provider
           counts is holding the season — counting only the numbers it lists: an
           episode past its count fills no hole (1–17 and 19 of 18 lacks the 18th).
           With no owned numbers, the bare total is all there is to compare.
        */
        const listed = catalog.find((season) => season.number === row.n)?.episodes ?? null;
        const ownListed = held && listed != null ? [...held].filter((element) => element <= listed).length : row.own;
        const complete = owns && (row.aired != null ? nbOwn >= row.aired : listed != null && ownListed >= listed);
        // WHERE IT STANDS: held, on its way or missing, the one derivation the follow's panel reads too.
        const comes = comingNumbers?.[String(row.n)] ?? [];
        const standing = seasonStanding({
          aired: row.aired, held: nbOwn, onItsWay: coming?.[row.n], ...askedOf(asks, row.n), coming: comes,
          lacking: owns && held && row.aired ? servedMissing[String(row.n)] ?? [] : [],
          recovery: asked.get(row.n), settling: settling.has(row.n),
        });
        // WHEN THE SEASON AIRS, read from the catalogue for an owned row too: the
        // owned numbers carry no date. A season that has not aired yet is not
        // missing — nothing of it can be held — so it is offered no act; one
        // that has STARTED airing keeps it, because the comparison is on the
        // season's date and not on every episode's.
        const seasonAirDate = row.air ?? catalog.find((season) => season.number === row.n)?.airDate;
        const seasonUpcoming = seasonAirDate != null && seasonAirDate > TODAY;
        // ANNOUNCED EPISODES ARE INFORMATION, never a shortfall. A season that aired
        // nothing says only the date, and nothing when its row already prints it.
        const ahead = announcedAfter(list, TODAY);
        const upcomingNote = !ahead.length || (row.aired === 0 && !owns && row.air) ? null
          : row.aired === 0 ? t("screens.media.upcomingFrom", { date: dateLabel(ahead[0]) })
            : t("screens.media.upcomingEpisodes", { count: ahead.length, date: dateLabel(ahead[0]) });
        /* With no known total, reason up to the highest owned episode: a
           hole BELOW that maximum is a genuine gap, above it nothing is
           known. */
        const bound =
          row.aired === 0
            ? 0
            : held && held.size
              ? (row.aired ?? Math.max(...held))
              : row.aired || 0;
        // WHICH AIRED EPISODES ARE MISSING is the server's answer, by number (row 801).
        const missingNums = standing.missingNumbers;
        const body = list ? (
          <div className={`${factsPanel()} ${noInfoPlace()}`} data-part="panel">
            {list.map((episode) => {
              // Held, with its numbers not read: an episode with no date may be one of them, and nothing is said of it.
              const notAired = !episode.airDate && (!ownershipKnown || (owns && !held)) ? null
                : notAiredState(episode, TODAY, { held, missing: servedMissing[String(row.n)], status: sheet?.status });
              /* State comes from the LIST of owned numbers. A « number <=
                 owned count » threshold assumes the hole is always at the
                 end of the season: false for 35 series in this library. */
              const own = notAired === "announced" && episode.airDate
                ? notAired
                : servedStates?.[row.n]?.[episode.number]
                  ?? notAired
                  // OF A SHOW NEITHER HELD NOR FOLLOWED, an episode aired is not in the library, and nothing waits to be
                  // checked: « non vérifié » promised a check nobody makes (preprod reading, 2026-12-27).
                  ?? (ownershipKnown && !owns && !followed && !followUnread
                    ? "not_held"
                    : !owns || !held
                    ? "unverified"
                    : held.has(episode.number)
                      ? "in_library"
                      : comes.includes(episode.number) ? "acquiring" : statesUnread ? "unverified" : "to_grab");
              // An episode still to air is no part of what its season's recovery brings.
              const episodeState = episode.airDate != null && episode.airDate > TODAY ? own : episodeInSeason(own, standing);
              present.add(episodeState);
              return <EpisodeRow episode={episode} state={episodeState} key={episode.number} />;
            })}
          </div>
        ) : bound && held ? (
          /* No episode titles, but the numbers are known: the matrix still
             answers « which ones are missing ». When the aired total is
             unknown, go no further than the highest owned episode — beyond
             it nothing is known, and it says so. */
          <>
            <div
              className={episodeSet()}
              data-part="episode/set"
            >
              {Array.from({ length: bound }, (ignored, index) => {
                const number = index + 1;
                const episodeState = episodeInSeason(servedStates?.[row.n]?.[number]
                  ?? (held.has(number) ? "in_library" : comes.includes(number) ? "acquiring" : statesUnread ? "unverified" : "to_grab"),
                standing);
                present.add(episodeState);
                return (
                  <span
                    className={episodeCell({ state: episodeState })}
                    data-part="episode"
                    data-state={episodeState}
                    data-in-library={episodeState === "in_library" || undefined}
                    key={number}
                    aria-label={t("screens.media.episodeAria", {
                      n: number,
                      // french-ok: the INTERPOLATION placeholder, named by
                      // `episodeAria` in fr.json — renaming this half alone
                      // leaves « Épisode 3 — {{etat}} » in the aria-label.
                      etat: episodeStateLabel(episodeState),
                    })}
                  >
                    {String(number).padStart(2, "0")}
                  </span>
                );
              })}
            </div>
            {row.aired == null ? (
              <NoInfo>{t("screens.media.beyondEpisode", { n: bound })}</NoInfo>
            ) : (
              ""
            )}
          </>
        ) : row.aired === 0 ? (
          // A SEASON WITH NOTHING AIRED IS THE SEASONS READ'S OWN ANSWER, and
          // that read has landed: a skeleton over it would be waiting for a
          // thing already known — the same defect with its sign turned round.
          // It precedes the sheet's flight deliberately.
          <NoInfo>{t("screens.media.seasonAnnounced")}</NoInfo>
        ) : row.aired === null ? (
          // AN AIRED COUNT NOBODY HOLDS IS NOT ZERO: a show never catalogued serves
          // null, and « aucun épisode diffusé » over it denies episodes that may all
          // have aired.
          <NoInfo>{t("screens.media.seasonAiredUnknown")}</NoInfo>
        ) : sheetInFlight ? (
          <p className={`${noInfo()} ${noInfoPlace()}`}><SkeletonLine width="half" /></p>
        ) : (
          <NoInfo>{t("screens.media.episodesNotDetailed")}</NoInfo>
        );
        return (
          <Disclosure kind="season" data-part="season" key={row.n}
            open={ownershipKnown && !(complete || !owns)} summary={<>
              {/* The blanks between these children are NOT decoration: the
                  legacy template carried a line break at each of them, and a
                  reader of `summary.textContent` — the rule that derives the
                  season number from it, an assistive technology reading the
                  row — would otherwise see « Saison 33/13 ». `summary` is a
                  flex container, so a whitespace-only node draws nothing. */}
              {t("common.season")} {row.n}{" "}
              <span className={seasonFraction()}>
                {/* THE FRACTION IS OWNERSHIP, and a fraction is an assertion:
                    « 0/13 » about a medium whose `owned` has not arrived says
                    the reader holds none of it. The season's own total is the
                    seasons read's and is drawn either way. */}
                {row.aired === 0
                  ? t("screens.media.seasonUpcoming")
                  : !ownershipKnown
                    ? (sheetInFlight
                        ? <SkeletonLine width="short" />
                        : t(failed ? "screens.media.unread" : "screens.media.unknown"))
                    : owns
                      ? heldOverTotal(nbOwn, row.aired)
                      // WITH NO AIRED COUNT, THE CATALOGUE'S OWN (row 786): « ? ép. » printed a question mark beside
                      // a sheet whose head counted the season's episodes.
                      : row.aired != null
                        ? `${row.aired} ${t("screens.media.episodesShort")}`
                        : listed != null
                          ? t("screens.media.listedAiredUnknown", { count: listed })
                          : t("screens.media.episodeCountUnknown")}
              </span>{" "}
              {/* DOIT-4's VISIBLE HALF, and it is the only thing this lot
                  draws. An ask that arrived while the pipeline was running is
                  queued — never refused — and the clause's word is VISIBLY.
                  The verb already says it in a message; a message is gone in
                  four seconds, and after it goes nothing distinguishes a season
                  whose ask is waiting from one nobody asked for. The pastille
                  is what the operator can come back to.

                  IT SITS BEFORE THE SHORTFALL, because it is the newer fact and
                  the one that explains why the shortfall has not moved. */}
              {waiting.includes(row.n) ? (
                <span className={chip({ tone: "info" })} data-part="season/queued" data-tone="info">
                  {t("screens.media.seasonWaitingOnPipeline")}
                </span>
              ) : asked.has(row.n) && standing.said ? (
                /* « DEMANDÉE » IN THE ROW'S HEAD, where the follow panel draws it:
                   a folded season still says it is asked for. One mark
                   at a time, « En file » first (DECIDED 4). */
                <SeasonRequested title={followTitle} season={row.n} recovery={asked.get(row.n)!} />
              ) : (
                ""
              )}{" "}
              {/* ON ITS WAY, where no mark above says the step: an episode asked alone, a pack added by hand. */}
              {ownershipKnown && owns && standing.onItsWay > 0 && !asked.has(row.n) ? (
                <span className={chip({ tone: "info" })} data-part="season/coming" data-tone="info">
                  {onItsWaySaid(standing.onItsWay, standing.onlyAsked)}
                </span>
              ) : (
                ""
              )}{" "}
              {ownershipKnown && owns && standing.missing > 0 ? (
                <span className={chip({ tone: "warning" })} data-part="season/missing" data-tone="warning">
                  {standing.missing}{" "}
                  {standing.missing > 1
                    ? t("common.missingPlural")
                    : t("common.missing")}
                </span>
              ) : (
                ""
              )}{" "}
              {upcomingNote
                ? <span className={upcomingMark()} data-part="season/upcoming">{upcomingNote}</span>
                : ""}{" "}
              {!owns && row.air ? (
                <span
                  // ITS OWN NAME, and TEXT: a date is when something comes out,
                  // the same kind of fact as « à venir », and not a shortfall —
                  // a rule counting « missing chips » read seven of them on a
                  // sheet missing nothing.
                  className={upcomingMark()} data-part="season/aired-on"
                >
                  {dateLabel(row.air)}
                </span>
              ) : (
                ""
              )}{" "}
              {/* WHAT IS HELD BEYOND THE CATALOGUE (§ 1.10), the panel's own line;
                  ownership first: a count of what one holds waits for it. */}
              <SeasonOffCatalogue count={ownershipKnown && owns ? offCatalogue[String(row.n)] : 0} />
              <SeasonUndated count={ownershipKnown && owns ? undated[String(row.n)] : 0} />
              <SeasonUncounted count={ownershipKnown && owns ? uncounted[String(row.n)] : 0} />
            </>}>
            {missingNums.length ? (
              <p className={missingList()} data-part="season/missing-list">
                {t("screens.media.missingList", {
                  // french-ok: the INTERPOLATION placeholder, named by
                  // `missingList` in fr.json — renaming this half alone
                  // leaves « Manquants : {{liste}} » on screen.
                  liste: episodeRanges([...missingNums]),
                })}
              </p>
            ) : (
              ""
            )}
            {body}
            <SeasonUnknown title={followTitle} season={row.n} />
            {/* THE SAME ACTION THE FOLLOW PANEL OFFERS, on the surface that
                draws the same hole. The queued pastille was deliberately put on
                BOTH season surfaces; an offer drawn on only one of them makes
                the other a place where the operator can see what is missing and
                do nothing about it, which is DOIT-3 read backwards.

                GATED ON OWNERSHIP OR A FOLLOW, AND ON THE SEASON HAVING AIRED.
                A season the reader owns and holds less of than has aired is a
                hole, and taking it follows the medium when nothing did: the
                operation answers whether the act began the follow, and the
                message says so. A followed show the reader holds nothing of is
                offered the same act, because it is the same show wherever it is
                looked at. A season not yet aired is offered nothing on any
                show: what has not aired is not missing.

                `!complete` ALONE IS NOT THAT TEST, although it reads like it:
                `complete` is false for anything not owned, so it offered a grab
                on every season of a suggestion nobody owns or follows — seven
                of them on The Venture Bros, inside closed rows, where no
                measurement of geometry can see a button. Having a sheet does not
                make a medium one of the reader's. The behaviour is shared —
                `askForSeason` — so the two surfaces cannot drift apart. */}
            {/* THE ACT IS WITHDRAWN WHILE THE SEASON'S RECOVERY LIVES: its mark
                stands in the row's head. Searched in vain, a tap searches it again. */}
            {!standing.takeable || follow?.status === "verifying" ? null : (owns || followed) && takeOffered && grabKey !== null && !complete && !seasonUpcoming ? (
              followUnread || requestUnread ? <NoInfo>{t("screens.media.seasonWaitsForRead")}</NoInfo> : <button
                type="button"
                className={`${actionButton({ kind: "panelAction" })} ${seasonGrabSpacing()} ${seasonGrabTaken()}`}
                data-part="season/grab"
                data-grab-season={`${followTitle}|${row.n}`}
                onClick={() => {
                  void askForSeason(client, followTitle, row.n, grabKey);
                }}
              >
                {t("panels.follow.grabSeason", { season: row.n })}
              </button>
            ) : null}
          </Disclosure>
        );
      });
  return (
    <div className={seasonListPlace()}>
      <EpisodeLegend present={present} />
      {drawn}
    </div>
  );
}
