// A person's page: who, how much of it is held, and every title, films and shows together, newest first.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { useRights } from "../../lib/account";
import type { Schemas } from "../../lib/contract-schemas";
import { dateLabel } from "../../lib/clock";
import { SurfaceError } from "../../ui/state-surfaces";
import { followedKeys } from "./follow-keys";
import { ExploreZone } from "./list-zone";
import { nearestFirst } from "./order";
import { useBothKinds } from "./pages";
import { ExploreFrame, ExploreFold, Head, Meter, Note } from "./parts";
import { personQuery, personTitlesQuery, type Section } from "./queries";
import { kept, tallied, viewed } from "./shape";
import { Ahead, NothingThere, ReadingPosters, TitleList } from "./title-list";
import type { ExploreTitle, Job, Kind, Person } from "./types";
import { changed, type ExploreView } from "./view";

const KINDS: readonly Kind[] = ["movie", "show"];

/** What a person's page is given by its route. */
export type PersonProps = {
  id: string;
  view: ExploreView;
  onView: (view: ExploreView) => void;
  follows: readonly Schemas["Follow"][] | undefined;
};

/**
 * The line under a person's name: the job and the year of birth.
 *
 * @param person The person.
 * @param job The job drawn.
 * @param t The translation function.
 * @returns The line.
 */
export function personLine(person: Person, job: Job, t: ReturnType<typeof useTranslation>["t"]): string {
  const gender = person.gender ?? "unknown";
  const role = t(`screens.explore.role.${job}.${gender}`);
  const born = person.birthDate ? person.birthDate.slice(0, 4) : null;
  return born === null ? role : t(`screens.explore.born.${gender}`, { role, year: born });
}

/**
 * A person's page.
 *
 * @param props See `PersonProps`.
 * @returns The screen.
 */
export function PersonScreen({ id, view, onView, follows }: PersonProps): ReactElement {
  const { t } = useTranslation();
  const rights = useRights();
  const canAsk = rights.holds("acquisition.request");
  const followed = followedKeys(follows, rights);
  const person = useQuery(personQuery(id));
  const job: Job | null = view.job ?? person.data?.defaultJob ?? null;
  const known = person.data !== undefined;
  // BOTH KINDS WHOLE, whatever the filter: it is applied here, at once, and each answer can be counted.
  const asked = (section: Section) => (kind: Kind) => personTitlesQuery({ id, kind, job, section });
  const released = useBothKinds(asked("released"), KINDS, known);
  const counted = (section: Section) => released.firsts.reduce((sum, first) => sum + first.sections[section], 0);
  const upcoming = useBothKinds(asked("upcoming"), KINDS, known && canAsk && counted("upcoming") > 0);
  const undated = useBothKinds(asked("undated"), KINDS, known && canAsk && counted("undated") > 0);
  const own = useBothKinds(asked("self"), KINDS, known && view.own === true && counted("self") > 0);
  const small = useBothKinds(asked("minor"), KINDS, known && view.small === true && counted("minor") > 0);
  // WITHOUT THE RIGHT TO ASK, held titles only, whatever was answered.
  const held = (titles: readonly ExploreTitle[]) => (canAsk ? [...titles] : kept(titles, "held", followed));
  const all = held(released.titles);
  const shownOf = (titles: readonly ExploreTitle[]) => viewed(held(titles), view, followed);
  const keptBy = (one: ExploreView) => viewed(all, one, followed);
  const drawn = keptBy(view);
  // ANOTHER ORDER, OR A SEARCH, IS OF THE WHOLE LIST: drawn over a part of it, its rows would move at every page.
  const isReady = released.isComplete || (released.isRead && view.sort === undefined && !view.q);
  const ahead = canAsk ? viewed([...nearestFirst(upcoming.titles), ...nearestFirst(undated.titles)], { kind: view.kind }, followed) : [];
  const set = (change: Partial<ExploreView>) => onView(changed(view, change));

  if (person.isError) {
    return (
      <ExploreFrame screenKey="person" head={null}>
        <SurfaceError subject={t("screens.explore.personSubject")} failure={person.error} onRetry={() => void person.refetch()} />
      </ExploreFrame>
    );
  }
  const data = person.data;
  if (data === undefined) {
    return <ExploreFrame screenKey="person" head={null}><ReadingPosters /></ExploreFrame>;
  }
  const keptFrom = data.keptFrom ?? released.firsts.find((first) => first.keptFrom)?.keptFrom;
  const question = `person:${id}:${job}:${JSON.stringify({ ...view, ahead: undefined, own: undefined, small: undefined })}`;
  return (
    <ExploreFrame screenKey="person" head={(
      <Head name={data.name} line={personLine(data, job ?? data.defaultJob, t)} picture={data.portrait} shape="person">
        {canAsk && data.totals ? <Meter tally={tallied(data.totals, all, followed)} /> : null}
      </Head>
    )}>
      <ExploreZone count={released.isComplete ? drawn.length : undefined} page={{
        view, onView, whole: true, possession: canAsk, catalogue: false,
        kinds: KINDS.filter((kind) => data.jobs.some((one) => (kind === "movie" ? one.movies : one.shows) > 0)),
        jobs: { offered: data.jobs.map((one) => one.job), opening: data.defaultJob },
        count: released.isComplete ? (one) => keptBy(one).length : undefined,
      }} />
      {keptFrom ? <Note part="explore/kept">{t("screens.explore.kept", { date: dateLabel(keptFrom) ?? keptFrom })}</Note> : null}
      {released.firsts.some((first) => first.possessionUnknown) ? (
        <Note part="explore/unknown">{t("screens.explore.possessionUnknown")}</Note>
      ) : null}
      <Ahead titles={ahead} open={view.ahead === true} onToggle={() => set({ ahead: !view.ahead })} followed={followed} />
      {released.error ? (
        <SurfaceError subject={t("screens.explore.listSubject")} failure={released.error} onRetry={released.retry} />
      ) : !isReady ? <ReadingPosters />
        : drawn.length === 0 ? <NothingThere nothing={all.length === 0} searched={Boolean(view.q)} />
          : <TitleList titles={drawn} followed={followed} role mode={view.mode} question={question} />}
      {(["own", "small"] as const).map((name) => {
        const section = name === "own" ? own : small;
        const count = counted(name === "own" ? "self" : "minor");
        if (count === 0) return null;
        return (
          <ExploreFold key={name} part={`explore/fold/${name}`} label={t(`screens.explore.fold.${name}.label`)}
            hint={t(`screens.explore.fold.${name}.hint`)} count={count} open={view[name] === true}
            onToggle={() => set({ [name]: !view[name] })}>
            {section.error ? (
              <SurfaceError subject={t("screens.explore.listSubject")} failure={section.error} onRetry={section.retry} />
            ) : !section.isComplete ? <ReadingPosters />
              : shownOf(section.titles).length === 0 ? <NothingThere nothing={false} searched={Boolean(view.q)} />
                : <TitleList titles={shownOf(section.titles)} followed={followed} role mode={view.mode} question={`${question}:${name}`} />}
          </ExploreFold>
        );
      })}
    </ExploreFrame>
  );
}
