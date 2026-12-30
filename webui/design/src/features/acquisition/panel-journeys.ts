// THE LIST OF A SHOW'S JOURNEYS UNDER WAY: one line a season, or an episode asked alone.
//
// IT DRAWS NO JOURNEY: a line says where its own stands, in the words its card says in « En cours », and opens it whole.
// Each opens OVER this list, whose entry is kept: « Retour » comes back to it.
//
// IT LIVES: a read an event made stale draws it again (`followsEvents`), so a season that is done leaves it.
import i18next from "i18next";
import { isBlock, ladderIdOf } from "../../lib/arrival-slots";
import type { QueueCard } from "../../lib/engine-queue";
import { mediaSheetQuery } from "../../lib/media-sheet";
import { mediumOfSubject } from "../../lib/medium-address";
import { currentQueueQuery, type AcquisitionQueue } from "../../lib/queue";
import { registerProducer, type Action, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { cardStanding, onSchedule } from "./card-markup";
import { titleTarget, type Follow, type MediumTarget } from "./follow-facts";
import { JOURNEYS, journeyItem, journeysOf } from "./journeys";
import { targetOfSubject } from "./medium-address";
import { acquisitionStatusQuery, followsQuery, type AcquisitionStatus } from "./queries";

/**
 * The medium a list is of: by its identity, or by its title where no card of it carries one.
 *
 * @param subject What the panel was asked about.
 * @param cache What the query cache holds.
 * @returns The target, or null where nothing held says the medium.
 */
function targetOf(subject: string, cache: PanelCache): MediumTarget | null {
  return mediumOfSubject(subject) === null
    ? titleTarget(subject)
    : targetOfSubject(subject, cache.held<Follow[]>(followsQuery().queryKey), cache);
}

/**
 * One journey's line: what it is of, where it stands, and what stops it.
 *
 * @param card The journey's card.
 * @param nextSearch The scheduler's next fire, null when none is scheduled.
 * @returns The act that opens it.
 */
function journeyLine(card: QueueCard, nextSearch: string | null | undefined): Action {
  const { state, figure, sentence } = cardStanding(onSchedule(card, nextSearch));
  // A STOPPED ONE SAYS SO FIRST: it is the one that waits for him. A closed one says « clos », which is no stop.
  const stopped = card.closure == null && isBlock(card);
  const said = state === null ? null : stopped ? i18next.t("panels.journeys.stopped", { state }) : state;
  return {
    text: journeyItem(card),
    mention: figure,
    detail: [said, sentence].filter(Boolean).join(" — ") || undefined,
    target: { journey: ladderIdOf(card) ?? "" },
  };
}

/**
 * Builds the list.
 *
 * @param subject What the panel was asked about.
 * @param cache What the query cache holds.
 * @returns The descriptor, or null while its reads have not landed.
 */
function journeysPanel(subject: string, cache: PanelCache): PanelDescriptor | null {
  const queue = cache.held<AcquisitionQueue>(currentQueueQuery().queryKey);
  const target = targetOf(subject, cache);
  if (queue === undefined || target === null) return null;
  const { cards: underWay, settled = [] } = journeysOf(queue, target, target.own);
  const cards = [...underWay, ...settled];
  const nextSearch = cache.held<AcquisitionStatus>(acquisitionStatusQuery.queryKey)?.nextSearch;
  return {
    address: `${JOURNEYS}:${subject}`,
    title: target.title,
    meta: i18next.t("panels.journeys.meta"),
    blocs: [
      // THE LAST ONE DONE LEAVES AN OPEN LIST EMPTY: it says so, rather than closing under the reader.
      cards.length === 0 ? { type: "note", text: i18next.t("panels.journeys.none") }
        : { type: "actions", actions: cards.map((card) => journeyLine(card, nextSearch)) },
    ],
  };
}

registerProducer(JOURNEYS, {
  followsEvents: true,
  produce: journeysPanel,
  // AND THE SHEET, which says the medium's title where no list held does (a reload).
  needs: (subject) => {
    const named = mediumOfSubject(subject);
    return [followsQuery(), currentQueueQuery(), acquisitionStatusQuery,
      ...(named === null ? [] : [mediaSheetQuery(named.provider, named.id, named.kind)])];
  },
  holds: (subject, cache) => targetOfSubject(subject, undefined, cache) !== null,
  // THE JOURNEYS IT LISTS: its medium stays known by its sheet after they are hidden.
  names: (subject, cache) => {
    const queue = cache.held<AcquisitionQueue>(currentQueueQuery().queryKey);
    const target = targetOf(subject, cache);
    return queue !== undefined && target !== null && journeysOf(queue, target, target.own).cards.length > 0 ? subject : null;
  },
});
