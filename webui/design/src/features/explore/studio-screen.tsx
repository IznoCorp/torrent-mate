// A studio's page, and a network's: the same list, never one name for both. A small catalogue is read whole,
// a large one page by page.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { useRights } from "../../lib/account";
import { dateLabel } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";
import { SurfaceError } from "../../ui/state-surfaces";
import { actionButton } from "../../ui/variants";
import { followedKeys } from "./follow-keys";
import { ExploreZone } from "./list-zone";
import { nearestFirst } from "./order";
import { useBothKinds } from "./pages";
import { ExploreFrame, Head, Meter, Note } from "./parts";
import { studioQuery, studioTitlesQuery, type Section, type StudioOf } from "./queries";
import { kept, tallied, viewed } from "./shape";
import { Ahead, NothingThere, ReadingPosters, TitleList } from "./title-list";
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
  follows: readonly Schemas["Follow"][] | undefined;
};

/**
 * A studio's or a network's page.
 *
 * @param props See `StudioProps`.
 * @returns The screen.
 */
export function StudioScreen({ id, of, view, onView, follows }: StudioProps): ReactElement {
  const { t } = useTranslation();
  const rights = useRights();
  const canAsk = rights.holds("acquisition.request");
  const followed = followedKeys(follows, rights);
  const studio = useQuery(studioQuery(id, of));
  const known = studio.data !== undefined;
  const kinds = kindsOf(of, studio.data);
  const titles = studio.data?.movies === undefined || studio.data.shows === undefined ? Infinity : studio.data.movies + studio.data.shows;
  // ONE YEAR IS SHORT ENOUGH to be read whole, of the largest studio too.
  const whole = titles <= READ_WHOLE || view.year !== undefined;
  // READ PAGE BY PAGE, a kind filtered out is not read on: it would hold the other one back.
  const read = whole || view.kind === undefined || !kinds.includes(view.kind) ? kinds : [view.kind];
  const asked = (section: Section) => (kind: Kind) =>
    studioTitlesQuery({ id, of, kind, section, all: view.all === true, year: view.year ?? null });
  const released = useBothKinds(asked("released"), read, known, whole);
  const upcoming = useBothKinds(asked("upcoming"), kinds, canAsk && known);
  const undated = useBothKinds(asked("undated"), kinds, canAsk && known);
  const all = canAsk ? released.titles : kept(released.titles, "held", followed);
  // WHAT ONLY A WHOLE LIST CAN ANSWER is left aside where it is not one: an address kept from a smaller reading.
  const asks: ExploreView = whole ? view : { ...view, sort: undefined, q: undefined };
  const keptBy = (one: ExploreView) => viewed(all, one, followed);
  const drawn = keptBy(asks);
  const isReady = released.isComplete || (released.isRead && asks.sort === undefined && !asks.q);
  const ahead = canAsk ? viewed([...nearestFirst(upcoming.titles), ...nearestFirst(undated.titles)], { kind: view.kind }, followed) : [];
  const isCut = released.firsts.some((first) => !first.complete);
  // A COUNT IS SAID WHERE IT IS KNOWN: a list still read by pages has the server's, unless it is narrowed here.
  const count = released.isComplete ? drawn.length : !whole && released.isRead && canAsk && !view.only ? released.total : undefined;
  const set = (change: Partial<ExploreView>) => onView(changed(view, change));

  if (studio.isError) {
    return (
      <ExploreFrame screenKey="studio" head={null}>
        <SurfaceError subject={t(`screens.explore.${of}Subject`)} failure={studio.error} onRetry={() => void studio.refetch()} />
      </ExploreFrame>
    );
  }
  const data = studio.data;
  if (data === undefined) return <ExploreFrame screenKey="studio" head={null}><ReadingPosters /></ExploreFrame>;
  const line = [t(`screens.explore.${of}`), data.country, data.parent?.name].filter(Boolean).join(" · ");
  const keptFrom = data.keptFrom ?? released.firsts.find((first) => first.keptFrom)?.keptFrom;
  return (
    <ExploreFrame screenKey="studio" head={(
      <Head name={data.name} line={line} picture={data.logo} shape="studio">
        {/* A LIST READ BY PAGES HAS NO FIGURES YET: they would count what is not listed. */}
        {canAsk && whole && released.isComplete ? <Meter tally={tallied(viewed(all, { kind: view.kind }, followed), followed)} /> : null}
      </Head>
    )}>
      <ExploreZone count={count} page={{
        view: asks, onView, whole, kinds, possession: canAsk, catalogue: canAsk,
        count: whole && released.isComplete ? (one) => keptBy(one).length : undefined,
      }} />
      {keptFrom ? <Note part="explore/kept">{t("screens.explore.kept", { date: dateLabel(keptFrom) ?? keptFrom })}</Note> : null}
      {released.firsts.some((first) => first.possessionUnknown) ? (
        <Note part="explore/unknown">{t("screens.explore.possessionUnknown")}</Note>
      ) : null}
      {isCut && view.only === "held" ? <Note part="explore/incomplete">{t("screens.explore.incomplete")}</Note> : null}
      <Ahead titles={ahead} open={view.ahead === true} onToggle={() => set({ ahead: !view.ahead })} followed={followed} />
      {released.error ? (
        <SurfaceError subject={t("screens.explore.listSubject")} failure={released.error} onRetry={released.retry} />
      ) : !isReady ? <ReadingPosters />
        : drawn.length === 0 && released.isComplete ? <NothingThere nothing={all.length === 0} searched={Boolean(asks.q)} />
          : (
            <>
              <TitleList titles={drawn} followed={followed} role={false} mode={view.mode}
                question={`studio:${of}:${id}:${JSON.stringify({ ...asks, ahead: undefined })}`} />
              {!whole && !released.isComplete ? (
                <button type="button" className={`${actionButton({ kind: "cardFoot", size: "footer" })} min-h-[44px]`} data-part="explore/more"
                  disabled={released.isReadingMore} onClick={released.readMore}>
                  {t("screens.explore.more")}
                </button>
              ) : null}
            </>
          )}
    </ExploreFrame>
  );
}
