// A maintenance command's panel — what a row of the Maintenance page raises.
//
// It lives with Maintenance because that is what makes it change: which
// commands exist, what each risks, and whether it can be run dry. The panel
// that draws it is a `ui/` primitive and knows none of that, so this file
// REGISTERS what produces the descriptor.
//
// A PRODUCER IS NOT A HOOK. It is called from the document-level click
// delegation (`data-maintact`) and from the addressed-panel table on a cold
// load at `?panel=action:<id>`, in a task that cannot await — so it reads the
// query cache synchronously (invariant 10) and never the engine's accessors.
//
// Descriptor is the legacy `openActionMaintenance`'s, transplanted rather than
// translated: same fields, same order, same `data-*` targets.
import i18next from "i18next";
import { registerProducer, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { accountQuery, heldRights } from "../../lib/account";
import { maintenanceActionsQuery } from "./queries";
import { riskLabel, riskPip } from "./risks";
import { saidRisk } from "./rewrites";
import { actionWords } from "./compose";
import { flightOf } from "../../lib/acts-in-flight";
import { runAct } from "./action-verbs";
import { launchedRunQuery, type LaunchedRun } from "./panel-outcome";
import type { MaintenanceAction } from "./types";
import "./panel-run-for-real";
import "./panel-outcome";

/**
 * Finds one maintenance command among those the layer answered.
 *
 * Args:
 *     identifier: The command's id, as the address and the row both spell it.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The command, or null when the layer has not answered or does not carry it.
 */
function actionOf(identifier: string, cache: PanelCache): MaintenanceAction | null {
  const actions = cache.held<MaintenanceAction[]>(maintenanceActionsQuery.queryKey);
  return actions?.find((action) => action.id === identifier) ?? null;
}

/**
 * Builds a maintenance command's descriptor.
 *
 * Args:
 *     identifier: The command's id.
 *     cache: What the query cache holds, read synchronously.
 *
 * Returns:
 *     The descriptor, or null for a command the layer does not carry — which is
 *     what the engine's own producer did by returning early on `!action`.
 */
function maintenancePanel(
  identifier: string,
  cache: PanelCache,
): PanelDescriptor | null {
  const action = actionOf(identifier, cache);
  if (action === null) return null;
  const translate = i18next.t.bind(i18next);
  const deletes = action.risk === "destructive";
  const risk = saidRisk(action);
  const said = risk === "rewrite" ? "rewrite" : "destructive";
  // A DESTRUCTIVE COMMAND IS ALWAYS DRY at this point: the note below is the
  // whole reason, and its real run stands under its trial (`runForReal`). Any
  // other command is run for real by its own button, with a blank run beside it
  // when it has one. The page's `maintBlanc` switch used to decide this, was
  // true and written nowhere, so a writing command could never run for real.
  const dry = deletes;
  // WHY IT CANNOT RUN NOW, said where the button is (NE-DOIT-PAS-7).
  const refused = action.unavailable === null
    ? undefined
    : translate(`screens.maintenance.unavailable.${action.unavailable.code}`);
  // IT SAID A SENTENCE AND SENT NOTHING (B-383). `target: { toast }` drew a message and did
  // nothing else: the operator was told a maintenance command had been launched over a
  // machine in which nothing had been asked. The verb calls `runMaintenanceAction`, and
  // what it says comes from what came back.
  //
  // THE DRY-NESS TRAVELS BESIDE THE IDENTIFIER because it is decided HERE, and a verb that
  // recomputed it would be a second reading of one question, free to disagree with the
  // button the operator actually read.
  // THE ASK IS OUT (`action-verbs.ts`): the button pressed says so, and both wait for its answer.
  const flight = flightOf(runAct(action.id));
  // THE RUN IT ASKED IS NOT OVER: neither run is offered beside it. « Lancer » stayed live while the blank run whose
  // answer decides it was still running.
  const launched = cache.held<LaunchedRun | null>(launchedRunQuery(action.id));
  const underWay = launched?.uid !== undefined && launched.over !== true ? launched : null;
  const runButton = (blank: boolean) => {
    const text = translate(blank ? "panels.maintenance.runDry" : "panels.maintenance.run");
    if (refused !== undefined) return { text, desactive: true, infobulle: refused };
    if (flight !== undefined)
      return { text: flight === (blank ? "dry" : "real") ? translate("panels.maintenance.asked") : text, desactive: true };
    if (underWay !== null)
      return {
        text, desactive: true,
        mention: underWay.dry === blank ? translate("panels.maintenance.underWay") : undefined,
        infobulle: translate("panels.maintenance.underWayHint"),
      };
    return {
      text,
      ton: blank && !deletes ? "plain" : "solid",
      target: { "maintenance-run": action.id, "dry-run": String(blank) },
    };
  };
  const words = actionWords(action.id);
  // RUNNING A COMMAND IS A WRITE (`pipeline.control`): the panel still says what the command is and costs, and offers
  // an account that may not neither a run nor the place where a run's outcome would show.
  const mayRun = heldRights().holds("pipeline.control");
  return {
    address: "action:" + identifier,
    title: words.title,
    // THE COMMAND'S RAW ID IS NOT DRAWN: the title and the description say what it is, and `library-gc` under
    // them is the engine's name for it, not the reader's.
    meta: words.description,
    puce: [riskPip(risk), riskLabel(risk)],
    blocs: [
      {
        type: "faits",
        // The chip closes the identity just above: the box keeps the panel's block gap from it.
        spacedAbove: true,
        lignes: [
          {
            c: translate("panels.maintenance.whatItDoes"),
            v: riskLabel(risk),
            pipValue: riskPip(risk),
          },
          {
            c: translate("panels.maintenance.duration"),
            v: translate(action.long
              ? "panels.maintenance.durationLong"
              : "panels.maintenance.durationImmediate"),
          },
          {
            c: translate("panels.maintenance.dryRun"),
            // WHETHER A TRIAL EXISTS, never whether it is forced: « inactif » beside « Lancer à blanc » read as
            // « no trial here ». A deleting command's trial comes first, any other command's is offered.
            v: translate(action.dryRun
              ? (dry ? "panels.maintenance.dryRunFirst" : "panels.maintenance.dryRunAvailable")
              : "panels.maintenance.dryRunImpossible"),
          },
        ],
      },
      deletes
        ? {
            type: "note",
            text: [
              { e: translate(`panels.maintenance.${said}Emphasis`) },
              translate(`panels.maintenance.${said}Note`),
            ],
          }
        : null,
      refused === undefined ? null : { type: "note", text: [refused] },
      !mayRun ? null : {
        type: "actions",
        actions: [
          // A WRITING COMMAND THAT OFFERS A BLANK RUN OFFERS BOTH, the blank one first.
          // A deleting command offers the blank run only: its real run is the block below.
          ...(action.dryRun ? [runButton(true)] : []),
          ...(deletes && action.dryRun ? [] : [runButton(false)]),
        ],
      },
      // « LANCER POUR DE VRAI » STANDS UNDER WHAT THE TRIAL NAMED, and observes by
      // itself: it opens when a trial settles and closes thirty minutes later.
      deletes && mayRun
        ? { type: "runForReal", action: action.id, title: words.title, unavailable: refused ?? null }
        : null,
      // WHAT THE LAST ASK BECAME, under the buttons that made it (row 536 D19), in a place kept from the opening
      // (`variants.ts`): they do not move when it is said. IT STANDS LAST, below « Lancer pour de
      // vrai »: placed above, it pushed that button off a phone's first screen, and reaching it by scrolling redraws
      // the panel (rule run_for_real, b12: a slept device keeps the button open until it is pressed).
      // UNDER AN OPEN TRIAL the outcome says what became of the run and leaves its output to the block above.
      !mayRun ? null : {
        type: "commandOutcome", action: action.id, writes: action.risk !== "ro",
        underTrial: deletes && refused == null
          && heldRights().holds("library.delete") && !heldRights().forbidden.includes("library.delete"),
      },
    ],
  };
}

// Registered as this module evaluates, with what it needs to have landed and
// with the answer the addressed-panel table asks before opening a panel from an
// address anyone can type. `holds` is NOT `produce` answering: a producer
// answers for anything, which is right inside the application and wrong for a
// typed address — and answering it here is what lets the engine stop reading
// its own fixture to decide.
registerProducer("action", {
  followsEvents: true,
  produce: maintenancePanel,
  needs: () => [maintenanceActionsQuery, accountQuery],
  holds: (identifier, cache) => actionOf(identifier, cache) !== null,
});
