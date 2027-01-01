import { seasonEpisodesFoot } from "../../lib/season-episodes";
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { SplitView } from "../../ui/split-view";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { offeredFeet } from "./act-rights";
import { useRights } from "../../lib/account";
import { mediumCardMarkup } from "./card-markup";
import { awaitsRelease, inFlightCards } from "../../lib/arrival-slots";
import type { QueueCard } from "../../lib/engine-queue";
import { followOffered } from "./follow-offer";
import { removedSearchFoot, searchAgainFoot } from "./search-again-foot";
import { requestDropFoot } from "./request-drop";
import { episodeSetAsideFoot } from "./episode-set-aside";
import { filingAbandonFoot } from "./filing-abandon";
import { useFollows, useTriggerOff } from "./queries";
import { splitOnTrigger } from "./trigger-wait";
import { useAcquisitionQueue } from "../../lib/queue";
import { useUiState } from "../../lib/store-access";
import { body, emptyNote, section as sectionClass, cardColumns } from "../../ui/variants";
import { IndexedRows } from "../../ui/indexed-rows";
import { Markup, emptyNoteMarkup, sectionInnerMarkup } from "../../ui/markup";
import { NOW_SEARCH_KEY, NowFilters, nowFilterInForce, nowSortInForce } from "./now-filters";
import { nowMarks, orderNow } from "./now-order";

// « En cours » — what moves, « En vol », then the films asked for that are not released yet, and
// « rien en cours » when there is neither. What waits to be taken is taken from the
// follow's sheet; what reached the library reads in the Médiathèque's
// « Récents »; what was not found reads on the follow; what waits for the
// operator's hand is « À traiter ».
//
// THE ZONE IS THE TAB'S SIBLING, BEFORE ITS BODY, whatever the read says: the
// filter and sort zone keeps its place from tab to tab (`acquisition-zone.tsx`).
export function NowTab(): ReactElement {
  const state = useUiState();
  const { t } = useTranslation();
  // EVERY HOOK BEFORE THE PLACEHOLDER'S RETURN. Called after it, the loaded body
  // rendered two hooks more than the pass before, and React logged #310 on the
  // console each time a non-ready state gave way to a loaded one (B-320).
  //
  // WHICH WORLD. The mock layer carries two;
  // the key carries it, so a surface never reads the other one's cards.
  const scenario = state.scen === "loaded" ? "loaded" : "";
  const { data: queue, error: queueError, isError } = useAcquisitionQueue(scenario);
  // REFUSED AND HOLDING NOTHING: a refused REFETCH keeps the cache's data (`isError` stays true), and that data stays drawn.
  const queueRefused = isError && queue === undefined;
  const { data: follows } = useFollows();
  // THE ACTS ARE THE ACCOUNT'S (§ 17): a card it may only read draws no foot.
  const rights = useRights();
  // WHY THE AUTOMATIC TRIGGER IS OFF, if it is (row 403): a complete download it alone would take waits.
  const off = useTriggerOff();

  // A REFUSED READ IS SAID WHATEVER THE PHASE: nothing served sets the error phase, so a real refusal
  // would otherwise leave the loading face.
  // A READ THAT HAS NOT ANSWERED IS NOT AN EMPTY ANSWER: the loading face, never « nothing is on its way ».
  if (state.phase !== "ready" || queueRefused || queue === undefined) {
    return (
      <SplitView use="panel" stands={state.phase !== "error" && !queueRefused} list={() => <>
        <NowFilters />
        <div
          className={body()}
          data-part="surface/body"
        >
          {state.phase === "error" || queueRefused ? (
            <SurfaceError subject={t("screens.acquisition.errorNow")} failure={queueError ?? undefined} />
          ) : (
            <div className={`${sectionClass()} ${cardColumns()}`} data-part="section">
              <Skeletons count={4} shape="card" />
            </div>
          )}
        </div>
      </>} />
    );
  }

  // THE ARRIVALS ARE CARDS HERE (ruling 2), on their way; what is blocked is
  // « À traiter »'s, a tab of its own with its count, and is not repeated here.
  const onTheirWay = queue ? inFlightCards(queue) : [];
  // THE ONE DERIVATION of the list, the pill's count and its panel's: the filter and the sort in force, the search applied.
  const inflight = orderNow(onTheirWay, nowFilterInForce(state), nowSortInForce(state), String(state[NOW_SEARCH_KEY] ?? ""));
  // A FILM NOT RELEASED YET IS NOT « EN VOL »: it stands in its own section, after what moves.
  const upcoming = inflight.filter(awaitsRelease);
  const { flying, waiting } = splitOnTrigger(inflight.filter((card) => !awaitsRelease(card)), off);
  // « Suivre », PROPOSED on an arrived series nobody follows (ruling 1). A card that waits says why.
  // « Abandonner la demande » on a one-off its asker may still drop, nothing grabbed (row 1016).
  const cardOf = (card: QueueCard, reason?: string) => {
    const feet = [
      // IT SAYS THAT NOBODY FOLLOWS THE SHOW: never before the follows are read.
      follows !== undefined && followOffered(card, follows)
        ? {
            label: t("screens.acquisition.followFoot"),
            attributes: {
              "data-follow": card.title,
              "data-follow-ids": JSON.stringify(card.ids),
            },
          }
        : undefined,
      searchAgainFoot(card.askedFor, card.askedForIds),
      removedSearchFoot(card),
      seasonEpisodesFoot(card),
      requestDropFoot(card, card.title, rights.id),
      episodeSetAsideFoot(card, card.title),
      filingAbandonFoot(card),
    ].filter((foot) => foot !== undefined);
    return mediumCardMarkup(
      reason === undefined ? card : { ...card, reason },
      offeredFeet(feet.length === 0 ? undefined : feet.length === 1 ? feet[0] : feet, card, rights),
      // READ WHILE IT MOVES: no step of a journey changes the height of its card, so no list jumps.
      true,
    );
  };

  return (
    <SplitView use="panel" stands={onTheirWay.length > 0} list={() => <>
      <NowFilters shown={inflight.length} />
      <div
        className={body()}
        data-part="surface/body"
      >
        {inflight.length === 0 ? (
          <Markup
            className={emptyNote()}
            data-part="empty-state"
            html={emptyNoteMarkup(t(onTheirWay.length === 0 ? "screens.acquisition.nowEmpty" : "screens.acquisition.nowFilterEmpty"), "")}
          />
        ) : null}
        {flying.length > 0 ? (
          <IndexedRows index={nowMarks(flying, nowSortInForce(state), String(state[NOW_SEARCH_KEY] ?? ""))} total={flying.length} head={1}>
            <Markup
              tag="section"
              className={`${sectionClass()} ${cardColumns()}`}
              data-part="section"
              html={sectionInnerMarkup("info", t("screens.acquisition.inflight"), String(flying.length),
                flying.map((card) => cardOf(card)).join(""))}
            />
          </IndexedRows>
        ) : null}
        {/* NOTHING WILL TAKE THEM while the trigger is off: not « En vol », each card says why it waits. */}
        {waiting.length > 0 && off !== null ? (
          <Markup
            tag="section"
            className={`${sectionClass()} ${cardColumns()}`}
            data-part="section/trigger-waiting"
            html={sectionInnerMarkup("waiting", t("screens.acquisition.triggerWaiting"), String(waiting.length),
              waiting.map((card) => cardOf(card, t(`screens.acquisition.triggerWaitingReason.${off}`))).join(""))}
          />
        ) : null}
        {upcoming.length > 0 ? (
          <Markup
            tag="section"
            className={`${sectionClass()} ${cardColumns()}`}
            data-part="section/upcoming"
            html={sectionInnerMarkup("upcoming", t("screens.acquisition.notReleasedYet"), String(upcoming.length),
              upcoming.map((card) => cardOf(card)).join(""))}
          />
        ) : null}
      </div>
    </>} />
  );
}
