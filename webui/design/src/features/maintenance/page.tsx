// design/src/features/maintenance/page.tsx
// The second migrated PAGE: legacy `viewMaintenance()` (`refonte.html@60530dbd8`) reborn
// as a final component. Markup is TRANSPLANTED, not translated.
//
// Two levels and a panel, the shape the settings already use: the rubrics, a
// rubric's commands, then the command itself in the bottom panel. The panel
// stays in the fragment — it is opened by the document-level delegation reading
// `data-maintact`, never by this component, and the row IS that control: a list
// of facts beside a parallel column of buttons asks which of the two to aim at,
// and the answer is never on screen.
//
// The one decision of this page lives in that panel, not here: a command that
// DELETES opens with « à blanc » on, and it cannot be turned off until the panel
// has NAMED what would be destroyed.
//
// The page itself writes nothing (the quarantine is emptied by `quarantine-act.ts`). It reads `state.phase` (the skeleton
// and error surfaces) and `state.maintTopic` (which rubric is open, `null` for the
// list) — and the delegation is what writes them.
import { useTranslation } from "react-i18next";
import { Reading, SurfaceError } from "../../ui/state-surfaces";
import type { ReactElement } from "react";
import { useDeletionJournal, useMaintenanceActions } from "./queries";
import { backAction, factList, section, sectionHeading } from "../../ui/variants";
import { Icon } from "../../ui/icon";
import { TopicRow } from "../../ui/topic-row";
import { useEngineDrawing } from "../../lib/engine-drawing";
import { guidance } from "../../ui/variants/layout";
import { FactRows, type FactRow } from "../../ui/fact-rows";

// The six RUBRICS, in the order they are listed. One navigates by what one wants
// to DO — never a flat list of commands whose order means nothing — and a
// rubric's command group is its id. Each rubric's name and the sentence under
// it are the interface's words (`screens.maintenance.topics`).
const MAINTENANCE_TOPICS = ["query", "scan", "repair", "clean", "fix", "analyze"];
// The rubric that is no rubric of commands: the owed, the quarantine and the journal, a row where they stand beside.
const OVERVIEW = "overview";
// The risk vocabulary is the FEATURE's, since its panel lives here: the
// page and the panel read one derivation of « what does this command risk »
// rather than a copy each (§13).
import { riskLabel } from "./risks";
import { actionLine, actionWords } from "./compose";
import { JournalList } from "./journal-list";
import { OwedSection } from "./owed";
import { QuarantineSection } from "./quarantine";
import { useRights } from "../../lib/account";
import { mayAnswer, say as sayOffCatalogue } from "./off-catalogue-acts";
import { OFF_CATALOGUE, OffCatalogue, OffCatalogueRow } from "./off-catalogue";
import { bridge } from "../../lib/shell-doors";
import { showBeside } from "../../lib/beside";
import { store, useUiState } from "../../lib/store-access";
import { SplitView } from "../../ui/split-view";
import { CHECKS, Checks, ChecksRow } from "./checks";
import { say as sayChecks } from "./checks-words";

export function MaintenancePage(): ReactElement | null {
  const state = useUiState();
  const { t } = useTranslation();
  const { icons } = useEngineDrawing();
  // FROM THE CACHE (invariant 4).
  const actions = useMaintenanceActions();
  const MAINT_ACTIONS = actions.data ?? [];
  const journal = useDeletionJournal();
  const answering = mayAnswer(useRights());

  // A REFUSED READ IS SAID WHATEVER THE PHASE: nothing served sets the error phase, so a real refusal
  // would otherwise leave the page drawn over nothing. The PAGE is the actions' (the rubric menu); the journal is
  // read by its own section alone, which says its own refusal. Refused AND HOLDING NOTHING: a refused REFETCH keeps
  // the cache's data (`isError` stays true), and that data stays drawn.
  const refused = actions.isError && actions.data === undefined;
  const journalRefused = journal.isError && journal.data === undefined;
  // NOTHING IS COUNTED BEFORE IT IS READ: « 0 → » on six rubrics said an empty catalogue while it was on its way.
  if (state.phase !== "ready" || actions.data === undefined) {
    return state.phase === "error" || refused ? (
      <SurfaceError subject={t("screens.maintenance.errorSubject")} failure={actions.error ?? journal.error ?? undefined} />
    ) : (
      <div className={section()} data-part="section"><Reading count={3} /></div>
    );
  }

  const facts = (rows: FactRow[]) => (
    <ol className={factList()} data-part="flux">
      <FactRows rows={rows} />
    </ol>
  );

  const wayOut = (
    // A RUBRIC IS A SCREEN ONE ENTERS, so it wears the way out every
    // screen of this interface wears (B-361). The row that said « toutes
    // les commandes » took its place: it navigated by writing the rubric
    // away, leaving the entry the reader was standing on untouched, so
    // the system Back gesture went on popping the page. This POPS.
    <button className={backAction()} data-part="screen/back" onClick={() => bridge.back()}>
      <Icon paths={icons.left} />
      {t("screens.maintenance.allCommands")}
    </button>
  );
  const offCatalogue = state.maintTopic === OFF_CATALOGUE && answering;
  const topic = MAINTENANCE_TOPICS.find((entry) => entry === state.maintTopic);
  // One rubric open: its commands, under the way back to all of them where they do not stand beside it.
  const rubric = (beside: boolean) => {
    if (offCatalogue) {
      return (
        <>
          {beside ? null : wayOut}
          <h2 className={sectionHeading()} data-part="heading">{sayOffCatalogue("title")}</h2>
          <div className={guidance()} data-part="guidance">{sayOffCatalogue("guidance")}</div>
          <OffCatalogue />
        </>
      );
    }
    if (state.maintTopic === CHECKS) {
      return (
        <>
          {beside ? null : wayOut}
          <h2 className={sectionHeading()} data-part="heading">{sayChecks("title")}</h2>
          <div className={guidance()} data-part="guidance">{sayChecks("guidance")}</div>
          <Checks />
        </>
      );
    }
    if (!topic) return null;
    const actions = MAINT_ACTIONS.filter((action) => action.group === topic);
    return (
      <>
        {beside ? null : wayOut}
        <h2 className={sectionHeading()} data-part="heading">{t(`screens.maintenance.topics.${topic}.title`)}</h2>
        <div className={guidance()} data-part="guidance">{t(`screens.maintenance.topics.${topic}.explanation`)}</div>
        {facts(
          actions.map((action) => ({
            label: actionWords(action.id).title,
            fact: action.id,
            value: riskLabel(action.risk),
            secondaryLine: actionLine(action),
            state: action.risk === "destructive" ? "danger" : "",
            // The row IS the control — see the note at the top of this file.
            target: { maintact: action.id },
          })),
        )}
      </>
    );
  };

  // WHAT STANDS UNDER THE RUBRICS: their detail by default where the two stand side by side.
  const overview = (
    <>
      <OwedSection />
      <QuarantineSection />

      <h2 className={sectionHeading()} data-part="heading">{t("screens.maintenance.journal")}</h2>
      {journalRefused ? (
        <SurfaceError subject={t("screens.maintenance.errorSubject")} failure={journal.error ?? undefined} />
      ) : (
        <JournalList journal={journal} />
      )}
    </>
  );

  const countIn = (id: string) =>
    MAINT_ACTIONS.filter((action) => action.group === id).length;

  const rubrics = (beside: boolean) => (
    <>
      {beside ? (
        <TopicRow pane current={state.maintTopic === OVERVIEW} title={t("screens.maintenance.overview")}
          value={t("screens.maintenance.arrow")} target={{ "data-maintopic": OVERVIEW }} />
      ) : null}
      {answering ? <OffCatalogueRow pane={beside} current={offCatalogue} /> : null}
      <ChecksRow pane={beside} current={state.maintTopic === CHECKS} />
      {MAINTENANCE_TOPICS.map((entry) => {
        const inside = MAINT_ACTIONS.filter((action) => action.group === entry);
        const destructive = inside.filter(
          (action) => action.risk === "destructive",
        ).length;
        return (
          <TopicRow
            key={entry}
            pane={beside}
            current={entry === topic}
            title={t(`screens.maintenance.topics.${entry}.title`)}
            subtitle={t(`screens.maintenance.topics.${entry}.explanation`)}
            value={<>
              {countIn(entry)}
              {destructive
                ? t(
                    destructive > 1
                      ? "screens.maintenance.deletesMany"
                      : "screens.maintenance.deletesOne",
                    { count: destructive },
                  )
                : ""}
              {t("screens.maintenance.arrow")}
            </>}
            target={{ "data-maintopic": entry }}
          />
        );
      })}
    </>
  );

  return (
    <SplitView
      chooseDefault={() => {
        store.write({ maintTopic: OVERVIEW });
        showBeside();
      }}
      list={(beside) => beside ? rubrics(true) : (
        <>
          {rubrics(false)}
          {overview}
        </>
      )}
      detail={(beside) => rubric(beside) ?? (beside && state.maintTopic === OVERVIEW ? overview : null)}
    />
  );
}
