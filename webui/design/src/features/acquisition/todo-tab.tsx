// « À traiter » — every block, in the app or elsewhere (Q7 of 2026-10-01).
//
// A TAB OF ITS OWN (ruling 10), ONE FLAT LIST (DECIDED 1 of maquette-blocked,
// amending ruling 10's sections): no section says what unblocks a card — its
// cause line does — and the one-pill filter and sort stand above it, the
// order by urgency by default (`todo-order.ts`). Never an empty screen
// (DOIT-7): with nothing blocked, it says so and says where the rest is; a
// filter that keeps nothing says so in its own words.
//
// IT OPENS ON « POUR VOUS » (the operator, 2026-12-31): the cards the account can do something of, those the badge
// counts, whoever asked for the title. « Tout » adds the cards it only reads.
//
// WHAT HE SET ASIDE IS LAST, AND FOLDED (ruling 16): « Mis de côté » is not
// forgotten — its files are still on the machine — but it waits for nobody's
// hand but his, when he chooses; so it closes the tab, shut, and counts neither
// in the tab's number nor in the bar's badge.
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { offeredFeet } from "./act-rights";
import { onFolder, onJourney, onRemoval, todoFeet } from "./todo-feet";
import { useRights } from "../../lib/account";
import { lostSeedCardMarkup, mediumCardMarkup, onSchedule, outageCardMarkup, triggerHoldCardMarkup } from "./card-markup";
import { setAsideCards } from "../../lib/arrival-slots";
import { orderTodo, orderTodoItems, todoMarks, type TodoItem } from "./todo-order";
import { TODO_SEARCH_KEY, TodoPills, todoFilterInForce, todoSortInForce } from "./todo-pills";
import { useResumedMessage } from "./resumed";
import { useGrabNextSearch, useTriggerOff } from "./queries";
import { asksOf, todoList } from "./todo-list";
import { IndexedRows } from "../../ui/indexed-rows";
import { SplitView } from "../../ui/split-view";
import { Disclosure } from "../../ui/disclosure";
import { useAcquisitionQueue, useStaging } from "../../lib/queue";
import { useUiState } from "../../lib/store-access";
import { body, emptyNote, foldedCards, section as sectionClass, cardColumns } from "../../ui/variants";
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
      <SplitView use="panel" stands={state.phase !== "error" && !queueRefused} list={() => <>
        <TodoPills />
        <div
          className={body()}
          data-part="surface/body"
        >
          {state.phase === "error" || queueRefused ? (
            <SurfaceError subject={t("screens.acquisition.errorTodo")} failure={queueError ?? undefined} />
          ) : (
            <div className={`${sectionClass()} ${cardColumns()}`} data-part="section">
              <Skeletons count={3} shape="card" />
            </div>
          )}
        </div>
      </>} />
    );
  }
  // WHAT THE TAB HOLDS, the one list its badge, its filter's counts and the bar's badge count (`todo-list.ts`).
  const { cards: blocked, outages, holds, lost } = todoList(queue, rights, off);
  // A TRACKER THAT DOES NOT ANSWER IS ONE CARD (ruling A of 2026-12-10), ordered and filtered with the rest;
  // the media its outage holds stay in « En cours », the reason on their card.
  // THE TRIGGER OFF HOLDING DOWNLOADS IS ONE CARD (row 403), as an outage is; its downloads stay in « En cours ».
  // A TORRENT WHOSE FILES LEFT THE DISK while it was owed: its card says it, and nothing is removed for him.
  const filter = todoFilterInForce(state);
  const search = String(state[TODO_SEARCH_KEY] ?? "");
  const isYours = (item: TodoItem) => asksOf(item, rights);
  const total = blocked.length + outages.length + holds.length + lost.length;
  const drawn = orderTodoItems(blocked, outages, filter, todoSortInForce(state), search,
    holds, lost, isYours);
  // THE FOLD UNDER THE LIST HOLDS WHAT IS ASKED FOR, as the list does: its figure is the filter's and the search's.
  const setAside = orderTodo(setAsideCards(queue), filter, todoSortInForce(state), search);
  return (
    <SplitView use="panel" stands={total + setAside.length > 0} list={() => <>
      {/* THE ZONE IS THE TAB'S SIBLING, BEFORE ITS BODY — `NowTab`'s reason. */}
      <TodoPills shown={drawn.length} yours={drawn.filter(isYours).length} />
      <div
        className={body()}
        data-part="surface/body"
      >
        {total === 0 ? (
          <Markup
            className={emptyNote()}
            data-part="empty-state"
            html={emptyNoteMarkup(
              t("screens.acquisition.todoEmptyTitle"),
              t("screens.acquisition.todoEmptyBody"),
            )}
          />
        ) : drawn.length === 0 && filter === "yours" && search === "" ? (
          // NOTHING TO DO IS NOT NOTHING BLOCKED: what the account only reads is said, and where.
          <Markup
            className={emptyNote()}
            data-part="empty-state"
            html={emptyNoteMarkup(
              t("screens.acquisition.todoYoursEmptyTitle"),
              t("screens.acquisition.todoYoursEmptyBody", { count: total }),
            )}
          />
        ) : drawn.length === 0 ? (
          <Markup
            className={emptyNote()}
            data-part="empty-state"
            html={emptyNoteMarkup(t("screens.acquisition.todoFilterEmpty"), "")}
          />
        ) : (
          <IndexedRows index={todoMarks(drawn, todoSortInForce(state), search)} total={drawn.length}>
            <Markup
              tag="section"
              className={`${sectionClass()} ${cardColumns()}`}
              data-part="section"
              html={drawn
                .map((item) => (item.card ? mediumCardMarkup(onSchedule(item.card, nextSearch), todoFeet(item.card, rights))
                  : item.outage ? outageCardMarkup(item.outage, rights)
                  : item.lost ? lostSeedCardMarkup(item.lost, rights) : triggerHoldCardMarkup(item.hold, rights)))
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
                className={`${foldedCards()} ${cardColumns()}`}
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
    </>} />
  );
}
