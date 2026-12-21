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
import { actionWords } from "./compose";
import type { MaintenanceAction } from "./types";
import { store } from "../../lib/store-access";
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
  // A DESTRUCTIVE COMMAND IS ALWAYS DRY at this point, whatever the page's
  // switch says: the note below is the whole reason, and the engine read it
  // the same way. The switch is ephemeral interface state and is read from the
  // store, which is where invariant 4 puts it.
  const dry = deletes ? true : Boolean(store.read().state.maintBlanc);
  // WHY IT CANNOT RUN NOW, said where the button is (NE-DOIT-PAS-7).
  const refused = action.unavailable === null
    ? undefined
    : translate(`screens.maintenance.unavailable.${action.unavailable.code}`);
  const words = actionWords(action.id);
  return {
    address: "action:" + identifier,
    title: words.title,
    identifier: action.id,
    meta: words.description,
    puce: [riskPip(action.risk), riskLabel(action.risk)],
    blocs: [
      {
        type: "faits",
        // The chip closes the identity just above: the box keeps the panel's block gap from it.
        spacedAbove: true,
        lignes: [
          {
            c: translate("panels.maintenance.whatItDoes"),
            v: riskLabel(action.risk),
            pipValue: riskPip(action.risk),
          },
          {
            c: translate("panels.maintenance.duration"),
            v: translate(action.long
              ? "panels.maintenance.durationLong"
              : "panels.maintenance.durationImmediate"),
          },
          {
            c: translate("panels.maintenance.dryRun"),
            v: translate(action.dryRun
              ? (dry ? "states.active" : "states.inactive")
              : "panels.maintenance.dryRunImpossible"),
          },
        ],
      },
      deletes
        ? {
            type: "note",
            text: [
              { e: translate("panels.maintenance.destructiveEmphasis") },
              translate("panels.maintenance.destructiveNote"),
            ],
          }
        : null,
      refused === undefined ? null : { type: "note", text: [refused] },
      // RUNNING A COMMAND IS A WRITE (`pipeline.control`): the panel still says
      // what the command is and costs, and offers no run to an account that may not.
      !heldRights().holds("pipeline.control") ? null : {
        type: "actions",
        actions: [
          refused !== undefined ? {
            text: translate(action.dryRun ? "panels.maintenance.runDry" : "panels.maintenance.run"),
            desactive: true,
            infobulle: refused,
          } : {
            text: translate(action.dryRun
              ? "panels.maintenance.runDry"
              : "panels.maintenance.run"),
            ton: "solid",
            // IT SAID A SENTENCE AND SENT NOTHING (B-383). `target: { toast }`
            // draws a message and does nothing else: the operator was told a
            // maintenance command had been launched over a machine in which
            // nothing had been asked. The verb calls `runMaintenanceAction`,
            // and what it says comes from what came back.
            //
            // THE DRY-NESS TRAVELS BESIDE THE IDENTIFIER because it is decided
            // HERE — a destructive command is always blank whatever the page's
            // switch says — and a verb that recomputed it would be a second
            // reading of one question, free to disagree with the button the
            // operator actually read.
            target: {
              "maintenance-run": action.id,
              // A COMMAND THAT OFFERS NO BLANK RUN CANNOT BE RUN BLANK, and
              // `dry` alone said otherwise: it is the page's switch, read for
              // every command, while the fact row above already answers
              // « impossible » for one whose `blanc` is false. Sending the
              // switch's value there would have asked the backend for a blank
              // run of a command that has none — the button says « Lancer »
              // and the ask would have said the opposite.
              "dry-run": String(action.dryRun && dry),
            },
          },
        ],
      },
      // « LANCER POUR DE VRAI » STANDS UNDER WHAT THE TRIAL NAMED, and observes by
      // itself: it opens when a trial settles and closes thirty minutes later.
      deletes && heldRights().holds("pipeline.control")
        ? { type: "runForReal", action: action.id, title: words.title, unavailable: refused ?? null }
        : null,
      // WHAT THE LAST ASK BECAME, under the buttons that made it (row 536 D19). IT STANDS LAST, below « Lancer pour de
      // vrai »: placed above, it pushed that button off a phone's first screen, and reaching it by scrolling redraws
      // the panel (rule run_for_real, b12: a slept device keeps the button open until it is pressed).
      { type: "commandOutcome", action: action.id },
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
  produce: maintenancePanel,
  needs: [maintenanceActionsQuery, accountQuery],
  holds: (identifier, cache) => actionOf(identifier, cache) !== null,
});
