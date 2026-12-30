// « À traiter » — every block, in the app or elsewhere (Q7 of 2026-10-01).
//
// A TAB OF ITS OWN (ruling 10), ONE FLAT LIST (DECIDED 1 of maquette-blocked,
// amending ruling 10's sections): no section says what unblocks a card — its
// cause line does — and the one-pill filter and sort stand above it, the
// order by urgency by default (`todo-order.ts`). Never an empty screen
// (DOIT-7): with nothing blocked, it says so and says where the rest is; a
// filter that keeps nothing says so in its own words.
//
// WHAT HE SET ASIDE IS LAST, AND FOLDED (ruling 16): « Mis de côté » is not
// forgotten — its files are still on the machine — but it waits for nobody's
// hand but his, when he chooses; so it closes the tab, shut, and counts neither
// in the tab's number nor in the bar's badge.
import type { MediumCardFoot } from "./card-markup";
import { asksAudio, asksYear, abandonedInPlace } from "../../lib/reasons";
import { costDoor, waitsForAPick } from "../../lib/follow-outcome";
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { actOffered, offeredFeet } from "./act-rights";
import { isOwn } from "../../lib/rights";
import { askedOnce, requestDropFoot } from "./request-drop";
import { episodeSetAsideFoot } from "./episode-set-aside";
import { useRights } from "../../lib/account";
import { blockDoor, lostSeedCardMarkup, mediumCardMarkup, onSchedule, outageCardMarkup, plexFoundNothing, plexNoSection, plexTitleSuspect, triggerHoldCardMarkup } from "./card-markup";
import { closureFoot } from "./closure-markup";
import { lostSeedCards, outageCards, setAsideCards, todoCards, ladderIdOf } from "../../lib/arrival-slots";
import { causeOf, opensProfile, orderTodo, orderTodoItems, todoMarks } from "./todo-order";
import { TODO_SEARCH_KEY, TodoPills, todoFilterInForce, todoSortInForce } from "./todo-pills";
import { useResumedMessage } from "./resumed";
import { useGrabNextSearch, useTriggerOff } from "./queries";
import { triggerHolds } from "./trigger-wait";
import { IndexedRows } from "../../ui/indexed-rows";
import { Disclosure } from "../../ui/disclosure";
import { removalMedium } from "../../lib/staged-removal";
import { STAGED_MEDIUM, carriedMedium, useAcquisitionQueue, useStaging } from "../../lib/queue";
import { FOLLOW_KEY, JOURNEY_ID, carriedId, idOffered } from "../../lib/act-ids";
import { followKeyOf } from "../../lib/follow-key";
import { type QueueCard } from "../../lib/engine-queue";
import { useUiState } from "../../lib/store-access";
import { body, emptyNote, foldedCards, section as sectionClass } from "../../ui/variants";
import { Markup, emptyNoteMarkup, sectionInnerMarkup } from "../../ui/markup";

/**
 * The « À traiter » tab's body.
 *
 * @returns The body.
 */
export function TodoTab(): ReactElement {
  const state = useUiState();
  const { t } = useTranslation();
  // EVERY HOOK BEFORE THE PLACEHOLDER'S RETURN — `NowTab`'s reason (B-320).
  const scenario = state.scen === "loaded" ? "loaded" : "";
  const { data: queue, error: queueError, isError } = useAcquisitionQueue(scenario);
  // REFUSED AND HOLDING NOTHING — `NowTab`'s reason.
  const queueRefused = isError && queue === undefined;
  // THE STAGING READ IS OBSERVED HERE because the panels this tab opens derive
  // their act from it (`queueNow().stuck`): a folder the read does not hold is
  // offered its journey instead of « Résoudre ». An unobserved answer is not
  // read at all on a cold load.
  useStaging(scenario);
  // THE ACTS ARE THE ACCOUNT'S (§ 17): a card it may only read draws no foot.
  const rights = useRights();
  // A BLOCK THE ENGINE LIFTS while he looks at this tab is said (DECIDED 5).
  useResumedMessage(queue);
  // WHY THE AUTOMATIC TRIGGER IS OFF, if it is — `NowTab`'s read (row 403).
  const off = useTriggerOff();
  // WHETHER ANY SEARCH IS SCHEDULED, the scheduler's own answer « Suivis » reads: a card promises no next search otherwise.
  const { data: nextSearch } = useGrabNextSearch();
  // A REFUSED READ IS SAID WHATEVER THE PHASE — `NowTab`'s reason.
  // A READ THAT HAS NOT ANSWERED IS NOT AN EMPTY ANSWER: the phase is « ready » from arrival, so the tab drew
  // « Rien n'est bloqué. » and counted 0 until the queue landed — false whenever something was blocked.
  if (state.phase !== "ready" || queueRefused || queue === undefined) {
    return (
      <>
        <TodoPills />
        <div
          className={body()}
          data-part="surface/body"
        >
          {state.phase === "error" || queueRefused ? (
            <SurfaceError subject={t("screens.acquisition.errorTodo")} failure={queueError ?? undefined} />
          ) : (
            <div className={sectionClass()} data-part="section">
              <Skeletons count={3} shape="card" />
            </div>
          )}
        </div>
      </>
    );
  }
  const blocked = queue ? todoCards(queue, (card) => isOwn(card, rights)) : [];
  // A TRACKER THAT DOES NOT ANSWER IS ONE CARD (ruling A of 2026-12-10), ordered and filtered with the rest;
  // the media its outage holds stay in « En cours », the reason on their card.
  const outages = queue ? outageCards(queue) : [];
  // THE TRIGGER OFF HOLDING DOWNLOADS IS ONE CARD (row 403), as an outage is; its downloads stay in « En cours ».
  const holds = triggerHolds(queue, off);
  // A TORRENT WHOSE FILES LEFT THE DISK while it was owed: its card says it, and nothing is removed for him.
  const lost = queue ? lostSeedCards(queue) : [];
  const filter = todoFilterInForce(state);
  const drawn = orderTodoItems(blocked, outages, filter, todoSortInForce(state), String(state[TODO_SEARCH_KEY] ?? ""),
    holds, lost);
  // THE FOLD UNDER THE LIST HOLDS WHAT IS ASKED FOR, as the list does: its figure is the filter's and the search's.
  const setAside = orderTodo(setAsideCards(queue), filter, todoSortInForce(state), String(state[TODO_SEARCH_KEY] ?? ""));
  // AN ACT ON THE CARD'S FOLDER CARRIES THE CARD'S OWN STAGED MEDIUM beside its verb (row 106): two
  // cards share a title, and a verb re-finding its card by title could reach the other's folder.
  const onFolder = (card: QueueCard) => ({ [`data-${STAGED_MEDIUM}`]: carriedMedium(card.mediaId) });
  // A REMOVAL NAMES THE FOLDER ITS CARD'S FILES ARE IN, a later journey's included, and the journey beside it.
  const onRemoval = (card: QueueCard) => ({ [`data-${STAGED_MEDIUM}`]: carriedMedium(removalMedium(card)) });
  // A TUNNEL'S ACT CARRIES THE CARD'S OWN JOURNEY beside its verb (served-state P1): the tunnel's key the
  // card served, never found again by the title two cards share. A CARD NO TUNNEL CARRIES YET (`journeyId`
  // null) is not offered the act — no title stands in for the key.
  const onJourney = (card: QueueCard) => ({ [`data-${JOURNEY_ID}`]: carriedId(card.journeyId) });
  const ofJourney = <Foot,>(card: QueueCard, foot: Foot): Foot[] => (idOffered(card.journeyId) ? [foot] : []);
  // EACH CARD OFFERS WHAT UNBLOCKS IT, by its cause — never by a section.
  const feet = (card: QueueCard) => {
    const cause = causeOf(card);
    // A STEP THAT CANNOT FINISH is unblocked by a relaunch, never by an identity
    // pick: such a card offers « Relancer » and no « Résoudre ».
    if (cause === "step")
      return offeredFeet([
        // A FILM NO SOURCE DATES is unblocked by its year, typed in its journey: relaunched as it is, it is refused again.
        // THE AUDIO ASKED IS NOT THERE: the two answers are in its journey, under the sentence that says what the file holds.
        ...ofJourney<MediumCardFoot>(card, asksAudio(card.failedReason) && actOffered("audio-keep", card, rights)
          ? { label: t("screens.acquisition.todoAudioFoot"), solid: true, attributes: { "data-journey": ladderIdOf(card) ?? "" } }
          : asksYear(card.failedReason) && actOffered("journey-year", card, rights)
          ? { label: t("screens.acquisition.todoYearFoot"), solid: true, attributes: { "data-journey": ladderIdOf(card) ?? "" } }
          : { label: t("screens.acquisition.todoRequeueFoot"), attributes: { "data-journey-requeue": card.title, ...onJourney(card) } }),
        // THE CARD KEEPS TWO FEET (row 949): a third, « Re-scraper ce passage », made the card of a folder to file with no
        // readable id taller than R47 allows its poster, and at 390 px beside the two others it wrapped. The journey's
        // own rescrape stands in its panel, under the whole sentence that names it.
        // NO FOLDER, NOTHING TO SET ASIDE: the act is not offered where it could only refuse. A FOLDER NOT FOUND since a
        // step was cut short, or what is no medium and stays where it is, leaves the journey itself to give up.
        ...(abandonedInPlace(card) ? ofJourney(card, { label: t("screens.acquisition.abandonFoot"), attributes: { "data-lost-abandon": card.title, ...onJourney(card) } }) : []),
        ...(removalMedium(card) === null || abandonedInPlace(card) ? [] : [{ label: t("screens.acquisition.abandonFoot"), attributes: { "data-journey-abandon": card.title, ...onRemoval(card), ...onJourney(card) } }]),
      ], card, rights);
    // NOTHING FOUND, NOTHING TO CONFIRM: « Corriger » looks the item up again, « Revérifier »
    // runs the Plex check again, and « Abandonner » is the way out when Plex never shows it.
    if (cause === "plex" && plexFoundNothing(card.plexMatch))
      return offeredFeet([
        // NO SECTION OF PLEX, NO ITEM TO CORRECT: the act could only be refused.
        ...(plexNoSection(card.plexMatch) ? [] : ofJourney(card, { label: t("screens.acquisition.plexCorrectFoot"), solid: true, attributes: { "data-plex-correct": card.title, ...onJourney(card) } })),
        ...ofJourney(card, { label: t("screens.acquisition.plexRecheckFoot"), attributes: { "data-journey-requeue": card.title, ...onJourney(card) } }),
        ...ofJourney(card, { label: t("screens.acquisition.abandonFoot"), attributes: { "data-plex-abandon": card.title, ...onJourney(card) } }),
      ], card, rights);
    // THE RIGHT IDENTIFIER UNDER ANOTHER TITLE is confirmed and nothing else: « Corriger » re-matches Plex
    // on the identifier it already holds, and changed nothing.
    if (cause === "plex" && plexTitleSuspect(card.plexMatch))
      return offeredFeet([
        ...ofJourney(card, { label: t("screens.acquisition.plexConfirmFoot"), solid: true, attributes: { "data-plex-confirm": card.title, ...onJourney(card) } }),
      ], card, rights);
    // A MATCH TO CONFIRM is answered on the match itself, never by an identity pick.
    if (cause === "plex")
      return offeredFeet([
        ...ofJourney(card, { label: t("screens.acquisition.plexConfirmFoot"), solid: true, attributes: { "data-plex-confirm": card.title, ...onJourney(card) } }),
        ...ofJourney(card, { label: t("screens.acquisition.plexCorrectFoot"), attributes: { "data-plex-correct": card.title, ...onJourney(card) } }),
        // PLEX MAY HAVE READ THE FOLDER SINCE it answered: the check is run again from here.
        ...ofJourney(card, { label: t("screens.acquisition.plexRecheckFoot"), attributes: { "data-journey-requeue": card.title, ...onJourney(card) } }),
      ], card, rights);
    // A CLOSED TUNNEL IS READ ON ITS CARD (row 836, L8): the tab counts the card, so its ONE foot is the act that
    // takes it out of the count — « Marquer comme vu », labelled, never a « × » (DECIDED 2), addressed by the
    // card's own journey. ONE FOOT, as every answer of this tab (DECIDED 6): a second stacked under the reason
    // made the card taller than its poster can follow (R47); « Voir la fiche » stays in its panel. A card no
    // journey serves cannot be marked: it keeps « Voir la fiche ».
    if (cause === "closed") {
      if (idOffered(card.journeyId))
        return offeredFeet({ label: t("panels.journey.markSeen"), attributes: { "data-closure-seen": card.title, ...onJourney(card) } }, card, rights)
          ?? closureFoot(card);
      // A DOWNLOAD COMPLETE THAT WILL NEVER BE FILED: the act that ends its request, where the account may end
      // it (its own film or one-off) — the card stood here with no way out but qBittorrent.
      // A FOLLOWED SHOW'S EPISODE has its own act: « Ne plus attendre cet épisode », the follow going on.
      const drop = requestDropFoot(card, card.title, rights.id) ?? episodeSetAsideFoot(card, card.title);
      return (drop === undefined ? undefined : offeredFeet(drop, card, rights)) ?? closureFoot(card);
    }
    // NO FOLDER TO RESOLVE, EVERY RELEASE REJECTED: his profile is the way out, the releases screen lists none (row 615).
    // UNLESS A COST LIMIT REFUSED THEM: the profile lifts no ceiling, and the setting is where it is settled.
    // THE RELEASES KEPT FOR A PERSON'S PICK are listed there: the profile refused none of them.
    if (opensProfile(card) && waitsForAPick(card.searchRefusals))
      return offeredFeet({ label: t("screens.acquisition.pickDoor"), attributes: { "data-releases": card.title, [`data-${FOLLOW_KEY}`]: carriedId(followKeyOf(card)) } },
        card, rights);
    const cost = opensProfile(card) ? costDoor(card.searchRefusals, t) : null;
    if (cost !== null)
      return offeredFeet({ label: cost.label, attributes: { "data-open-setting": cost.setting } }, card, rights);
    // A SEASON ASKED ONCE HAS NO PROFILE PAGE: its way out is the request's own.
    if (opensProfile(card) && askedOnce(card)) {
      const drop = requestDropFoot(card, card.title, rights.id);
      return drop === undefined ? undefined : offeredFeet(drop, card, rights);
    }
    if (opensProfile(card))
      return offeredFeet({ label: t("screens.releases.openProfile"), attributes: { "data-profile": card.title, [`data-${FOLLOW_KEY}`]: carriedId(followKeyOf(card)) } },
        card, rights);
    if (cause === "resolve")
      return offeredFeet({ label: t("screens.acquisition.blockedFoot"), attributes: { "data-resolution": card.title, ...onFolder(card), ...onJourney(card) } },
        card, rights);
    // AN EXTERNAL BLOCK'S FOOT HOLDS ITS DOOR ALONE (DECIDED 6), where its
    // cause is settled; « Abandonner » stays in its panel.
    return blockDoor(card, rights);
  };
  return (
    <>
      {/* THE ZONE IS THE TAB'S SIBLING, BEFORE ITS BODY — `NowTab`'s reason. */}
      <TodoPills shown={drawn.length} />
      <div
        className={body()}
        data-part="surface/body"
      >
        {blocked.length + outages.length + holds.length + lost.length === 0 ? (
          <Markup
            className={emptyNote()}
            data-part="empty-state"
            html={emptyNoteMarkup(
              t("screens.acquisition.todoEmptyTitle"),
              t("screens.acquisition.todoEmptyBody"),
            )}
          />
        ) : drawn.length === 0 ? (
          <Markup
            className={emptyNote()}
            data-part="empty-state"
            html={emptyNoteMarkup(t("screens.acquisition.todoFilterEmpty"), "")}
          />
        ) : (
          <IndexedRows index={todoMarks(drawn, todoSortInForce(state), String(state[TODO_SEARCH_KEY] ?? ""))} total={drawn.length}>
            <Markup
              tag="section"
              className={sectionClass()}
              data-part="section"
              html={drawn
                .map((item) => (item.card ? mediumCardMarkup(onSchedule(item.card, nextSearch), feet(item.card))
                  : item.outage ? outageCardMarkup(item.outage, rights)
                  : item.lost ? lostSeedCardMarkup(item.lost) : triggerHoldCardMarkup(item.hold, rights)))
                .join("")}
            />
          </IndexedRows>
        )}
        {setAside.length === 0 ? null : (
          <section className={sectionClass()} data-part="section/set-aside">
            <Disclosure
              summary={
                <Markup
                  html={sectionInnerMarkup(
                    "waiting",
                    t("screens.acquisition.todoSetAside"),
                    String(setAside.length),
                    "",
                  )}
                />
              }
            >
              <Markup
                className={foldedCards()}
                html={setAside
                  .map((card) =>
                    mediumCardMarkup(
                      card,
                      offeredFeet(
                        [
                          {
                            label: t("screens.acquisition.blockedFoot"),
                            attributes: { "data-resolution": card.title, ...onFolder(card), ...onJourney(card) },
                          },
                          {
                            label: t("screens.acquisition.deleteFoot"),
                            attributes: { "data-staging-delete": card.title, ...onRemoval(card), ...onJourney(card) },
                          },
                        ],
                        card,
                        rights,
                      ),
                    ),
                  )
                  .join("")}
              />
            </Disclosure>
          </section>
        )}
      </div>
    </>
  );
}
