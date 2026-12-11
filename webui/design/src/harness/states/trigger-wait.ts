// The named states of downloads waiting on the automatic trigger, off (row 403): « En cours »
// draws them apart from « En vol », each card saying why it waits, and « À traiter » draws ONE
// card for the hold, its cause, where it is settled and the auto-resume — off by the
// configuration, and off by a person in Système.
//
// A DERIVATION, SHOWN AS ONE: two acquisitions of the dense world are posed downloaded and in no
// tunnel (`poseCompleteDownloads`), and the trigger is turned off by one of its two dials.
import { applyState, type NamedState } from "../drive";

// The acquisitions posed downloaded: a season's pack and a series' episode of the dense world.
const COMPLETE = ["Silo|S03", "Furious"];

/**
 * One state: the trigger off by one reason, downloads complete, one of Acquisition's tabs drawn.
 *
 * @param id The state's id.
 * @param label What it shows, in words.
 * @param tab The tab drawn.
 * @param byConfiguration Off by the configuration; else by a person.
 * @returns The named state.
 */
function waiting(id: string, label: string, tab: "todo" | "now", byConfiguration: boolean): NamedState {
  return [id, label, () => {
    window.__mocks?.reset();
    // NOTHING ELSE BLOCKED: « À traiter » draws the hold's card alone.
    window.__mocks?.clearBlocked();
    window.__mocks?.poseCompleteDownloads(COMPLETE);
    if (byConfiguration) window.__mocks?.setWatcherConfigured(false);
    else window.__mocks?.setWatcherEnabled(false);
    window.__queries?.removeQueries({ queryKey: ["/api/v1/acquisition/to-handle"] });
    window.__queries?.removeQueries({ queryKey: ["/api/v1/pipeline/status"] });
    applyState({ page: "acq", acqTab: tab, scen: "loaded", phase: "ready" });
  }];
}

/**
 * The four states: « En cours » and « À traiter », the trigger off by either reason.
 *
 * @returns The named states.
 */
export function triggerWaitStates(): NamedState[] {
  return [
    waiting("acq-now-trigger-config-off",
      "En cours — deux téléchargements terminés attendent le traitement automatique, arrêté par la configuration",
      "now", true),
    waiting("acq-now-trigger-off",
      "En cours — deux téléchargements terminés attendent le traitement automatique, désactivé dans Système",
      "now", false),
    waiting("acq-todo-trigger-config-off",
      "À traiter — une carte : le traitement automatique, arrêté par la configuration, retient deux téléchargements terminés",
      "todo", true),
    waiting("acq-todo-trigger-off",
      "À traiter — une carte : le traitement automatique, désactivé dans Système, retient deux téléchargements terminés",
      "todo", false),
  ];
}
