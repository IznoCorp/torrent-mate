// A maintenance command's own verb — « Lancer » and « Lancer à blanc » (B-383).
//
// IT SAID A SENTENCE AND SENT NOTHING. The command panel's action carried
// `target: { toast: … }`, which draws an attribute the dying engine answers by
// showing a sentence and doing nothing else: the operator was told a command had
// been launched over a machine in which nothing had been asked. « Said, not
// done » is NE-DOIT-PAS-1.
//
// THE OPERATION ALREADY EXISTED. `runMaintenanceAction` is declared, its handler
// is written and it moves the layer's own pipeline state; nothing had ever
// called it. That is the whole defect, and it is why this file adds a verb
// rather than a contract.
//
// A BLANK RUN CHANGES NOTHING, AND THAT IS THE POINT. The layer answers a dry
// run with the pipeline state it already had, because « à blanc » means exactly
// that — so what proves this verb is not a state that moved but a call that
// LEFT, beside a state that did not. Both are read by the rule; neither is the
// sentence.
//
// A FILE OF ITS OWN beside the producer, never a growth of `panel-action.ts`: a
// verb is behaviour and a producer is a function from the cache to a descriptor.
import i18next from "i18next";
import type { QueryClient } from "@tanstack/react-query";
import { HELD, send } from "../../lib/query-client";
import { registerVerb } from "../../lib/verbs";
import { IN_FLIGHT, fly } from "../../lib/acts-in-flight";
import { dialog, panel, toast } from "../../lib/shell-doors";
import { refusalWords } from "../../lib/refusal";
import { watchCommand } from "./command-end";
import { actionWords } from "./compose";
import { askingRealQuery, launchedRunQuery, type LaunchedRun } from "./panel-outcome";
import { maintenanceActionsQuery } from "./queries";
import type { MaintenanceAction } from "./types";
import { LOCKS_KEY, PIPELINE_KEY } from "../../lib/query-keys";

/**
 * The name a command's ask flies under (`lib/acts-in-flight.ts`).
 *
 * A SECOND PRESS WHILE THE FIRST IS OUT is the same intention made again — answered by the button's own busy
 * words, never with a refusal, which would say « occupé » to a legitimate act (NE-DOIT-PAS-3).
 *
 * @param identifier The command.
 * @returns The act's name; its variant is `dry` or `real`.
 */
export function runAct(identifier: string): string {
  return `maintenance-run:${identifier}`;
}

/**
 * Runs one maintenance command, for real or blank.
 *
 * AN ASK IS ONLY EVER QUEUED. The server starts nothing in the request, so a
 * run and a blank run both say they wait in the queue — never that they started
 * or finished.
 *
 * ONLY A BLANK RUN MAY WAIT FOR THE NETWORK (`send` answers `HELD`). A real run
 * leaves on the press that asked it or not at all: kept, it would delete hours
 * later, on a confirmation and a trial nobody is looking at any more. The table
 * says so (`lib/write-holding.ts`, `runMaintenanceAction`), not this call.
 *
 * Args:
 *     client: The cache the maintenance surfaces read.
 *     identifier: The command, by the id its row and its address both spell.
 *     dry: Whether it is the blank run — decided by the panel, which is where
 *         the switch and the destructive rule are both read, and carried here
 *         rather than recomputed: two readings of one question drift.
 *
 * Returns:
 *     The identifier of the run the ask queued, or null when none was named (a blank run held for the network).
 *
 * Raises:
 *     The refusal, as the server answered it, or the network's own error when no
 *     server answered a real run: where it is said is the caller's.
 */
export async function sendRun(
  client: QueryClient,
  identifier: string,
  dry: boolean,
): Promise<string | null> {
  const say = (key: string) => i18next.t(`verbs.maintenance.${key}`);
  let answered: { uid: string | null } | typeof HELD | undefined;
  // SAID FROM THE TAP: the blank run's outcome must not stand over a real run on its way.
  if (!dry) client.setQueryData(askingRealQuery(identifier), true);
  try {
    answered = await send<{ uid: string | null }>(
      "POST",
      `/api/v1/maintenance/actions/${encodeURIComponent(identifier)}/run`,
      { dryRun: dry },
    );
  } catch (failure) {
    // A REAL RUN THAT GOT NO ANSWER may have started all the same: what shows the pipeline is marked
    // stale, so the next answer says what runs. Marked, not asked now — the network is down.
    if (!dry && typeof (failure as { status?: unknown } | null)?.status !== "number") {
      for (const queryKey of [PIPELINE_KEY, LOCKS_KEY]) {
        await client.invalidateQueries({ queryKey, refetchType: "none" });
      }
    }
    client.setQueryData(askingRealQuery(identifier), false);
    throw failure;
  }
  if (answered === HELD) {
    toast?.show({ message: say("dryHeld") });
    return null;
  }
  // THE RUN THE SERVER NAMED IS KEPT under the command, so the panel follows it and says how it ended (row 536 D19).
  const uid = answered?.uid ?? null;
  if (uid !== null) client.setQueryData(launchedRunQuery(identifier), { uid, dry } satisfies LaunchedRun);
  // ONLY AFTER THE RUN NAMED IS KEPT, so the old outcome never shows between the two.
  if (!dry) client.setQueryData(askingRealQuery(identifier), false);
  toast?.show({ message: say(dry ? "dryQueued" : "queued") });
  // ITS END IS SAID WHEREVER ITS READER IS, the page loaded again meanwhile or not.
  if (uid !== null) watchCommand(uid, identifier, dry);
  // THE PIPELINE IS RE-READ, because that is where a real run becomes
  // visible: Système draws the pipeline's own state, and an answer nobody
  // invalidates leaves it showing the machine as it was before the command.
  // A BLANK RUN RE-READS IT TOO — it moved nothing, and proving that on the
  // surface is worth exactly as much as proving the other. AND THE LOCKS: a
  // real run takes the pipeline's lock, and Système's « Verrou du pipeline »
  // read before the command went on saying « Libre » over it.
  await client.refetchQueries({ queryKey: PIPELINE_KEY });
  await client.refetchQueries({ queryKey: LOCKS_KEY });
  panel?.redraw();
  return uid;
}

/**
 * Asks one check of the verification alone: a blank run, which may wait for the network.
 *
 * @param check The check.
 * @returns The run the ask was answered with, or `held` when it waits for the network.
 * @throws The refusal, as the server answered it.
 */
export async function sendCheck(check: string): Promise<{ uid: string | null } | "held"> {
  const answered = await send<{ uid: string | null }>(
    "POST", "/api/v1/maintenance/actions/library-validate/run", { dryRun: true, check },
  );
  return answered === HELD ? "held" : { uid: answered?.uid ?? null };
}

/**
 * The words for an ask that failed.
 *
 * A NETWORK THAT DID NOT ANSWER IS AN ERROR, a server's refusal a parsed body.
 * The first says nothing is known to have started and nothing will be sent later.
 *
 * Args:
 *     failure: What `sendRun` raised.
 *
 * Returns:
 *     The sentence.
 */
export function runFailureWords(failure: unknown): string {
  return failure instanceof Error
    ? i18next.t("verbs.maintenance.unsent")
    : refusalWords(failure, "verbs.maintenance.refused");
}

/**
 * The verb's press: one ask at a time for a command, its refusal said in passing.
 *
 * Args:
 *     client: The cache the maintenance surfaces read.
 *     identifier: The command.
 *     dry: Whether it is the blank run.
 */
async function runAction(client: QueryClient, identifier: string, dry: boolean): Promise<void> {
  const flown = fly(runAct(identifier), dry ? "dry" : "real", async () => {
    try {
      await sendRun(client, identifier, dry);
    } catch (failure) {
      // THE SERVER'S REASON WHEN IT GIVES ONE — a duplicate, a trial owed — in the
      // interface's words; the command's own sentence when it gives none.
      toast?.show({ message: runFailureWords(failure) });
    }
  });
  // THE PANEL IS DRAWN AGAIN AT THE TAP AND AT THE ANSWER: its buttons read the flight (`panel-action.ts`).
  panel?.redraw();
  if ((await flown) !== IN_FLIGHT) panel?.redraw();
}

/**
 * Asks before a command that writes is run for real, naming the command and what it does.
 *
 * ONE TAP RAN IT (dev, 2026-12-26). Only a command known to change nothing leaves at the tap: one the catalogue does
 * not hold is asked about too.
 *
 * Args:
 *     client: The cache the maintenance surfaces read.
 *     identifier: The command.
 *     run: Sends the run, once confirmed.
 */
function confirmWrite(client: QueryClient, identifier: string, run: () => void): void {
  const risk = client.getQueryData<MaintenanceAction[]>(maintenanceActionsQuery.queryKey)
    ?.find((action) => action.id === identifier)?.risk;
  if (risk === "ro") return run();
  const say = (key: string, facts?: Record<string, string>) => i18next.t(`panels.maintenance.write.${key}`, facts);
  const words = actionWords(identifier);
  dialog?.open({
    heading: say("heading", { title: words.title }),
    body: [
      ...(words.description === "" ? [] : [{ type: "paragraph" as const, runs: [{ text: words.description }] }]),
      { type: "warning", strong: say(risk === "destructive" ? "deletes" : "writes"), text: say("rest") },
    ],
    actions: [
      { text: i18next.t("panels.maintenance.runForReal"), tone: risk === "destructive" ? "danger" : "primary", run },
      { text: say("cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/**
 * Declares the maintenance commands' verbs to the tap registry.
 *
 * Args:
 *     client: The cache the maintenance surfaces read.
 */
export function installMaintenanceVerbs(client: QueryClient): void {
  // A command's row opens its panel; `panel-action.ts` produces it.
  registerVerb("maintact", (identifier) => panel.produce("action", identifier));
  // THE DRY-NESS TRAVELS ON THE ELEMENT, beside the identifier. The panel
  // decides it — a destructive command is always blank whatever the page's
  // switch says — and a verb that recomputed it from the store would be a
  // second reading of one question, free to disagree with the button the
  // operator actually read.
  registerVerb("maintenance-run", (identifier, element) => {
    const dry = element.dataset.dryRun === "true";
    const run = () => void runAction(client, identifier, dry);
    if (dry) run();
    else confirmWrite(client, identifier, run);
  });
}
