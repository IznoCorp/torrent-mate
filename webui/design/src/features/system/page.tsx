// design/src/features/system/page.tsx
// The first migrated PAGE: legacy `viewSystem()` (`refonte.html@60530dbd8`) reborn as a
// final component. Markup is TRANSPLANTED, not translated — every tag, class,
// attribute and inline style below is one the fragment's BLOCK 2 CSS already
// targets, and the two `.crossref` buttons keep the `data-go` / `data-page`
// attributes the document-level delegation reads.
//
// Système answers ONE question: is the machine well? It READS to answer it —
// the services, the schedulers, what holds the pipeline, the passages — and the
// « Le pipeline » section is where what governs ALL media at once is read and,
// as its levers land, set. Its own inputs stay `state.phase` (the skeleton and
// error surfaces) and `state.fault` (the simulated-fault state, which no UI
// control toggles: only the harness drives it, and only through `__go`).
//
// The fact lists are `FactRows`, inside the `<ol class="flux">` this component
// draws. A row that leads somewhere carries the `data-*` attributes its
// descriptor names, which are what the delegated click handlers read.
import { useTranslation } from "react-i18next";
import { Reading, Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { memo, useMemo, type ReactElement } from "react";
import { PipelinePanel } from "./pipeline-panel";
import { RunList } from "./run-list";
import { schedulersDown, servicesDown } from "./fault";
import { useUiState } from "../../lib/store-access";
import {
  useDependencies,
  useDisks,
  useIndexHealth,
  useSchedulers,
  useServices,
  useSystemErrors,
} from "./queries";
import { crossReference, crossReferenceLink, factList, section, sectionHeading } from "../../ui/variants";
import { guidance } from "../../ui/variants/layout";
import { Markup } from "../../ui/markup";
import { FactRows, type FactRow } from "../../ui/fact-rows";
import { QueuedActs } from "../../ui/queued-acts";
import { TopicRow } from "../../ui/topic-row";
import { dependencyRow, diskRow, errorRows, indexRow, schedulerRow, serviceRow, sourceRow } from "./compose";
import { useRecommendationSources } from "../../lib/recommendation-sources";

/**
 * A read's lines, composed once per answer.
 *
 * NOT ON EVERY DRAWING: the page draws again as its reads answer, and composing every line each time held
 * the pull wheel past its reload on a slow processor. When the answer came is a key too, so an answer
 * saying the same facts still says their ages anew.
 *
 * @param read The read: what it holds, when it was answered, and whether its section says a refusal
 *     instead, in which case nothing of what it holds is composed.
 * @param compose How its answer is drawn; the same on every drawing.
 * @param say The translator, another one in another language.
 * @returns The lines, none while there is nothing to compose.
 */
function useLines<Answer>(
  read: { data?: Answer; dataUpdatedAt: number; isError?: boolean },
  compose: (answer: Answer) => FactRow[],
  say: unknown,
): FactRow[] {
  return useMemo(
    () => (read.isError || read.data === undefined ? [] : compose(read.data)),
    [read.isError, read.data, read.dataUpdatedAt, say],
  );
}

/**
 * The machine's page, drawn for what it reads and never because its host drew.
 *
 * MEMOISED: a page that follows its host's draws draws all its sections at each, which on a slow processor
 * is most of what is spent between a pull's answers and its wheel stopping. Whatever it draws, it or its
 * sections subscribe to.
 *
 * @returns The page's content, its skeleton or its failure.
 */
export const SystemPage = memo(function SystemPage(): ReactElement | null {
  const state = useUiState();
  const { t } = useTranslation();
  // FROM THE CACHE (invariant 4). Both fault variants are derived here from
  // what the layer sent (`./fault`): the healthy lists are its answer, and the
  // simulated fault is the interface's own replay of them.
  const services = useServices();
  const SERVICES = services.data ?? [];
  const schedulers = useSchedulers();
  const SCHEDULERS = schedulers.data ?? [];
  const disks = useDisks();
  const index = useIndexHealth();
  const dependencies = useDependencies();
  // THE RECOMMENDATION SOURCES, beside the dependencies: a source that refuses our key is named so (row 916).
  const sources = useRecommendationSources();
  // The errors are an OBJECT, not a list: nothing is drawn of them before they
  // are read, and « aucune » is never said over an unread tally.
  const errors = useSystemErrors();
  const lines = {
    services: useLines(services, (facts) => facts.map(serviceRow), t),
    // The schedulers' section draws what it holds, refused or not.
    schedulers: useLines(
      { data: schedulers.data, dataUpdatedAt: schedulers.dataUpdatedAt },
      (jobs) => jobs.map((job) => schedulerRow(job)),
      t,
    ),
    disks: useLines(disks, (facts) => facts.map(diskRow), t),
    index: useLines(index, (facts) => facts.map(indexRow), t),
    dependencies: useLines(dependencies, (facts) => facts.map(dependencyRow), t),
    sources: useLines(sources, (facts) => facts.map(sourceRow), t),
    errors: useLines(errors, errorRows, t),
  };
  // WHY THE PAGE FAILED is the first of its six reads that a server refused: the surface names one
  // reason, and the readers of the others are no less wrong to say a timeout.
  const failure =
    services.error ?? schedulers.error ?? disks.error ?? index.error ?? dependencies.error ?? errors.error ?? undefined;

  // The two non-ready surfaces, emitted by the fragment exactly as before. The
  // host element is the `div.body` the legacy returned, so what goes here is
  // its CONTENT.
  // EVERY READ REFUSED is the page's failure, and only then: one section that cannot be read says so in its
  // own row while the others stay drawn (R400, `factsOf`). The harness's error phase says it too.
  // A read refused AND HOLDING NOTHING: a refused REFETCH keeps the cache's data (`isError` stays true), and that
  // data stays drawn.
  const allRefused = [services, schedulers, disks, index, dependencies, errors].every(
    (read) => read.isError && read.data === undefined,
  );
  if (state.phase !== "ready" || allRefused) {
    // Each emits ONE root element, and this draws that element itself so no
    // wrapper appears where the legacy had none.
    return state.phase === "error" || allRefused ? (
      <SurfaceError subject={t("screens.system.errorSubject")} failure={failure} />
    ) : (
      <div className={section()} data-part="section"><Skeletons count={3} shape="card" /></div>
    );
  }

  const facts = (rows: FactRow[]) => (
    <ol className={factList()} data-part="flux">
      <FactRows rows={rows} />
    </ol>
  );
  // A SECTION WHOSE OWN READ FAILED SAYS SO, in its place, while the others
  // stay drawn (L24 S2). Defaulting the answer to `[]` drew the heading over
  // nothing: « rien ne se passe » without a reason, which § 8 forbids.
  // AND ONE WHOSE READ IS STILL OUT SAYS THAT: a heading over an empty box read as « there is none ».
  function factsOf(read: { isError: boolean; data?: unknown }, section: string, rows: FactRow[]) {
    if (read.data === undefined && !read.isError) return <Reading />;
    return facts(
      read.isError
        ? [{
            label: t("screens.system.unavailableLabel"),
            tone: "alert",
            value: t("screens.system.unavailable"),
            secondaryLine: t(`screens.system.unavailableLine.${section}`),
          }]
        : rows,
    );
  }

  return (
    <>
      <div className="note" data-part="note">
        <b>{t("screens.system.introLead")}</b>
        {t("screens.system.introRest")}
      </div>
      {state.fault ? (
        <div className="note" data-part="note">
          <b>{t("screens.system.faultLead")}</b>
          {t("screens.system.faultRest")}
        </div>
      ) : null}
      <h2 className={sectionHeading()} data-part="heading">{t("screens.system.services")}</h2>
      {state.fault && services.data ? facts(servicesDown(SERVICES).map(serviceRow)) : factsOf(services, "services", lines.services)}

      <h2 className={sectionHeading()} data-part="heading">{t("screens.system.schedulers")}</h2>
      <div className={guidance()} data-part="guidance">
        <b>{t("screens.system.schedulerLead")}</b>
        {t("screens.system.schedulerRest")}
      </div>
      {schedulers.data === undefined && !schedulers.isError ? <Reading />
        : schedulers.data === undefined ? factsOf(schedulers, "schedulers", [])
          : facts(state.fault ? schedulersDown(SCHEDULERS).map((job) => schedulerRow(job)) : lines.schedulers)}

      <PipelinePanel />

      <QueuedActs heading guidance ended="day" />

      <RunList />

      {/* A SECTION A DOOR LANDS ON is named and takes the focus (`./landing`). */}
      <h2 className={sectionHeading()} data-part="heading" data-section="disks" tabIndex={-1}>{t("screens.system.disks")}</h2>
      {factsOf(disks, "disks", lines.disks)}

      <h2 className={sectionHeading()} data-part="heading">{t("screens.system.index")}</h2>
      {factsOf(index, "index", lines.index)}
      <button className={crossReference()} data-part="cross-reference" data-page="maint">
        {t("screens.system.toMaintenance")}
        <span className={crossReferenceLink()}>{t("screens.system.toMaintenanceLink")}</span>
      </button>

      <h2 className={sectionHeading()} data-part="heading" data-section="dependencies" tabIndex={-1}>
        {t("screens.system.dependencies")}
      </h2>
      {factsOf(dependencies, "dependencies", [...lines.dependencies, ...lines.sources])}

      <h2 className={sectionHeading()} data-part="heading">{t("screens.system.codeErrors")}</h2>
      {factsOf(errors, "errors", lines.errors)}

      <h2 className={sectionHeading()} data-part="heading">{t("screens.system.settings")}</h2>
      <TopicRow
        title={t("screens.system.settings")}
        subtitle={t("screens.system.settingsSubtitle")}
        value={t("screens.system.arrow")}
        target={{ "data-page": "cfg" }}
      />
    </>
  );
});
