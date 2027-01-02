// « Lancer pour de vrai », the block of a destructive command's panel (O-3 = A).
//
// A BLOCK AND NOT AN ACTION OF THE DESCRIPTOR, because what it draws moves while the
// panel stays open: the trial settles, and thirty minutes later the button closes by
// itself. A descriptor is the cache as it was at the opening; a component observes.
//
// WHAT IT SAYS WHEN IT IS CLOSED is said where the button is, one reason at a time
// (`trial.ts`), and what the server refuses after a press is said under it too — as is
// a network that did not answer.
//
// THE HALF HOUR IS READ ON THE CLOCK, never from the last drawing: at the press, at the
// confirmation, and when the page is shown again, since a slept device runs its timers late.
import { useEffect, useRef, useState, type ReactElement } from "react";
import i18next from "i18next";
import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useRights } from "../../lib/account";
import { momentOf, timeOfDay } from "../../lib/clock";
import { dialog } from "../../lib/shell-doors";
import { store, useUiState } from "../../lib/store-access";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import { registerBlock, type PanelBlockMap } from "../../ui/panel/contract";
import { SurfaceError } from "../../ui/state-surfaces";
import { actionButton, comingSoon, ruleNote, sheetActions } from "../../ui/variants";
import { runFailureWords, sendRun } from "./action-verbs";
import { CommandOutput } from "./command-output";
import { saidRisk } from "./rewrites";
import { realRunOf, trialQuery, type RealRun } from "./trial";

declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    runForReal: { action: string; title: string; unavailable: string | null };
  }
}

/** A margin past the closing instant, so the redraw it wakes reads it as passed. */
const PAST_THE_CLOSE_MS = 100;

/** The states the button still waits for a trial in — « après l'essai » is true of them alone. */
const AWAITING_TRIAL: readonly RealRun["kind"][] = ["reading", "noTrial", "expired"];

/**
 * What the block says about its button.
 *
 * @param state Whether the real run is offered.
 * @returns The sentence, or null when the panel already says why above and for a role that is not shown the act.
 */
function said(state: RealRun): string | null {
  if (state.kind === "unavailable" || state.kind === "right") return null;
  if (state.kind === "expired") {
    return i18next.t("panels.maintenance.real.expired", { moment: momentOf(state.trial.endedAt / 1000) });
  }
  if (state.kind === "open") {
    return i18next.t("panels.maintenance.real.open", {
      from: timeOfDay(state.trial.endedAt / 1000),
      until: timeOfDay(state.closesAt / 1000),
    });
  }
  return i18next.t(`panels.maintenance.real.${state.kind}`);
}

/**
 * The button and its words, drawn from the state alone.
 *
 * @param props.state Whether the real run is offered.
 * @param props.refusal What the server answered the last press, if it refused it.
 * @param props.asking Whether an ask is out.
 * @param props.unavailable Why the command cannot run at all now, said by the panel above.
 * @param props.onRun What an open button does.
 * @returns The block.
 */
export function RealRunView({ state, refusal, asking, unavailable = null, onRun }: {
  state: RealRun;
  refusal: string | null;
  asking: boolean;
  unavailable?: string | null;
  onRun: () => void;
}): ReactElement {
  const words = said(state);
  const open = state.kind === "open";
  return (
    <div data-part="maintenance/real" data-state={state.kind}>
      {words === null ? null : <p className={ruleNote()} data-part="maintenance/real-said">{words}</p>}
      <div className={sheetActions()} data-part="sheet/actions">
        {/* WHAT THE TRIAL NAMED, before the button that acts on it. */}
        {state.kind !== "open" ? null : (
          <CommandOutput output={state.trial.output} nothing={i18next.t("panels.maintenance.real.namedNothing")}
            data-part="maintenance/trial-output" />
        )}
        <button
          className={actionButton({ kind: "panelAction", tone: open ? "danger" : "plain" })}
          data-part="sheet/action"
          data-run-for-real=""
          disabled={!open || asking}
          title={open ? undefined : (words ?? unavailable ?? undefined)}
          onClick={onRun}
        >
          {/* SAID ON THE BUTTON THAT ASKED IT: greyed alone, over the rehearsal's words, it read as a tap not taken. */}
          {i18next.t(asking ? "panels.maintenance.asked" : "panels.maintenance.runForReal")}
          {AWAITING_TRIAL.includes(state.kind) ? (
            <span className={comingSoon({ beside: true })}>{i18next.t("panels.maintenance.runForRealMention")}</span>
          ) : null}
        </button>
      </div>
      {refusal === null ? null : (
        <SurfaceError tone="danger" part="maintenance/real-refusal">{refusal}</SurfaceError>
      )}
    </div>
  );
}

/**
 * Asks the confirmation, and sends the real run once it is given.
 *
 * @param title The command's title.
 * @param from When the trial ended, as the panel says it.
 * @param action The command, a destructive one.
 * @param run What the confirmation does.
 * @returns The confirmation opened, by which the block knows its own.
 */
export function confirmRun(title: string, from: string, action: string, run: () => void): DialogDescriptor {
  const rewrite = saidRisk({ id: action, risk: "destructive" }) === "rewrite";
  const confirmation: DialogDescriptor = {
    heading: i18next.t("panels.maintenance.real.confirmHeading", { title }),
    body: [
      { type: "paragraph", runs: [{ text: i18next.t("panels.maintenance.real.confirmText", { from }) }] },
      {
        type: "warning",
        strong: i18next.t(`panels.maintenance.real.${rewrite ? "confirmRewrite" : "confirmWarning"}`),
        text: i18next.t(`panels.maintenance.real.${rewrite ? "confirmRewriteRest" : "confirmWarningRest"}`),
      },
    ],
    actions: [
      { text: i18next.t("panels.maintenance.runForReal"), tone: "danger", run },
      { text: i18next.t("panels.maintenance.real.cancel"), tone: "ghost", dismiss: true },
    ],
  };
  dialog?.open(confirmation);
  return confirmation;
}

/**
 * Sends the real run, and keeps what a refusal says.
 *
 * @param client The cache the maintenance surfaces read.
 * @param action The command.
 * @param settled Told the failure's words, or null when the ask was accepted.
 */
async function askForReal(client: QueryClient, action: string, settled: (refusal: string | null) => void): Promise<void> {
  try {
    await sendRun(client, action, false);
    settled(null);
  } catch (failure) {
    settled(runFailureWords(failure));
    // A REFUSAL MAY MEAN THE TRIAL THIS DREW IS NO LONGER ONE (`dry_run_first`).
    await client.refetchQueries({ queryKey: trialQuery(action).queryKey });
  }
}

/**
 * The block: it observes the account, the trial and the clock.
 *
 * @param props.block The command, its title, and whether it can run at all now.
 * @returns The block.
 */
function RunForRealBlock({ block }: { block: PanelBlockMap["runForReal"] }): ReactElement | null {
  const client = useQueryClient();
  const rights = useRights();
  const panelOpen = useUiState().panelOpen === true;
  const [refusal, setRefusal] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const [woken, setWoken] = useState(0);
  const confirmation = useRef<DialogDescriptor | null>(null);
  // READ ONLY FOR AN ACCOUNT THAT COULD ACT ON IT, and again at each opening.
  const trial = useQuery({ ...trialQuery(block.action), enabled: panelOpen && rights.holds("library.delete") });
  const state = realRunOf({
    rights,
    unavailable: block.unavailable !== null,
    read: trial.data,
    failed: trial.isError,
    now: Date.now(),
  });
  const closesAt = state.kind === "open" ? state.closesAt : null;

  // IT CLOSES BY ITSELF when the thirty minutes end with the panel open. Each wake
  // reads the clock again and arms the timer for what is left.
  const wake = () => setWoken((count) => count + 1);
  useEffect(() => {
    if (closesAt === null) return undefined;
    const timer = setTimeout(wake, closesAt - Date.now() + PAST_THE_CLOSE_MS);
    document.addEventListener("visibilitychange", wake);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", wake);
    };
  }, [closesAt, woken]);

  // THE CONFIRMATION CLOSES WITH THE BUTTON, and only the one this block opened.
  useEffect(() => {
    if (state.kind === "open" || confirmation.current === null) return;
    if (store.read().state.dialogDescriptor !== confirmation.current) return;
    // Out of React's commit, where the door's synchronous flush is refused.
    queueMicrotask(() => dialog?.close());
  }, [state.kind]);

  // A REFUSAL BELONGS TO THE PRESS, not to the next opening.
  useEffect(() => {
    if (!panelOpen) setRefusal(null);
  }, [panelOpen]);

  const run = () => {
    if (state.kind !== "open") return;
    const { closesAt: until, trial: confirmed } = state;
    // PAST IT NOTHING LEAVES, and the block drawn again says why.
    const over = () => {
      if (Date.now() < until) return false;
      wake();
      return true;
    };
    if (over()) return;
    confirmation.current = confirmRun(block.title, timeOfDay(confirmed.endedAt / 1000), block.action, () => {
      if (over()) return;
      setRefusal(null);
      setAsking(true);
      void askForReal(client, block.action, (words) => {
        setRefusal(words);
        setAsking(false);
      });
    });
  };

  // AN ACT THE ROLE DOES NOT HOLD IS NOT DRAWN, nor why (product-intent § 17).
  if (state.kind === "right") return null;
  return <RealRunView state={state} refusal={refusal} asking={asking} unavailable={block.unavailable} onRun={run} />;
}

// KEYED BY THE COMMAND: another command's panel is another block, never this one's refusal.
registerBlock("runForReal", (block) => <RunForRealBlock key={block.action} block={block} />);
