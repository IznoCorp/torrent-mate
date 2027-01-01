// A person's page: who, how much of it is held, and every title, newest first, films and shows apart.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { useRights } from "../../lib/account";
import type { Schemas } from "../../lib/contract-schemas";
import { dateLabel } from "../../lib/clock";
import { SurfaceError } from "../../ui/state-surfaces";
import { filterPill } from "../../ui/variants";
import { followedKeys } from "./follow-keys";
import type { FollowPorts } from "./follow-acts";
import { useAllPages } from "./pages";
import { ExploreFrame, Filters, ExploreFold, Head, KindTabs, Meter, Note } from "./parts";
import { personQuery, personTitlesQuery, type Section } from "./queries";
import { RuleButton, type RuleOn } from "./rule-button";
import { useSelection } from "./selection";
import { kept, tallied } from "./shape";
import { Ahead, NothingThere, ReadingPosters, SelectionHead, TitleGallery, type Marking } from "./title-list";
import type { Job, Kind, Person } from "./types";
import { changed, type ExploreView } from "./view";

/** What a person's page is given by its route. */
export type PersonProps = {
  id: string;
  view: ExploreView;
  onView: (view: ExploreView) => void;
  follows: readonly Schemas["Follow"][] | undefined;
  ports: FollowPorts;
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
 * The rule a person's page offers: a person is followed as an actor or as a director.
 *
 * @param person The person.
 * @param job The job drawn.
 * @returns What it matches, or null for a job no rule follows.
 */
export function personRule(person: Person, job: Job): RuleOn | null {
  if (job !== "acting" && job !== "directing") return null;
  return { criterion: job === "acting" ? "actor" : "director", value: String(person.id), name: person.name };
}

/**
 * A person's page.
 *
 * @param props See `PersonProps`.
 * @returns The screen.
 */
export function PersonScreen({ id, view, onView, follows, ports }: PersonProps): ReactElement {
  const { t } = useTranslation();
  const rights = useRights();
  const canAsk = rights.holds("acquisition.request");
  const followed = followedKeys(follows, rights);
  const person = useQuery(personQuery(id));
  const job: Job | null = view.job ?? person.data?.defaultJob ?? null;
  const asked = (kind: Kind, section: Section) => personTitlesQuery({ id, kind, job, section });
  const known = person.data !== undefined;
  const movies = useAllPages(asked("movie", "released"), known);
  const head = movies.data?.pages[0];
  // THE TAB OPENS ON FILMS, unless this person has none.
  const kind: Kind = view.tab ?? (head?.kinds.movies === 0 ? "show" : "movie");
  const shows = useAllPages(asked("show", "released"), known && kind === "show");
  const released = kind === "movie" ? movies : shows;
  const first = released.data?.pages[0];
  const sections = first?.sections;
  const upcoming = useAllPages(asked(kind, "upcoming"), known && canAsk && (sections?.upcoming ?? 0) > 0);
  const undated = useAllPages(asked(kind, "undated"), known && canAsk && (sections?.undated ?? 0) > 0);
  const own = useAllPages(asked(kind, "self"), known && view.own === true && (sections?.self ?? 0) > 0);
  const small = useAllPages(asked(kind, "minor"), known && view.small === true && (sections?.minor ?? 0) > 0);
  const itemsOf = (answer: typeof released) => answer.data?.pages.flatMap((page) => page.items) ?? [];
  // WITHOUT THE RIGHT TO ASK, held titles only, whatever was answered.
  const held = (titles: ReturnType<typeof itemsOf>) => (canAsk ? titles : kept(titles, "held", followed));
  const all = held(itemsOf(released));
  const ahead = canAsk ? [...itemsOf(upcoming), ...itemsOf(undated)] : [];
  const drawn = kept(all, view.only ?? "all", followed);
  const selection = useSelection(drawn, followed, ports);
  const marking: Marking = { followed, canAsk, ports };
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
  const rule = personRule(data, job ?? data.defaultJob);
  const jobs = data.jobs.filter((one) => (kind === "movie" ? one.movies : one.shows) > 0);
  const keptFrom = data.keptFrom ?? first?.keptFrom;
  const gender = data.gender ?? "unknown";
  return (
    <ExploreFrame screenKey="person" selecting={selection.selecting} head={(
      <>
        <Head name={data.name} line={personLine(data, job ?? data.defaultJob, t)} picture={data.portrait} shape="person" />
        {canAsk && first?.tally ? <Meter tally={tallied(first.tally, all, followed)} /> : null}
        {rule !== null && rights.holds("acquisition.follow") ? (
          <RuleButton on={rule} label={t(`screens.explore.followPerson.${rule.criterion}.${gender}`)} />
        ) : null}
      </>
    )}>
      <KindTabs kind={kind} movies={first?.kinds.movies ?? head?.kinds.movies} shows={first?.kinds.shows ?? head?.kinds.shows}
        onKind={(next) => { selection.end(); set({ tab: next }); }} />
      {/* THE JOBS ON THEIR OWN ROW: they change which list is read, the filters what is kept of it. */}
      {jobs.length > 1 ? (
        <div className="flex flex-wrap gap-3" data-part="explore/jobs">
          {jobs.map((one) => (
            <button key={one.job} type="button" className={`${filterPill()} min-h-[36px]`} aria-pressed={(job ?? data.defaultJob) === one.job}
              data-part={`explore/job/${one.job}`} onClick={() => set({ job: one.job })}>
              {t(`screens.explore.job.${one.job}`)}
            </button>
          ))}
        </div>
      ) : null}
      {canAsk ? <Filters only={view.only ?? "all"} onOnly={(only) => set({ only })} /> : null}
      {keptFrom ? <Note part="explore/kept">{t("screens.explore.kept", { date: dateLabel(keptFrom) ?? keptFrom })}</Note> : null}
      {first?.possessionUnknown ? <Note part="explore/unknown">{t("screens.explore.possessionUnknown")}</Note> : null}
      <Ahead titles={ahead} total={(sections?.upcoming ?? 0) + (sections?.undated ?? 0)} open={view.ahead === true}
        onToggle={() => set({ ahead: !view.ahead })} marking={marking} />
      {released.isError ? (
        <SurfaceError subject={t("screens.explore.listSubject")} failure={released.error} onRetry={() => void released.refetch()} />
      ) : first === undefined ? <ReadingPosters />
        : drawn.length === 0 ? (
          <NothingThere lead={t(data.jobs.length === 0 ? "screens.explore.none.any"
            : all.length === 0 ? `screens.explore.none.${kind}` : "screens.explore.filtered")}
            said={all.length === 0 ? t("screens.explore.noneSaid") : ""} />
        ) : (
          <>
            <SelectionHead said={t("screens.explore.sorted")} marking={marking} selection={selection} />
            <TitleGallery titles={drawn} marking={marking} selection={selection} role
              question={`person:${id}:${kind}:${job}:${view.only ?? "all"}`} />
          </>
        )}
      {(["own", "small"] as const).map((name) => {
        const section = name === "own" ? own : small;
        const count = (name === "own" ? sections?.self : sections?.minor) ?? 0;
        if (count === 0) return null;
        return (
          <ExploreFold key={name} part={`explore/fold/${name}`} label={t(`screens.explore.fold.${name}.label`)}
            hint={t(`screens.explore.fold.${name}.hint`)} count={count} open={view[name] === true}
            onToggle={() => set({ [name]: !view[name] })}>
            {section.isError ? (
              <SurfaceError subject={t("screens.explore.listSubject")} failure={section.error} onRetry={() => void section.refetch()} />
            ) : section.data === undefined ? <ReadingPosters />
              : <TitleGallery titles={kept(held(itemsOf(section)), view.only ?? "all", followed)} marking={marking} role
                question={`person:${id}:${kind}:${job}:${name}`} />}
          </ExploreFold>
        );
      })}
    </ExploreFrame>
  );
}
