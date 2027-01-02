// A studio's page, and a network's: the same list, never one name for both. A small catalogue is read whole,
// a large one page by page.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { useRights } from "../../lib/account";
import { dateLabel } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";
import { PageMissed } from "../../ui/page-missed";
import { SurfaceError } from "../../ui/state-surfaces";
import { actionButton } from "../../ui/variants";
import { followedKeys } from "./follow-keys";
import { ExploreZone } from "./list-zone";
import { useAhead, useBothKinds } from "./pages";
import { AheadRow, ExploreFrame, Head, Meter, Note } from "./parts";
import { studioQuery, studioTitlesQuery, type Section, type StudioOf } from "./queries";
import { kept, tallied, viewed } from "./shape";
import { NothingThere, NothingYet, PageUnread, ReadingPosters, TitleList } from "./title-list";
import type { Kind, Studio } from "./types";
import { changed, type ExploreView } from "./view";

/** The most titles read whole: what is read can be searched, counted and ordered here. */
const READ_WHOLE = 200;

/**
 * The kinds a studio has titles of: a network airs shows alone.
 *
 * @param of Which it is.
 * @param studio Its head, once read.
 * @returns The kinds; both where its counts are not served.
 */
function kindsOf(of: StudioOf, studio: Studio | undefined): readonly Kind[] {
  if (of === "network") return ["show"];
  const kinds = (["movie", "show"] as const).filter((kind) => (kind === "movie" ? studio?.movies : studio?.shows) !== 0);
  return kinds.length === 0 ? ["movie"] : kinds;
}

/** What a studio's page is given by its route. */
export type StudioProps = {
  id: string;
  of: StudioOf;
  view: ExploreView;
  onView: (view: ExploreView) => void;
  /** Opens another list of the page over this one: « Retour » gives this one back. */
  onOpen: (view: ExploreView) => void;
  follows: readonly Schemas["Follow"][] | undefined;
};

/**
 * A studio's or a network's page.
 *
 * @param props See `StudioProps`.
 * @returns The screen.
 */
export function StudioScreen({ id, of, view, onView, onOpen, follows }: StudioProps): ReactElement {
  const { t } = useTranslation();
  const rights = useRights();
  const canAsk = rights.holds("acquisition.request");
  const followed = followedKeys(follows, rights);
  const studio = useQuery(studioQuery(id, of));
  const known = studio.data !== undefined;
  const kinds = kindsOf(of, studio.data);
  const titles = studio.data?.movies === undefined || studio.data.shows === undefined ? Infinity : studio.data.movies + studio.data.shows;
  const isAhead = view.part === "upcoming";
  // ONE YEAR IS SHORT ENOUGH to be read whole, of the largest studio too, and so is what is to come.
  const whole = titles <= READ_WHOLE || view.year !== undefined || isAhead;
  // READ PAGE BY PAGE, a kind filtered out is not read on: it would hold the other one back.
  const drawnKinds = whole || view.kind === undefined || !kinds.includes(view.kind) ? kinds : [view.kind];
  const asked = (section: Section) => (kind: Kind) =>
    studioTitlesQuery({ id, of, kind, section, all: view.all === true, year: view.year ?? null });
  const read = useBothKinds(asked("released"), drawnKinds, known && !isAhead, whole);
  // NO YEAR ON WHAT IS TO COME: an undated title has none, and the years offered stop at today's.
  const askedAhead = (section: Section) => (kind: Kind) =>
    studioTitlesQuery({ id, of, kind, section, all: view.all === true, year: null });
  const ahead = useAhead(askedAhead, kinds, { upcoming: known && canAsk, undated: known && canAsk });
  // THE RELEASED LIST'S TOTAL HOLDS NOTHING TO COME: the server asks the catalogue for what is dated up to today.
  const released = isAhead
    ? { ...ahead, total: 0, isReadingMore: false, readMore: () => undefined, isCut: false, readOn: () => undefined }
    : read;
  const all = canAsk ? released.titles : kept(released.titles, "held", followed);
  // WHAT ONLY A WHOLE LIST CAN ANSWER is left aside where it is not one: an address kept from a smaller reading.
  const narrowed: ExploreView = isAhead ? { ...view, year: undefined } : view;
  const asks: ExploreView = whole ? narrowed : { ...narrowed, sort: undefined, q: undefined };
  const keptBy = (one: ExploreView) => viewed(all, one, followed);
  const drawn = keptBy(asks);
  // THE ROW OVER THE LIST IS KNOWN BEFORE THE LIST IS DRAWN, or it would push it down.
  const isRowKnown = isAhead || !canAsk || ahead.isComplete || ahead.error !== null;
  const isReady = isRowKnown && (released.isComplete || (released.isRead && asks.sort === undefined && !asks.q));
  const toCome = viewed(ahead.titles, { kind: view.kind }, followed);
  // A PAGE FURTHER ON THAT FAILED leaves the titles drawn; a list that needs the whole of itself says it could not be read.
  const isMissed = released.isCut && isReady;
  const isCut = released.firsts.some((first) => !first.complete);
  // A COUNT IS SAID WHERE IT IS KNOWN: a list still read by pages has the server's, unless it is narrowed here.
  const count = released.isComplete ? drawn.length : !whole && released.isRead && canAsk && !view.only ? released.total : undefined;

  if (studio.isError) {
    return (
      <ExploreFrame screenKey="studio" head={null}>
        <PageUnread page={of} subject={t(`screens.explore.${of}Subject`)} failure={studio.error} onRetry={() => void studio.refetch()} />
      </ExploreFrame>
    );
  }
  const data = studio.data;
  if (data === undefined) return <ExploreFrame screenKey="studio" head={null}><ReadingPosters /></ExploreFrame>;
  const line = isAhead ? t("screens.explore.aside.upcoming.label") : [t(`screens.explore.${of}`), data.country, data.parent?.name].filter(Boolean).join(" · ");
  const keptFrom = data.keptFrom ?? released.firsts.find((first) => first.keptFrom)?.keptFrom;
  return (
    <ExploreFrame screenKey="studio" head={(
      <Head name={data.name} line={line} picture={data.logo} shape="studio">
        {/* A LIST READ BY PAGES HAS NO FIGURES YET: they would count what is not listed. */}
        {canAsk && whole && released.isComplete ? <Meter tally={tallied(viewed(all, { kind: view.kind }, followed), followed)} /> : null}
      </Head>
    )}>
      <ExploreZone count={count} page={{
        view: asks, onView, whole, kinds, possession: canAsk, years: canAsk && !isAhead, width: canAsk && !isAhead, ahead: isAhead,
        count: whole && released.isComplete ? (one) => keptBy(one).length : undefined,
      }} />
      {keptFrom ? <Note part="explore/kept">{t("screens.explore.kept", { date: dateLabel(keptFrom) ?? keptFrom })}</Note> : null}
      {released.firsts.some((first) => first.possessionUnknown) ? (
        <Note part="explore/unknown">{t("screens.explore.possessionUnknown")}</Note>
      ) : null}
      {isCut && view.only === "held" ? <Note part="explore/incomplete">{t("screens.explore.incomplete")}</Note> : null}
      {/* WITH THE LIST, in one drawing: before it, the row would push the places being read. */}
      {isAhead || !(isReady || released.error) ? null : canAsk && ahead.error !== null ? (
        // HALF READ, it has no count to say: it says it could not be read, never nothing.
        <SurfaceError subject={t("screens.explore.aheadSubject")} failure={ahead.error} onRetry={ahead.retry} />
      ) : (
        <AheadRow count={toCome.length} nearest={toCome[0]}
          onOpen={() => onOpen(changed({}, { part: "upcoming", kind: view.kind, mode: view.mode }))} />
      )}
      {released.error && !isMissed ? (
        <SurfaceError subject={t("screens.explore.listSubject")} failure={released.error} onRetry={released.retry} />
      ) : !isReady ? <ReadingPosters />
        : drawn.length === 0 && released.isComplete ? <NothingThere nothing={all.length === 0} searched={Boolean(asks.q)} />
          : (
            <>
              {drawn.length === 0 ? <NothingYet /> : (
                <TitleList titles={drawn} followed={followed} role={false} mode={view.mode}
                  question={`studio:${of}:${id}:${JSON.stringify(asks)}`} />
              )}
              {isMissed ? (
                <PageMissed retry={t("screens.library.retry")} onRetry={released.readOn}>
                  <b>{t("screens.library.farLoadError")}</b>
                </PageMissed>
              ) : !whole && !released.isComplete ? (
                <button type="button" className={`${actionButton({ kind: "cardFoot", size: "footer" })} min-h-[44px]`} data-part="explore/more" data-read-on=""
                  disabled={released.isReadingMore} onClick={released.readMore}>
                  {t("screens.explore.more")}
                </button>
              ) : null}
            </>
          )}
    </ExploreFrame>
  );
}
