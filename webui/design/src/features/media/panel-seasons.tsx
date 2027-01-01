// The season matrix, and the legend that reads it.
//
// It lives with Acquisitions because that is what makes it change: a season, an
// episode, and what « owned » means for one. It is drawn inside the bottom
// panel, which is a `ui/` primitive — so rather than the panel knowing what a
// season is, this file DECLARES the block to the panel's contract and
// REGISTERS what draws it. The panel stays domain-free; the domain stays here.
//
// Markup is the legacy `saisonsHTML`'s, transplanted rather than translated:
// same tags, same classes, same `data-*`, so the document-level delegation
// (`.ep[data-ep]`) keeps working unchanged.
import { useTranslation } from "react-i18next";
import { Disclosure } from "../../ui/disclosure";
import { today } from "../../lib/clock";
import { useQueryClient } from "@tanstack/react-query";
import { useRights } from "../../lib/account";
import { seasonTakeOffered } from "../../lib/rights";
import { identityAttributes, providerAddress, type MediaKind } from "../../lib/held-identity";
import { useServerStateVersion } from "../../lib/query-client";
import { apartOf, offCatalogueBySeason, ownedSeason, useMediaSeasons, useMediaSheet, useSheetEpisodesAfterwards, type MediaSeasons } from "./queries";
import { askedOf, asksOf, comingBySeason, completenessHeld, completenessQuery, heldOverTotal, seasonsHeld, type FollowCompleteness, type SeasonAsks } from "../../lib/season-rows";
import { FOLLOWS_KEY } from "../../lib/query-keys";
import { currentWorld } from "../../lib/queue";
import { episodeInSeason, seasonStanding, type SeasonStanding } from "../../lib/season-standing";
import { notAiredState, servedEpisodeStates, type ServedEpisodeStates } from "./episode-states";
import { registerBlock, type PanelBlockMap } from "../../ui/panel/contract";
import { seasonGrabSpacing, seasonGrabTaken, episodeCell, episodeSet, seasonFraction, type EpisodeState } from "./variants";
import { actionButton, chip } from "../../ui/variants";
import { EpisodeLegend } from "./episode-legend";
import { askForSeason } from "./season-grab";
import { SeasonAlone } from "./season-alone";
import { SeasonGrabPlace } from "./season-grab-place";
import { resumeSeason } from "./season-resume";
import { runVerb } from "../../lib/verbs";
import { followKeyOf } from "../../lib/follow-key";
import { episodeStateLabel } from "./format";
import { useAskedSeasons, type SeasonRecovery } from "./asked-seasons";
import { SeasonMark } from "./season-requested";
import { SeasonOffCatalogue, SeasonUncounted, SeasonUndated } from "./season-off-catalogue";
import { SeasonUnknown } from "./season-unknown";
import { NoInfo } from "./no-info";
import type { MediaSheetFields } from "./sheet-fields";
import { useRequestsUnread } from "./film-acquisition";
import { AwaitedRoom, SurfaceUnread } from "../../ui/state-surfaces";

// The slice of a "follow" record the season blocks read: `ids` for the medium's
// two served reads — the owned numbers and the episode catalogue — `title` for
// the cache to be asked when the record carries no `ids`, and `status` as the fallback
// state when a season has no per-episode ownership data.
export type Follow = {
  title: string;
  status?: string;
  ids?: Record<string, number | string> | null;
  /** What it is — a film and a show can share one provider number, so its reads name it. */
  kind: string | null | undefined;
  /** Who asked for it (F27) — what decides whether its seasons are the account's to take. */
  requesters?: readonly { id: string }[];
};

/** A season of a series: its number, the episodes aired (null when unknown), the episodes owned. */
export type Season = [number, number | null, number];

// The kind this file adds to the panel's block map. Declared here, beside what
// draws it, so the two halves of the contract cannot drift apart.
declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    saisons: { follow: Follow; seasons: Season[] };
    /** The room of the seasons still being read: how many rows are expected. */
    saisonsAwaited: { rows: number };
  }
}

type EpisodeCatalog = { number: number; airDate?: string | null }[];

/** What the medium's two served reads answered, as the season blocks read them. */
type Served = {
  owned: MediaSeasons["owned"] | undefined;
  episodes: Record<string, EpisodeCatalog> | undefined;
  /** The numbers of each season's aired episodes the library does not hold, by season number (row 801). */
  missing?: MediaSeasons["missing"];
  /** Of the missing ones, how many of each season something brings, and their numbers. */
  coming?: Record<number, number>;
  comingNumbers?: MediaSeasons["onItsWay"];
  /** What is asked of the show and not taken yet: its seasons whole, its episodes by themselves. */
  asks?: SeasonAsks;
  /** Where the show stands at its provider. */
  status?: MediaSheetFields["status"];
  /** How many held numbers each season's catalogue does not list, by season number (BK7). */
  offCatalogue: Record<string, number>;
  /** How many held episodes of each season carry no air date and are not past its catalogue (row 754). */
  undated: Record<string, number>;
  /** How many held episodes of each season lie beyond its known aired count (row 754). */
  uncounted: Record<string, number>;
  /**
   * The episode states the SERVER derived for a followed show (its completeness answer), the one derivation
   * every surface reads (`states.py`, § 13); undefined for a medium nobody follows or while the read is out.
   */
  states?: ServedEpisodeStates;
  /**
   * Nobody holds nor follows the show: its seasons are what its provider lists, and no episode is claimed « à
   * récupérer » nor « en cours » — one season asked once says nothing of the others.
   */
  onlyListed?: boolean;
  /** How many episodes of each season a person stopped waiting for, by season number: what « Reprendre » takes back. */
  setAside?: Record<number, number>;
};

// The state of ONE episode cell — the one derivation the cells and the legend both read.
//
// A FOLLOWED SHOW'S STATES ARE THE SERVER'S, as the media sheet draws them: never the follow's own
// status spread over every cell, which painted S02–S05's 128 unverified episodes in the colour of
// « En attente de torrent » because the follow had one row waiting (row 611, § 13). Presence is read
// from the LIST of owned numbers when the seasons read knows it, never from a `num <= owned` threshold
// that assumes the hole is at the end of the season — the same correction the media sheet applies.
function epState(
  served: Served,
  follow: Follow,
  seasonNum: number,
  number: number,
  owned: number,
): string {
  const named = served.states?.[seasonNum]?.[number];
  if (named !== undefined) return named;
  if (served.onlyListed === true) return "not_held";
  const held = ownedSeason(served.owned, seasonNum);
  if (held)
    return held.has(number)
      ? "in_library"
      : served.comingNumbers?.[String(seasonNum)]?.includes(number)
      ? "acquiring"
      : follow.status === "pending"
        ? "pending"
        : follow.status === "acquiring"
          ? "acquiring"
          : "to_grab";
  if (number <= owned) return "in_library";
  if (follow.status === "pending") return "pending";
  if (follow.status === "acquiring") return "acquiring";
  return "to_grab";
}

/** The state one cell wears: announced when it has not aired, else what the server or the ownership says. */
function cellState(served: Served, follow: Follow, seasonNum: number, number: number, owned: number): string {
  const info = catalogFor(served, seasonNum)?.find((entry) => entry.number === number) ?? null;
  const notAired = notAiredState(info, today(), {
    held: ownedSeason(served.owned, seasonNum), missing: served.missing?.[String(seasonNum)], status: served.status,
  });
  if (notAired === "announced" && info?.airDate) return notAired;
  return served.states?.[seasonNum]?.[number] ?? notAired ?? epState(served, follow, seasonNum, number, owned);
}

/** Where one season stands: held, on its way or missing, for its row and for the legend alike. */
function standingOf(served: Served, [number, aired, held]: Season, recovery: SeasonRecovery | undefined): SeasonStanding {
  return seasonStanding({ aired, held, onItsWay: served.coming?.[number], ...askedOf(served.asks, number), recovery });
}

function catalogFor(served: Served, number: number): EpisodeCatalog | null {
  return served.episodes?.[String(number)] ?? null;
}

function SeasonDetails({
  follow,
  season,
  served,
  owns,
  requestUnread,
}: {
  follow: Follow;
  season: Season;
  served: Served;
  /** Whether the library holds the medium. */
  owns: boolean;
  /** Whether what is being acquired could not be read: the season may be under way. */
  requestUnread: boolean;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  // WHETHER THE SEASON'S WHOLE RECOVERY IS LIVE, followed or not (Q5), and
  // whether the engine launched it (Q19) — undefined when nothing recovers it. A
  // tunnel's card is titled with its release: matched by the medium's identity,
  // as the sheet's rows match it (row 420).
  const ids = follow.ids ?? undefined;
  // THE GRAB IS ADDRESSED BY THE FOLLOW'S OWN KEY (served-state P1), and not offered where the follow serves no identity.
  const followKey = followKeyOf({ ids, kind: follow.kind });
  const recovery = useAskedSeasons(follow, followKey, served.asks).get(season[0]);
  // PILOTING, ON ONE'S OWN FOLLOW (§ 17) — absent otherwise, never refused.
  const takeOffered = seasonTakeOffered(follow.requesters === undefined ? undefined : follow, useRights());
  const [num, rawAired, owned] = season;
  const setAside = served.setAside?.[num] ?? 0;
  const aired = rawAired ?? 0;
  const complete = owned >= aired;
  // WHERE IT STANDS: held, on its way or missing, the one derivation the media sheet reads too.
  const standing = standingOf(served, season, recovery);
  const { missing } = standing;
  // An ANNOUNCED episode appears in the matrix but NEVER in the
  // denominator: it is not missing, it is not out yet. The provider
  // catalogue knows more than what has aired.
  const catalog = catalogFor(served, num);
  const total = Math.max(aired, catalog ? catalog.length : 0);
  const cells = Array.from({ length: total }, (_, index) => {
    const number = index + 1;
    const info = catalog?.find((entry) => entry.number === number) ?? null;
    const ahead = info?.airDate != null && info.airDate > today();
    const own = cellState(served, follow, num, number, owned);
    const state = ahead ? own : episodeInSeason(own, standing);
    return (
      <button
        key={number}
        className={episodeCell({ state: state as EpisodeState })}
        data-part="episode"
        data-state={state}
        data-announced={state === "announced" || undefined}
        data-in-library={state === "in_library" || undefined}
        data-ep={`${follow.title}|${num}|${number}|${state}`}
        {...identityAttributes(follow.ids, follow.kind)}
        aria-label={`S${String(num).padStart(2, "0")}E${String(number).padStart(2, "0")} — ${episodeStateLabel(state)}`}
      >
        {String(number).padStart(2, "0")}
      </button>
    );
  });
  return (
    <Disclosure kind="season" data-part="season" open={!complete} summary={<>
        {/* The blanks between these children are NOT decoration: the legacy
            `saisonsHTML` carried a line break at each of them, and JSX drops
            the whitespace it finds between an expression and an element. Left
            out, `summary.textContent` reads « Saison 2211/11 » — the season
            number welded to its own counter, for anything that reads the row
            as one string (a rule deriving the number from it, an assistive
            technology announcing it). `summary` is a flex container, so a
            whitespace-only node draws nothing: the fix is invisible and the
            text is right again. */}
        {t("common.season")} {num}{" "}
        <span className={seasonFraction()}>
          {/* THE SHEET'S THREE CONVENTIONS, so the panel and the sheet say one
              thing about one season: nothing aired is « à venir », an unknown
              count is « ? », and a medium the library does not hold states
              what aired and no fraction — a fraction is an assertion about what
              one holds. */}
          {rawAired === 0
            ? t("screens.media.seasonUpcoming")
            : owns
              ? heldOverTotal(owned, rawAired)
              : `${rawAired ?? "?"} ${t("screens.media.episodesShort")}`}
        </span>{" "}
        {/* WHAT IS ASKED OF IT AND WHAT COMES, on the surface the ask was made from: the message is gone in four
            seconds, and the mark is what he can come back to. */}
        <SeasonMark title={follow.title} season={num} recovery={recovery} standing={standing} counted />{" "}
        {/* A shortfall is an episode that AIRED and is not held — never one
            of a medium nobody holds, nor of a count nobody knows. */}
        {!owns || missing === 0 ? null : (
          <span className={chip({ tone: "warning" })} data-part="season/missing" data-tone="warning">
            {missing}{" "}
            {missing > 1 ? t("common.missingPlural") : t("common.missing")}
          </span>
        )}{" "}
        {/* WHAT IS HELD BEYOND THE CATALOGUE (§ 1.10, B-475 = B), under the
            row and outside its fraction — the sheet's row says it the same way. */}
        <SeasonOffCatalogue count={owns ? served.offCatalogue[String(num)] : 0} />
        <SeasonUndated count={owns ? served.undated[String(num)] : 0} />
        <SeasonUncounted count={owns ? served.uncounted[String(num)] : 0} />
      </>}>
      {/* A SEASON WITH NO EPISODE TO DRAW SAYS WHY, in the sheet's own words: « Saison 1 à venir » opened on nothing. */}
      {total === 0 ? (
        <NoInfo>{t(rawAired === null ? "screens.media.seasonAiredUnknown" : "screens.media.seasonAnnounced")}</NoInfo>
      ) : (
        <div className={episodeSet()} data-part="episode/set">
          {cells}
        </div>
      )}
      <SeasonUnknown mediumKey={followKey} season={num} />
      {/* THE VERB, DRAWN ONLY OVER A HOLE (B-301).

          IT IS A PANEL ACTION, drawn as the panel's own actions are:
          `actionButton({ kind: "panelAction" })`, which wears `sact` and carries
          the border, the ground and the colours. A first version wore the
          layout alone, with no colour at all, and the button drew as a pale
          label on a pale panel, which is how the operator saw it on the phone.
          The matrix showed « 1
          manquant » and offered nothing; DOIT-3 is « agir là où l'on observe ».
          A complete season carries no button, because a button that can only
          say « nothing to do » is worse than no button.

          `data-grab-season` is what the RULE anchors on (D4) and what says WHICH
          season the finger was on — a rule counting calls alone would take a
          call to the wrong one. The act itself is a React handler and NOT a
          delegation target: the engine died by subtraction (D5), and a verb
          that needed a line in it was a verb that had not moved. */}
      {/* NO PACK, AND EPISODES FOUND ONE BY ONE: that proposal stands in the place of asking the season again. */}
      <SeasonAlone title={follow.title} season={num} recovery={recovery} mediumKey={followKey} offered={takeOffered} />
      {recovery?.searchRefusals?.episodesAlone !== undefined || complete || (!standing.takeable && !standing.searchedOnly) || requestUnread || !takeOffered || followKey === null || served.onlyListed === true ? null
        : !standing.takeable ? <SeasonGrabPlace season={num} /> : (
        <button
          type="button"
          className={`${actionButton({ kind: "panelAction" })} ${seasonGrabSpacing()} ${seasonGrabTaken()}`}
          data-part="season/grab"
          data-grab-season={`${follow.title}|${num}`}
          onClick={() => {
            void askForSeason(client, follow.title, num, followKey);
          }}
        >
          {t("panels.follow.grabSeason", { season: num })}
        </button>
      )}
      {/* WHAT A PERSON STOPPED WAITING FOR, AND THE ACT THAT TAKES IT BACK. « Ne plus attendre cet épisode » leaves
          a mark the engine reads; the season says how many of its episodes are set aside, and « Reprendre » is
          where the mark is lifted. `runVerb` holds the button busy while the act is out: a second tap sends
          nothing, and the act says its own outcome. */}
      {setAside === 0 ? null : (
        <p className={seasonGrabSpacing()} data-part="season/set-aside">
          {t(setAside > 1 ? "verbs.media.seasonResume.setAsideMany" : "verbs.media.seasonResume.setAside", { count: setAside })}{" "}
          {takeOffered && followKey !== null ? (
            <button
              type="button"
              className={`${actionButton({ kind: "panelAction" })} ${seasonGrabTaken()}`}
              data-part="season/resume"
              data-season-resume={`${follow.title}|${num}`}
              onClick={(event) => runVerb(() => resumeSeason(client, follow.title, num, followKey), follow.title, event.currentTarget)}
            >
              {t("verbs.media.seasonResume.act")}
            </button>
          ) : null}
        </p>
      )}
    </Disclosure>
  );
}

// The season matrix and the legend that reads it — ONE block, so a panel
// asking for seasons cannot get the matrix without the key to it. The
// legend lists only the states actually PRESENT, above the matrix.
function SeasonsBlock({
  block,
}: {
  block: { type: "saisons" } & PanelBlockMap["saisons"];
}) {
  const { follow } = block;
  // THE MEDIUM'S IDENTITY, from the record or from the cache — re-asked when any
  // read lands, because the list that holds a medium nobody follows can land
  // after the panel opened.
  useServerStateVersion();
  const address = providerAddress(follow.ids, follow.kind);
  // THE READS ARE MOUNTED ONLY WITH AN ADDRESS (B-503). Asked with an empty
  // provider and id, they were disabled but still built: two cache entries
  // keyed on nothing, each observed while the panel was open.
  return address
    ? <SeasonsAt block={block} provider={address.provider} id={address.id} kind={address.kind} />
    : <SeasonsDrawn block={block} served={{ owned: undefined, episodes: undefined, offCatalogue: {}, undated: {}, uncounted: {} }} owns={false} />;
}

/** The season block once the medium's address is known: its two served reads. */
function SeasonsAt({
  block,
  provider,
  id,
  kind,
}: {
  block: { type: "saisons" } & PanelBlockMap["saisons"];
  provider: string;
  id: string;
  kind?: MediaKind;
}) {
  // NEVER ASKED OF A FILM, as the sheet asks it: a film has no seasons, and its address answers
  // 404 `media.not_found` on every render of the panel.
  const seasonsRead = useMediaSeasons(provider, id, kind, kind !== "movie");
  const sheetRead = useMediaSheet(provider, id, kind);
  useSheetEpisodesAfterwards(sheetRead, seasonsRead);
  // WHETHER WE HOLD IT, read where the sheet reads it — the sheet's own
  // `owned` — so the panel and the sheet state one fact about one season.
  const owns = (sheetRead.data as { owned?: boolean } | null | undefined)?.owned === true;
  // THE FOLLOW'S COMPLETENESS, which the panel waits for before it draws a followed show's seasons
  // (`pendingSeasons`): held in the cache whenever the seasons were drawn from it.
  const client = useQueryClient();
  const completenessKey = completenessQuery(followKeyOf(block.follow)).queryKey;
  // THE WORLD ON SHOW'S LIST ALONE: another world's, which nothing reads again, drew a show just followed as one that
  // had left: every season « en cours d'acquisition », and no take offered. // french-ok: the UI's words
  const follows = client.getQueryState<Follow[]>([...FOLLOWS_KEY, currentWorld()]);
  // A FINISHED SHOW LEAVES THE FOLLOWS, and nothing reads its completeness again: what the cache keeps is of before its
  // last season was filed, and a panel left open said « 0/6, 6 en cours » of a season held whole (a play, 2027-01-01). // french-ok: operator's screen
  const left = Array.isArray(follows?.data)
    && !follows.data.some((one) => followKeyOf(one) === followKeyOf(block.follow));
  const completeness = left ? undefined : client.getQueryData<FollowCompleteness>(completenessKey);
  // A READ THAT FAILED keeps its answer of before, which is then waited for no longer.
  const completenessFailed = client.getQueryState(completenessKey)?.status === "error";
  const followsFailed = follows?.status === "error";
  const served: Served = {
    states: servedEpisodeStates(completeness),
    onlyListed: sheetRead.isSuccess && !owns && block.follow.requesters === undefined,
    setAside: Object.fromEntries((completeness?.seasons ?? []).map((one) => [one.season, one.setAside ?? 0])),
    owned: seasonsRead.data?.owned,
    episodes: (sheetRead.data as { episodes?: Record<string, EpisodeCatalog> } | null | undefined)?.episodes,
    missing: seasonsRead.data?.missing,
    coming: comingBySeason(completeness, seasonsRead.data),
    comingNumbers: seasonsRead.data?.onItsWay,
    asks: asksOf(completeness, seasonsRead.data, seasonsRead.isError,
      followsFailed ? undefined : block.follow, completenessFailed),
    status: (sheetRead.data as MediaSheetFields | null | undefined)?.status,
    offCatalogue: offCatalogueBySeason(seasonsRead.data),
    undated: apartOf(seasonsRead.data).undated,
    uncounted: apartOf(seasonsRead.data).uncounted,
  };
  // HELD AND ON ITS WAY ARE ONE ANSWER'S. The panel is drawn again once all its reads have landed, so its rows kept the
  // count of before a season was filed beside a « coming » already gone: « 0/8, 8 missing » (a copy, 2026-12-31).
  const now = new Map((completeness === undefined ? seasonsHeld(seasonsRead.data) : completenessHeld(completeness))
    .map((season) => [season[0], season] as const));
  const seasons = block.seasons.map((season) => now.get(season[0]) ?? season);
  return <SeasonsDrawn block={{ ...block, seasons }} served={served} owns={owns} />;
}

/** The legend and the season rows, from what the served reads answered. */
function SeasonsDrawn({
  block,
  served,
  owns,
}: {
  block: { type: "saisons" } & PanelBlockMap["saisons"];
  served: Served;
  owns: boolean;
}) {
  const { t } = useTranslation();
  const { follow, seasons } = block;
  // A SEASON UNDER WAY CANNOT BE TOLD where the queue could not be read: said once, and none is offered.
  const requestsUnread = useRequestsUnread();
  // EVERY EPISODE LISTED WITH NO DATE, OR ONE AHEAD, says its own state: the legend names it.
  const notAired = seasons.flatMap((season) => (catalogFor(served, season[0]) ?? [])
    .filter((episode) => !episode.airDate || episode.airDate > today())
    .map((episode) => cellState(served, follow, season[0], episode.number, season[2])));
  const asked = useAskedSeasons(follow, followKeyOf({ ids: follow.ids ?? undefined, kind: follow.kind }), served.asks);
  const statesPresent = new Set<string>([
    ...notAired,
    ...seasons.flatMap((season) => [
      // EVERY STATE THE SERVER NAMED for the season's cells: the legend says what the cells wear.
      ...Object.values(served.states?.[season[0]] ?? {}),
      ...(season[2] > 0 ? ["in_library"] : []),
      ...((season[1] ?? 0) > season[2]
        ? [epState(served, follow, season[0], season[1] ?? 0, season[2])]
        : []),
    ].map((state) => episodeInSeason(state, standingOf(served, season, asked.get(season[0]))))),
  ]);
  return (
    <>
      <EpisodeLegend present={statesPresent} />
      {requestsUnread === null ? null : <SurfaceUnread subject={t("screens.media.requestsSubject")} unread={requestsUnread} />}
      {seasons.map((season) => (
        <SeasonDetails
          key={season[0]}
          follow={follow}
          season={season}
          served={served}
          owns={owns}
          requestUnread={requestsUnread !== null}
        />
      ))}
    </>
  );
}

// Declared to the registry as this module evaluates. The shell imports this
// file at boot, before any panel can open.
registerBlock("saisons", (block) => <SeasonsBlock block={block} />);

/**
 * The room of the legend and of the rows still being read, each folded: the panel rises once, at its height, and
 * nothing in it moves as the answer lands (it grew from 569 to 658 px, preprod, 2026-12-31).
 */
function SeasonsAwaited({ rows }: { rows: number }) {
  const { t } = useTranslation();
  return (
    <div data-part="season/awaited">
      <AwaitedRoom>
        <EpisodeLegend present={new Set(["in_library"])} />
        {Array.from({ length: rows }, (_, at) => (
          <Disclosure kind="season" key={at} summary={<>{t("common.season")} {at + 1}</>}>{null}</Disclosure>
        ))}
      </AwaitedRoom>
    </div>
  );
}

registerBlock("saisonsAwaited", (block) => <SeasonsAwaited rows={block.rows} />);
