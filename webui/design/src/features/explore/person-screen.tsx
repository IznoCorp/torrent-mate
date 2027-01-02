// A person's page: who, how much of it is held, and every title, films and shows together, newest first. What is
// to come, the small parts and the appearances as themselves are lists of their own, behind a row and at their own address:
// no figure of a list counts what it does not show.
import type { ReactElement } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { useRights } from "../../lib/account";
import type { Schemas } from "../../lib/contract-schemas";
import { dateLabel } from "../../lib/clock";
import { PageMissed } from "../../ui/page-missed";
import { SurfaceError } from "../../ui/state-surfaces";
import { followedKeys } from "./follow-keys";
import { ExploreZone } from "./list-zone";
import { useAhead, useBothKinds } from "./pages";
import { AheadRow, AsideRow, ExploreFrame, Head, Meter, Note } from "./parts";
import { personQuery, personTitlesQuery, type Section } from "./queries";
import { kept, tallied, viewed } from "./shape";
import { NothingThere, PageUnread, ReadingPosters, TitleList } from "./title-list";
import type { ExploreTitle, Job, Kind, Person } from "./types";
import { changed, type ExploreView, type Part } from "./view";

/** The section each list at the foot is served as. */
const ASIDE: Record<Exclude<Part, "upcoming">, Section> = { own: "self", small: "minor" };
const KINDS: readonly Kind[] = ["movie", "show"];

/** What a person's page is given by its route. */
export type PersonProps = {
  id: string;
  view: ExploreView;
  onView: (view: ExploreView) => void;
  /** Opens another list of the page over this one: « Retour » gives this one back. */
  onOpen: (view: ExploreView) => void;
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
export function PersonScreen({ id, view, onView, onOpen, follows }: PersonProps): ReactElement {
  const { t } = useTranslation();
  const rights = useRights();
  const canAsk = rights.holds("acquisition.request");
  const followed = followedKeys(follows, rights);
  const person = useQuery(personQuery(id));
  const job: Job | null = view.job ?? person.data?.defaultJob ?? null;
  const known = person.data !== undefined;
  // BOTH KINDS WHOLE, whatever the filter: it is applied here, at once, and each answer can be counted.
  const asked = (section: Section) => (kind: Kind) => personTitlesQuery({ id, kind, job, section });
  const { part } = view;
  const main = part === undefined;
  const isAhead = part === "upcoming";
  const read = useBothKinds(asked(part === undefined || isAhead ? "released" : ASIDE[part]), KINDS, known && !isAhead);
  // A ROW'S COUNT IS OF THE KIND IN FORCE, and it opens that kind: the list behind it holds just as many.
  const counted = (section: Section) => read.firsts.reduce((sum, first) =>
    sum + (view.kind === undefined || first.kind === view.kind ? first.sections[section] : 0), 0);
  const holds = (section: Section) => read.firsts.some((first) => first.sections[section] > 0);
  const ahead = useAhead(asked, KINDS, {
    upcoming: known && canAsk && (isAhead || (main && holds("upcoming"))), undated: known && canAsk && (isAhead || (main && holds("undated"))),
  });
  const listed = isAhead ? ahead : read;
  // WITHOUT THE RIGHT TO ASK, held titles only, whatever was answered.
  const all: readonly ExploreTitle[] = canAsk ? listed.titles : kept(listed.titles, "held", followed);
  const keptBy = (one: ExploreView) => viewed(all, one, followed);
  const drawn = keptBy(view);
  // ANOTHER ORDER, OR A SEARCH, IS OF THE WHOLE LIST: drawn over a part of it, its rows would move at every page.
  const isReady = listed.isComplete || (listed.isRead && view.sort === undefined && !view.q);
  // A PAGE FURTHER ON THAT FAILED leaves the titles drawn; a list that needs the whole of itself says it could not be read.
  const isCut = !isAhead && read.isCut && isReady;
  const open = (aside: Part) => onOpen(changed({}, { part: aside, kind: view.kind, job: view.job, mode: view.mode }));

  if (person.isError) {
    return (
      <ExploreFrame screenKey="person" head={null}>
        <PageUnread page="person" subject={t("screens.explore.personSubject")} failure={person.error} onRetry={() => void person.refetch()} />
      </ExploreFrame>
    );
  }
  const data = person.data;
  if (data === undefined) {
    return <ExploreFrame screenKey="person" head={null}><ReadingPosters /></ExploreFrame>;
  }
  const keptFrom = data.keptFrom ?? listed.firsts.find((first) => first.keptFrom)?.keptFrom;
  const question = `person:${id}:${job}:${JSON.stringify(view)}`;
  return (
    <ExploreFrame screenKey="person" head={(
      <Head name={data.name} line={view.part ? t(`screens.explore.aside.${view.part}.label`) : personLine(data, job ?? data.defaultJob, t)} picture={data.portrait} shape="person">
        {canAsk && listed.isComplete ? <Meter tally={tallied(viewed(all, { kind: view.kind }, followed), followed)} /> : null}
      </Head>
    )}>
      <ExploreZone count={listed.isComplete ? drawn.length : undefined} page={{
        view, onView, whole: true, possession: canAsk, ahead: isAhead,
        kinds: KINDS.filter((kind) => data.jobs.some((one) => (kind === "movie" ? one.movies : one.shows) > 0)),
        // A LIST SET ASIDE IS OF THE JOB IT WAS OPENED FROM.
        jobs: main ? { offered: data.jobs.map((one) => one.job), opening: data.defaultJob } : undefined,
        count: listed.isComplete ? (one) => keptBy(one).length : undefined,
      }} />
      {keptFrom ? <Note part="explore/kept">{t("screens.explore.kept", { date: dateLabel(keptFrom) ?? keptFrom })}</Note> : null}
      {listed.firsts.some((first) => first.possessionUnknown) ? (
        <Note part="explore/unknown">{t("screens.explore.possessionUnknown")}</Note>
      ) : null}
      {main && canAsk ? (
        <AheadRow count={counted("upcoming") + counted("undated")} onOpen={() => open("upcoming")}
          nearest={viewed(ahead.titles, { kind: view.kind }, followed)[0]} />
      ) : null}
      {listed.error && !isCut ? (
        <SurfaceError subject={t("screens.explore.listSubject")} failure={listed.error} onRetry={listed.retry} />
      ) : !isReady ? <ReadingPosters />
        // CUT, it never says there is nothing: the rest is not read.
        : drawn.length === 0 ? (isCut ? null : <NothingThere nothing={all.length === 0} searched={Boolean(view.q)} />)
          : <TitleList titles={drawn} followed={followed} role mode={view.mode} question={question} />}
      {isCut ? (
        <PageMissed retry={t("screens.library.retry")} onRetry={read.readOn}>
          <b>{t("screens.library.farLoadError")}</b>
        </PageMissed>
      ) : null}
      {main ? (["own", "small"] as const).map((aside) => (counted(ASIDE[aside]) === 0 ? null : (
        <AsideRow key={aside} part={`explore/aside/${aside}`} label={t(`screens.explore.aside.${aside}.label`)}
          hint={t(`screens.explore.aside.${aside}.hint`)} count={counted(ASIDE[aside])} onOpen={() => open(aside)} />
      ))) : null}
    </ExploreFrame>
  );
}
