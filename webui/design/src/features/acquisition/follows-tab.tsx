import { useTranslation } from "react-i18next";
import type { ReactElement, ReactNode } from "react";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { type Follow } from "./types";
import { useFollows, useGrabCadence, useGrabNextSearch } from "./queries";
import { TO_HANDLE } from "./follow-stop";
import { useUiState } from "../../lib/store-access";
import { FollowsFilters, followFilterInForce, followFilterWord, followSortInForce } from "./follows-filters";
import { FOLLOW_FILTERS, followMarks, followsInView, pausedInView, orderFollows } from "./follow-order";
import { body, emptyNote, foldedCards, posterGrid, section as sectionClass, swipeAction, cardColumns } from "../../ui/variants";
import { Markup, emptyNoteMarkup, sectionInnerMarkup } from "../../ui/markup";
import { IndexedRows } from "../../ui/indexed-rows";
import { SplitView } from "../../ui/split-view";
import { Disclosure } from "../../ui/disclosure";
import { posterArtwork, useEngineDrawing } from "../../lib/engine-drawing";
import { mediumCardMarkup, type MediumCardFoot } from "./card-markup";
import { swipeRowMarkup } from "../../ui/rows";
import { tileMarkup } from "../../ui/tile";
import { badgeLegend, tileBadgeOf } from "./tile-badge";
import { Legend } from "../../ui/legend";
import { cadence, followRows } from "./variants";
import { useDesktop } from "../../lib/desktop";
import { escapeHtml, svgIcon } from "../../lib/markup-text";
import { dayOf } from "../../lib/clock";
import { useRights } from "../../lib/account";
import { actOffered, offeredFeet } from "./act-rights";
import { followedByOthers, followedWith, ownPauseWords } from "../../lib/co-followers";
import { ownPauses } from "./follow-pause";
import { joinAct } from "./join-follow";
import type { Action } from "../../ui/panel/contract";
import { FOLLOW_KEY, carriedId, idOffered } from "../../lib/act-ids";
import { followKeyOf } from "../../lib/follow-key";
import { sheetLinkAttributes, providerAddress } from "../../lib/held-identity";
import { mediumAddress } from "../../lib/medium-address";
import {
  STATUS_TONE,
  cadenceSentence,
  followFigures,
  followGroups,
  followYear,
  followStatusLabel,
  gridBadge,
  nextEpisodeDay,
  shownStatus,
  nextSearchSentence,
  askSentence,
} from "./follow-vocabulary";
import { searchAgainFoot } from "./search-again-foot";
import { costDoor, grabFailedSentence, heldPickSentence, nothingBetter, outcomeSentence, refusedByProfile, waitsForAPick } from "../../lib/follow-outcome";

/** An act's target, as the attributes its button carries. */
const attributesOf = (act: Action): Record<string, string> =>
  Object.fromEntries(Object.entries(act.target ?? {}).map(([key, value]) => [`data-${key}`, String(value)]));

// The swipe action a follow that can be searched again reveals. It is a
// data-ATTRIBUTE VALUE the document-level delegation dispatches on — a contract
// with the engine, not copy; the label beside it is the copy, from `fr.json`.
const SEARCH_AGAIN = "chercher"; // french-ok: a data-attribute value, a contract

// « Suivis » — what one has asked the machine to watch. Three display modes
// (list, grouped, grid), a filter that ignores case and accents, and the one
// filter pill and sort pill. The page says out loud, in its own note, that the
// cadence is printed as the scheduler returns it — a raw cron expression on a
// phone card, which it names as the defect it is rather than hiding.
//
// `lead` is drawn over the list: the door to the follow rules, which the page hands in.
export function FollowsTab({ lead }: { lead?: ReactNode }): ReactElement {
  const state = useUiState();
  const { t } = useTranslation(), desktop = useDesktop();
  const reference = useEngineDrawing();
  const { icons } = reference;
  // The schedule, as the scheduler returns it — undefined until the read lands,
  // and then neither the cadence line nor the next slot says anything.
  const { data: cadenceExpression } = useGrabCadence();
  // The next search is the server's statement alone, null when it schedules none.
  // Never derived from the cadence: dev answers prod's cadence with no next search.
  const { data: nextSearchAt } = useGrabNextSearch();
  // WHAT THE SWIPE OFFERS IS WHAT THE PANEL OFFERS (§ 17): one table, keyed by
  // the act's verb, gates both — never an act drawn here the server refuses.
  const rights = useRights();

  // FROM THE CACHE (invariant 4). Following, unfollowing and grabbing are
  // mutations the engine's delegation still calls; their conversion is the
  // follows panel's own, and this is the read.
  const { data: followsRead, error: followsError, isError: followsIsError } = useFollows();
  const follows = followsRead ?? [];
  // REFUSED AND HOLDING NOTHING: a refused REFETCH keeps the cache's data, which stays drawn.
  const followsRefused = followsIsError && followsRead === undefined;
  // The search typed in the filter zone, which the empty note names.
  const term = String(state.filter ?? "").trim();
  // THE ONE PILL (§ 1.9): the filter and the sort in force, ONE derivation for
  // the list, the pill's count and its panel's (`follow-order.ts`).
  const visible = orderFollows(followsInView(follows, String(state.filter ?? "")), followFilterInForce(state),
    followSortInForce(state), term);
  // A PAUSED FOLLOW WAITS FOR HIM, folded at the end of the list and outside
  // its counts — the list and its pills are the follows being looked for. The
  // search, the filter and the sort in force are the fold's too.
  const paused = orderFollows(pausedInView(follows, String(state.filter ?? "")), followFilterInForce(state),
    followSortInForce(state), term);
  // WHERE EACH LETTER OR MONTH STARTS in it, for the list and the gallery; grouped by status, no order runs through it.
  const marks = followMarks(visible, followSortInForce(state), term);

  // THE HEADER PROMISES WHAT THE CARDS DO NOT DENY: the hours are the job's, served even where the schedules are
  // off, so the sentence follows the scheduler's next fire — none, and the search is stopped (row 615, finding 3).
  const cadenceLine = cadenceExpression === undefined || nextSearchAt === undefined ? null
    : nextSearchAt === null ? t("screens.acquisition.cadenceStopped") : cadenceSentence(cadenceExpression);

  const seriesState = (follow: Follow) =>
    follow.kind === "movie"
      ? null
      : follow.showStatus === "Continuing"
        ? t("screens.acquisition.seriesOngoing")
        : follow.showStatus === "Ended"
          ? t("screens.acquisition.seriesEnded")
          : null;

  const nextEpisodeOf = (follow: Follow) => {
    const day = nextEpisodeDay(follow);
    return day === null ? null : t("screens.acquisition.nextEpisodeOn", { date: day });
  };

  const descriptorOf = (follow: Follow, showStatus: boolean) => {
    const theirs = followedByOthers(follow, rights);
    const together = followedWith(follow, rights);
    return {
    title: follow.title,
    ids: follow.ids,
    // The row draws the poster the follow carries; without it the card falls
    // back to the initials, in a box of the poster's size (R177).
    poster: follow.poster,
    k: follow.kind,
    secondaryLine: [
      followYear(follow),
      follow.kind === "movie"
        ? t("screens.acquisition.movie")
        : t("screens.acquisition.series"),
      seriesState(follow),
    ]
      .filter(Boolean)
      .join(" · "),
    // WHAT THE FOLLOW'S ASKS SAY, counted per outcome, whatever its status (row 633): a follow with no catalogue reads
    // « Non vérifié » and still says what its rows found. A server that counts none leaves the older sentence.
    // THE RELEASE HE PICKED WAS NOT TAKEN, AND WHY, FIRST: the limit is said on the card, never in the log alone.
    reason: follow.answeredBy !== undefined ? t("screens.acquisition.answeredBy", { other: follow.answeredBy }) : [
      heldPickSentence(follow.pickHeld, t),
      // FOUND AND NOT TAKEN, or taken and lost: a follow that stays « à récupérer » says what stopped it.
      grabFailedSentence(follow.grabFailed, t),
      askSentence(follow, nextSearchAt)
      // A FILM AWAITED WHOSE ASKS THE SERVER DOES NOT COUNT still says it is not searched before its release.
      ?? (follow.releaseDate != null || (follow.releaseUndated === true && follow.status === "disabled")
        ? nextSearchSentence(follow, nextSearchAt) : null)
      ?? (follow.status === "pending"
        ? [
            outcomeSentence(follow, t),
            // THE FOLLOW'S OWN DATE WHEN THE PASS SKIPS IT, the scheduler's next fire otherwise (row 611, § 13).
            nextSearchSentence(follow, nextSearchAt),
          ]
            .filter(Boolean)
            .join(" ")
        : undefined),
    ].filter(Boolean).join(" ") || undefined,
    f: followFigures(follow) ?? undefined,
    // « NOUVEAU », the tag the card draws for a follow just made: the record
    // carried it and the row dropped it on the way (B-039), so nothing said
    // which follow was new but the order.
    fresh: follow.fresh,
    chip: showStatus
      ? { tone: STATUS_TONE[shownStatus(follow)], text: followStatusLabel(follow) }
      : undefined,
    caption:
      [
        // ITS OWN PAUSE FIRST, the follow going on for the others: its line read like theirs.
        ownPauseWords(follow, rights) === null ? null : t("surfaces.card.pausedOwn"),
        // THE DATE IS READ OFF `addedAt`, an epoch the server serves, through the
        // frame's own day formatting — never a string it pre-formatted (K3-G10).
        follow.addedAt
          // HELD WITH OTHERS, the date is the reader's own ask and says so: each reads its own.
          ? t(together === null ? "screens.acquisition.followedSince" : "screens.acquisition.followedSinceYou")
            + dayOf(follow.addedAt)
          : null,
        // A COUNT IS PRINTED ONLY WHERE A SEARCH RAN: a zero is not a fact — a follow with no wanted row has nothing
        // to search (the reprise carries none), and « never searched » has its own chip (row 615, finding 6).
        follow.searches != null && follow.searches > 0
          ? t(
              follow.searches > 1
                ? "screens.acquisition.searchesMany"
                : "screens.acquisition.searchesOne",
              { count: follow.searches },
            )
          : null,
        // THE EXCEPTION A PERSON ASKED FOR IT ALONE is said on its card: every other follow is French only.
        follow.subtitlesAccepted === true ? t("surfaces.card.subtitlesAccepted") : null,
        follow.profileOverride === undefined ? null : t("surfaces.card.profileOverridden"),
        nextEpisodeOf(follow),
        // WHO FOLLOWS IT, where it is not the account alone.
        theirs !== null ? t("surfaces.card.followedBy", { names: theirs })
          : together !== null ? t("surfaces.card.followedWith", { names: together }) : null,
      ]
        .filter(Boolean)
        .join(" · ") || undefined,
    };
  };

  // THE WAY OUT OF A SEARCH THAT REFUSED EVERY RELEASE, one tap away (row 857): the setting where a cost limit of the
  // configuration did, his profile where one of its demands did — the profile lifts no ceiling.
  const wayOutOf = (follow: Follow): MediumCardFoot | undefined => {
    // ANOTHER FILM CAME FOR IT: searched again on a tap, never by itself.
    if (follow.answeredBy !== undefined) return searchAgainFoot(follow.title, follow.ids);
    // THE RELEASES KEPT FOR A PICK stay there while the searches that follow conclude nothing (« non vérifié »).
    if ((follow.status === "pending" || follow.status === "unverified") && waitsForAPick(follow.searchRefusals))
      return { label: t("screens.acquisition.pickDoor"), attributes: { "data-releases": follow.title, [`data-${FOLLOW_KEY}`]: carriedId(followKeyOf(follow)) } };
    if (follow.status !== "pending") return undefined;
    const cost = costDoor(follow.searchRefusals, t);
    if (cost !== null) return { label: cost.label, attributes: { "data-open-setting": cost.setting } };
    const profileDoor = (label: string) =>
      ({ label, attributes: { "data-profile": follow.title, [`data-${FOLLOW_KEY}`]: carriedId(followKeyOf(follow)) } });
    // A REPLACEMENT THAT FOUND NOTHING BETTER: another quality is asked for on the profile, by a higher floor.
    if (follow.replacing === true && nothingBetter(follow) && actOffered("profile", follow, rights))
      return profileDoor(t("screens.acquisition.anotherQuality"));
    return refusedByProfile(follow) ? profileDoor(t("screens.releases.openProfile")) : undefined;
  };

  // A FOLLOW OF SOMEBODY ELSE'S IS FOLLOWED TOO from its own row (operator, 2026-12-30), beside its way out.
  const feetOf = (follow: Follow): MediumCardFoot[] => {
    const act = followedByOthers(follow, rights) === null || !idOffered(followKeyOf(follow)) ? null : joinAct(follow);
    const wayOut = wayOutOf(follow);
    // PAUSED FOR ONESELF ALONE: resumed from the row, as it is said there.
    const resume = ownPauseWords(follow, rights) === null || !idOffered(followKeyOf(follow)) ? [] : ownPauses(follow, rights);
    return [
      ...resume.map((one) => ({ label: one.text, attributes: attributesOf(one) })),
      ...(act === null ? [] : [{ label: act.text, solid: true, attributes: attributesOf(act) }]),
      ...(wayOut === undefined ? [] : [wayOut]),
    ];
  };

  const rowOf = (follow: Follow, showStatus: boolean) => {
    const offered = (verb: string, markup: string) => (actOffered(verb, follow, rights) ? markup : "");
    const title = escapeHtml(follow.title);
    // THE ROW'S PAUSE AND REMOVAL ACT ON THE FOLLOW'S OWN KEY (served-state P1), carried beside the verb and
    // never found again by the title two follows may share; a follow serving no identity is offered neither.
    const key = escapeHtml(carriedId(followKeyOf(follow)));
    const keyed = (verb: string, markup: string) => (key === "" ? "" : offered(verb, markup));
    // THE ROW'S ACT TOGGLES, AND ITS LABEL SAYS WHICH WAY (row 817): under « En pause » it resumes the follow, and
    // « Pause » there named the opposite of what a tap does. The verb and what it carries are the same either way.
    const paused = follow.status === "disabled";
    const pauseLabel = paused
      ? "screens.acquisition.swipeResume"
      : follow.kind === "movie" ? "screens.acquisition.swipeStopSearching" : "screens.acquisition.swipePause";
    // ITS OWN PAUSE, where others follow it too: the one for everybody is in its panel.
    const [own] = ownPauses(follow, rights);
    const ownMarkup = own === undefined ? null : keyed("pause-own", `<button class="${swipeAction({ tone: "pause" })}" data-part="swipe/action" data-action="pause" data-swipeact="pause-own" data-pause-own="${escapeHtml(String(own.target?.["pause-own"] ?? ""))}" data-${FOLLOW_KEY}="${key}">${svgIcon(follow.ownPaused === true ? icons.play : icons.pause)}${t(follow.ownPaused === true ? "screens.acquisition.swipeResumeOwn" : "screens.acquisition.swipePauseOwn")}</button>`);
    return swipeRowMarkup(
      mediumCardMarkup(descriptorOf(follow, showStatus), offeredFeet(feetOf(follow), follow, rights)),
      (ownMarkup ?? keyed("pause", `<button class="${swipeAction({ tone: "pause" })}" data-part="swipe/action" data-action="pause" data-swipeact="pause" data-pause="${title}" data-${FOLLOW_KEY}="${key}">${svgIcon(paused ? icons.play : icons.pause)}${t(pauseLabel)}</button>`))
        + keyed("remove", `<button class="${swipeAction({ tone: "remove" })}" data-part="swipe/action" data-action="remove" data-swipeact="remove" data-remove="${title}" data-${FOLLOW_KEY}="${key}">${svgIcon(icons.trash)}${t("screens.acquisition.swipeRemove")}</button>`),
      follow.status === "pending" || follow.status === "to_grab"
        ? keyed("search-again", `<button class="${swipeAction({ tone: "resume" })}" data-part="swipe/action" data-action="resume" data-swipeact="${SEARCH_AGAIN}" data-search-again="${title}" data-${FOLLOW_KEY}="${key}">${svgIcon(icons.refresh)}${t("screens.acquisition.swipeSearch")}</button>`)
        : "",
    );
  };

  // THE PAUSE IS SAID, AND IT USED TO BE SAID ONLY BY HALF THE TILES (B-350,
  // operator-reported). The subtitle was `followFraction(follow) ?? (disabled ? …)`,
  // and `followFraction` answers null for a FILM and only for a film: every series
  // has a fraction, so the `??` never reached its second branch for one. A
  // paused film therefore read « en pause » and a paused series read « 6/7 » —
  // the same state, one of them announced and the other left to the dimming
  // alone, which says « something » and never says what.
  //
  // The two are ASSEMBLED rather than chosen between: the fraction is what the
  // tile is for and the pause is what changes how to read it, so a paused series
  // keeps its figure AND carries the word. A film has no fraction and the join
  // leaves it exactly as it was.
  const tileOf = (follow: Follow) => {
    const paused = follow.status === "disabled";
    const said = [
      followFigures(follow),
      paused ? t("screens.acquisition.paused") : ownPauseWords(follow, rights) === null ? null : t("surfaces.card.pausedOwn"),
    ].filter(Boolean);
    return tileMarkup({
      title: follow.title,
      // The year remains the fallback for a tile with nothing else to say — a
      // film that is neither paused nor counted.
      subtitle: said.length ? said.join(" · ") : followYear(follow),
      artwork: posterArtwork(icons, follow.poster, follow.title, follow.kind),
      muted: paused,
      badge: tileBadgeOf(gridBadge(follow)),
      // THE SHEET IS NAMED FIRST, and the order is load-bearing: the registry
      // answers the first registered key in ATTRIBUTE order, so `data-panel`
      // written first would make a tap on the tile open the panel the LONG
      // PRESS is for. A tap opens the medium; the press opens its panel.
      attributes: {
        ...(providerAddress(follow.ids, follow.kind) === null ? {}
          : { "data-mediasheet": follow.title, ...sheetLinkAttributes(follow.ids, follow.kind) }),
        "data-panel": mediumAddress(follow.title, follow),
      },
    });
  };

  // EACH BRANCH DRAWS ITS OWN CONTAINER and fills it. The legacy interpolated a
  // complete element here — a `.sec`, a `.gallery`, an `.empty`, a skeleton or an
  // error surface — and React cannot inject markup without a host, so the host
  // IS that element rather than a wrapper around it.
  let content: ReactElement;
  if (state.phase === "error" || followsRefused) {
    // BEFORE THE LOADING FACE: a real refused read leaves the phase as it was, since nothing served sets "error".
    content = (
      <SurfaceError subject={t("screens.acquisition.errorFollows")} failure={followsError ?? undefined} />
    );
  } else if (state.phase === "loading" || followsRead === undefined) {
    // A READ THAT HAS NOT ANSWERED IS NOT AN EMPTY ANSWER: the loading face, never « Aucun suivi. ».
    content = (
      <div className={`${sectionClass()} ${cardColumns()}`} data-part="section"><Skeletons count={5} shape="card" /></div>
    );
  } else if (term === "" && follows.length > 0 && follows.every((follow) => follow.status === "disabled")) {
    // EVERY FOLLOW IS PAUSED: the list is empty, the fold below is not — never
    // « Aucun suivi. » above « En pause 1 » (row 410, D13).
    content = (
      <Markup
        className={emptyNote()} data-part="empty-state"
        html={emptyNoteMarkup(t("screens.acquisition.emptyAllPaused"), t("screens.acquisition.emptyAllPausedBody"))}
      />
    );
  } else if (visible.length === 0 && paused.length > 0) {
    // WHAT IS ASKED FOR IS PAUSED: never « none has this name » above the fold that holds it.
    content = (
      <Markup
        className={emptyNote()} data-part="empty-state"
        html={emptyNoteMarkup(t("screens.acquisition.emptyOnlyPaused"), t("screens.acquisition.emptyAllPausedBody"))}
      />
    );
  } else if (visible.length === 0) {
    content = (
      <Markup
        className={emptyNote()} data-part="empty-state"
        html={emptyNoteMarkup(
      term !== ""
        ? t("screens.acquisition.emptyFilter", {
            // ESCAPED, because this string is injected as HTML: i18next
            // interpolates without escaping — right for a React text node,
            // wrong here — and the legacy escaped it at exactly this spot.
            term: escapeHtml(state.filter as string),
          })
        // FOLLOWS HELD, THE PILL KEEPS NONE: never « Aucun suivi. » above « En pause N » (row 410, D13).
        : follows.length > 0
          ? t("screens.acquisition.emptyPill", { pill: t(followFilterWord(followFilterInForce(state))) })
          : t("screens.acquisition.emptyNoFollows"),
      term !== ""
        ? t("screens.acquisition.emptyFilterBody", { count: follows.length })
        : follows.length > 0
          ? t("screens.acquisition.emptyPillBody", { all: t(followFilterWord(FOLLOW_FILTERS[0])) })
          // `strong`, never `b`: the note draws every `b` as a block, and the « + » is a word of the sentence.
          : `${t(desktop ? "screens.acquisition.emptyNoFollowsBodyBeforeWide" : "screens.acquisition.emptyNoFollowsBodyBefore")}<strong>${t(desktop ? "navigation.actionButtonWord" : "screens.acquisition.emptyNoFollowsBodyPlus")}</strong>${t(desktop ? "screens.acquisition.emptyNoFollowsBodyAfterWide" : "screens.acquisition.emptyNoFollowsBodyAfter")}`,
        )}
      />
    );
  } else if (state.followMode === "grid") {
    content = (
      <>
        <Legend entries={badgeLegend(visible)} />
        <IndexedRows index={marks} total={visible.length}>
          <Markup
            className={posterGrid()} data-part="grid"
            html={visible.map(tileOf).join("")}
          />
        </IndexedRows>
      </>
    );
  } else if (state.followMode === "group") {
    content = (
      <>
        {followGroups().map((group) => {
          const items = visible.filter((follow) =>
            // ONE THAT WAITS FOR A PERSON asks something, whatever its status says is coming.
            group.statuses.includes(follow.stop === TO_HANDLE ? "pending" : follow.status),
          );
          if (items.length === 0) return null;
          // A heterogeneous group KEEPS the chip on its cards: its header
          // cannot say which of its three values each card carries. So does the
          // announced group, whose chip carries the first episode's date.
          const showStatus = group.keepsChip;
          return (
            <Markup tag="section"
              key={group.label}
              className={`${sectionClass()} ${followRows()} ${cardColumns()}`} data-part="section"
              html={sectionInnerMarkup(group.tone, group.label, String(items.length),
                items.map((item) => rowOf(item, showStatus)).join(""))}
            />
          );
        })}
      </>
    );
  } else {
    content = (
      <IndexedRows index={marks} total={visible.length}>
        <Markup
          className={`${sectionClass()} ${followRows()} ${cardColumns()}`} data-part="section"
          html={visible.map((follow) => rowOf(follow, true)).join("")}
        />
      </IndexedRows>
    );
  }

  // BESIDE ITS LIST, THE ROW'S PANEL (choice 2B): the posters keep the whole width, a tap on one opens its medium.
  const stands = state.followMode !== "grid" && state.phase !== "error" && !followsRefused
    && (state.phase === "loading" || followsRead === undefined || follows.length > 0);
  return (
    <SplitView use="panel" stands={stands} list={() => <>
      {/* NO COUNT BEFORE THE LIST IS READ: « Tout 0 » over the loading face says that nothing is followed. */}
      <FollowsFilters shown={followsRead === undefined || state.phase === "loading" ? undefined : visible.length} />
      <p className={cadence()} data-part="cadence">{cadenceLine}</p>
      <div className={body()} data-part="surface/body">
        {lead}
        {content}
        {paused.length === 0 || state.phase !== "ready" ? null : (
          <section className={sectionClass()} data-part="section/paused">
            <Disclosure summary={<Markup html={sectionInnerMarkup(STATUS_TONE.disabled, t("screens.acquisition.followsPaused"), String(paused.length), "")} />}>
              {state.followMode === "grid" ? (
                <Markup className={posterGrid()} data-part="grid" html={paused.map(tileOf).join("")} />
              ) : (
                <Markup className={`${foldedCards()} ${cardColumns()}`} data-part="folded-cards" html={paused.map((follow) => rowOf(follow, true)).join("")} />
              )}
            </Disclosure>
          </section>
        )}
      </div>
    </>} />
  );
}
